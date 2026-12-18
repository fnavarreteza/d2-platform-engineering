"""Per-project Google Cloud Essential Contacts resolver and offline adapter."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, Protocol

from absl import logging
import immutabledict

from gke_day2_platform import models

VALID_NOTIFICATION_CATEGORIES = frozenset({
    'ALL',
    'SUSPENSION',
    'SECURITY',
    'TECHNICAL',
    'BILLING',
    'LEGAL',
    'PRODUCT_UPDATES',
    'TECHNICAL_INCIDENTS',
})

ACTION_CONTACT_CATEGORIES = immutabledict.immutabledict({
    'read_telemetry': ('TECHNICAL_INCIDENTS', 'TECHNICAL'),
    'assisted_rollout_restart': ('TECHNICAL_INCIDENTS', 'TECHNICAL'),
    'assisted_scale': ('TECHNICAL_INCIDENTS', 'TECHNICAL'),
    'detect_drift': ('TECHNICAL',),
    'validate_policy': ('TECHNICAL',),
    'propose_gitops_pr': ('TECHNICAL',),
    'publish_admin_report': ('TECHNICAL',),
    'analyze_finops': ('BILLING', 'TECHNICAL'),
    'cleanup_unattached_resource': ('BILLING', 'TECHNICAL'),
    'prioritize_cves': ('SECURITY', 'TECHNICAL'),
    'canary_patch_deploy': ('SECURITY', 'TECHNICAL'),
})


def categories_for_action(action_type: str) -> tuple[str, ...]:
  """Returns GCP Essential Contacts notification categories for an action."""
  return ACTION_CONTACT_CATEGORIES.get(action_type, ('TECHNICAL',))


def normalize_categories(categories: Iterable[str]) -> tuple[str, ...]:
  """Validates and deduplicates Essential Contacts notification categories."""
  ordered: list[str] = []
  for raw in categories:
    name = raw.strip().upper()
    if not name:
      continue
    if name not in VALID_NOTIFICATION_CATEGORIES:
      raise ValueError(f'Unsupported Essential Contacts category: {raw!r}')
    if name not in ordered:
      ordered.append(name)
  return tuple(ordered) or ('TECHNICAL',)


def _matches_categories(
    contact_categories: Sequence[str], requested: Sequence[str]
) -> bool:
  if 'ALL' in requested or 'ALL' in contact_categories:
    return True
  return bool(set(contact_categories) & set(requested))


def _merge_and_filter_contacts(
    base_contacts: Iterable[models.EssentialContact],
    overrides: Iterable[models.EssentialContact],
    requested_categories: tuple[str, ...],
    include_invalid: bool,
) -> tuple[models.EssentialContact, ...]:
  """Filters by category/validity and deduplicates by normalized email."""
  by_email: dict[str, models.EssentialContact] = {}
  for contact in (*base_contacts, *overrides):
    if not include_invalid and contact.validation_state == 'INVALID':
      continue
    if not _matches_categories(contact.categories, requested_categories):
      continue
    key = contact.email.strip().lower()
    if key in by_email:
      existing = by_email[key]
      merged_cats = tuple(dict.fromkeys((*existing.categories, *contact.categories)))
      by_email[key] = models.EssentialContact(
          project_id=contact.project_id,
          email=existing.email,
          categories=merged_cats,
          validation_state=contact.validation_state,
          language_tag=contact.language_tag,
          source=existing.source,
          resource_name=existing.resource_name or contact.resource_name,
      )
    else:
      by_email[key] = contact
  return tuple(by_email.values())


class EssentialContactsResolver(Protocol):
  """Resolves per-project notification recipients from Essential Contacts."""

  def resolve_contacts(
      self,
      project_id: str,
      categories: tuple[str, ...] = ('TECHNICAL',),
      include_invalid: bool = False,
  ) -> tuple[models.EssentialContact, ...]:
    """Returns effective contacts subscribed to the requested categories."""

  def add_override(
      self, contact: models.EssentialContact
  ) -> models.EssentialContact:
    """Adds or replaces a project-local manual contact override."""

  def remove_override(self, project_id: str, email: str) -> bool:
    """Removes a project-local manual override by email."""

  def list_projects(self) -> tuple[str, ...]:
    """Returns project IDs known to this resolver."""


class _OverrideMixin:
  """Stores read-through project-local contact overrides in memory."""

  def __init__(self) -> None:
    self._overrides: dict[str, dict[str, models.EssentialContact]] = {}

  def add_override(
      self, contact: models.EssentialContact
  ) -> models.EssentialContact:
    normalized = models.EssentialContact(
        project_id=contact.project_id.strip(),
        email=contact.email.strip(),
        categories=normalize_categories(contact.categories),
        validation_state=contact.validation_state or 'VALID',
        language_tag=contact.language_tag or 'en',
        source='manual_override',
        resource_name='',
    )
    project_map = self._overrides.setdefault(normalized.project_id, {})
    project_map[normalized.email.lower()] = normalized
    return normalized

  def remove_override(self, project_id: str, email: str) -> bool:
    project_map = self._overrides.get(project_id, {})
    return project_map.pop(email.strip().lower(), None) is not None

  def _project_overrides(
      self, project_id: str
  ) -> tuple[models.EssentialContact, ...]:
    return tuple(self._overrides.get(project_id, {}).values())


class InMemoryEssentialContactsResolver(_OverrideMixin):
  """Deterministic per-project Essential Contacts resolver for offline runs."""

  def __init__(
      self, contacts: tuple[models.EssentialContact, ...] = ()
  ) -> None:
    super().__init__()
    self._contacts = contacts or _default_sample_contacts()

  def resolve_contacts(
      self,
      project_id: str,
      categories: tuple[str, ...] = ('TECHNICAL',),
      include_invalid: bool = False,
  ) -> tuple[models.EssentialContact, ...]:
    requested = normalize_categories(categories)
    project_contacts = (c for c in self._contacts if c.project_id == project_id)
    return _merge_and_filter_contacts(
        base_contacts=project_contacts,
        overrides=self._project_overrides(project_id),
        requested_categories=requested,
        include_invalid=include_invalid,
    )

  def list_projects(self) -> tuple[str, ...]:
    projects = {c.project_id for c in self._contacts} | set(self._overrides)
    return tuple(sorted(projects))


class GcpEssentialContactsResolver(_OverrideMixin):
  """Live read-only resolver backed by Google Cloud Essential Contacts v1.

  Uses ComputeContacts so contacts inherited from parent folders or the
  organization are included automatically alongside project-level entries.
  """

  def __init__(
      self,
      client: Any | None = None,
      known_projects: tuple[str, ...] = (),
  ) -> None:
    super().__init__()
    self._client = client
    self._known_projects = set(known_projects)

  def _ensure_client(self) -> Any:
    if self._client is None:
      from google.cloud import essential_contacts_v1  # pylint: disable=g-import-not-at-top

      self._client = essential_contacts_v1.EssentialContactsServiceClient()
    return self._client

  def resolve_contacts(
      self,
      project_id: str,
      categories: tuple[str, ...] = ('TECHNICAL',),
      include_invalid: bool = False,
  ) -> tuple[models.EssentialContact, ...]:
    from google.cloud import essential_contacts_v1  # pylint: disable=g-import-not-at-top

    requested = normalize_categories(categories)
    self._known_projects.add(project_id)
    client = self._ensure_client()
    request = essential_contacts_v1.ComputeContactsRequest(
        parent=f'projects/{project_id}',
        notification_categories=[
            essential_contacts_v1.NotificationCategory[c] for c in requested
        ],
    )
    logging.info(
        'Computing GCP Essential Contacts project=%s categories=%s',
        project_id,
        ','.join(requested),
    )
    resolved: list[models.EssentialContact] = []
    try:
      for item in client.compute_contacts(request=request):
        subs = tuple(
            essential_contacts_v1.NotificationCategory(c).name
            for c in item.notification_category_subscriptions
        )
        state_name = essential_contacts_v1.ValidationState(
            item.validation_state
        ).name
        resolved.append(
            models.EssentialContact(
                project_id=project_id,
                email=item.email,
                categories=subs or requested,
                validation_state=state_name,
                language_tag=item.language_tag or 'en',
                source='gcp_essential_contacts',
                resource_name=item.name,
            )
        )
    except Exception as exc:  # pylint: disable=broad-except
      logging.warning(
          'Unable to query GCP Essential Contacts for project=%s: %s',
          project_id,
          exc,
      )
    return _merge_and_filter_contacts(
        base_contacts=resolved,
        overrides=self._project_overrides(project_id),
        requested_categories=requested,
        include_invalid=include_invalid,
    )

  def list_projects(self) -> tuple[str, ...]:
    return tuple(sorted(self._known_projects | set(self._overrides)))


def _default_sample_contacts() -> tuple[models.EssentialContact, ...]:
  return (
      models.EssentialContact(
          project_id='example-platform-pilot',
          email='sre-pilot@example.com',
          categories=('TECHNICAL_INCIDENTS', 'TECHNICAL'),
          validation_state='VALID',
          resource_name='projects/example-platform-pilot/contacts/101',
      ),
      models.EssentialContact(
          project_id='example-platform-pilot',
          email='finops-pilot@example.com',
          categories=('BILLING',),
          validation_state='VALID',
          resource_name='projects/example-platform-pilot/contacts/102',
      ),
      models.EssentialContact(
          project_id='example-platform-pilot',
          email='secops-pilot@example.com',
          categories=('SECURITY',),
          validation_state='VALID',
          resource_name='projects/example-platform-pilot/contacts/103',
      ),
      models.EssentialContact(
          project_id='example-platform-pilot',
          email='platform-lead@example.com',
          categories=('ALL',),
          validation_state='VALID',
          resource_name='folders/1000/contacts/104',
      ),
      models.EssentialContact(
          project_id='example-platform-pilot',
          email='unreachable-alias@example.com',
          categories=('TECHNICAL',),
          validation_state='INVALID',
          resource_name='projects/example-platform-pilot/contacts/105',
      ),
      models.EssentialContact(
          project_id='example-payments-prod',
          email='payments-oncall@example.com',
          categories=('TECHNICAL_INCIDENTS', 'TECHNICAL'),
          validation_state='VALID',
          resource_name='projects/example-payments-prod/contacts/201',
      ),
      models.EssentialContact(
          project_id='example-payments-prod',
          email='payments-security@example.com',
          categories=('SECURITY',),
          validation_state='VALID',
          resource_name='projects/example-payments-prod/contacts/202',
      ),
      models.EssentialContact(
          project_id='example-payments-prod',
          email='payments-finops@example.com',
          categories=('BILLING',),
          validation_state='VALID',
          resource_name='projects/example-payments-prod/contacts/203',
      ),
      models.EssentialContact(
          project_id='example-analytics-prod',
          email='data-platform-ops@example.com',
          categories=('TECHNICAL_INCIDENTS', 'TECHNICAL'),
          validation_state='VALID',
          resource_name='projects/example-analytics-prod/contacts/301',
      ),
      models.EssentialContact(
          project_id='example-analytics-prod',
          email='ml-security@example.com',
          categories=('SECURITY',),
          validation_state='VALID',
          resource_name='projects/example-analytics-prod/contacts/302',
      ),
      models.EssentialContact(
          project_id='example-analytics-prod',
          email='analytics-finops@example.com',
          categories=('BILLING',),
          validation_state='VALID',
          resource_name='projects/example-analytics-prod/contacts/303',
      ),
  )
