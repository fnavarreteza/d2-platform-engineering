"""Scope resolution and multi-service GCP resource adapters (Cloud Asset v1)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Protocol

from absl import logging
import immutabledict

from gke_day2_platform import models

JsonScalar = str | int | float | bool | None
JsonDict = dict[str, JsonScalar]

ASSET_TYPE_BY_RESOURCE = immutabledict.immutabledict({
    models.ResourceType.GKE: 'container.googleapis.com/Cluster',
    models.ResourceType.CLOUD_RUN: 'run.googleapis.com/Service',
    models.ResourceType.CLOUD_SQL: 'sqladmin.googleapis.com/Instance',
    models.ResourceType.GCE: 'compute.googleapis.com/Instance',
    models.ResourceType.DATAPROC: 'dataproc.googleapis.com/Cluster',
    models.ResourceType.VERTEX_AI: 'aiplatform.googleapis.com/Endpoint',
})

_RESOURCE_BY_ASSET_TYPE = immutabledict.immutabledict({
    asset_type: res_type
    for res_type, asset_type in ASSET_TYPE_BY_RESOURCE.items()
})

_PROJECT_ASSET_TYPE = 'cloudresourcemanager.googleapis.com/Project'


def parse_resource_types(
    raw: Iterable[str | models.ResourceType] | None,
) -> tuple[models.ResourceType, ...]:
  """Validates and deduplicates requested resource types (default: all 5)."""
  if raw is None:
    return models.ALL_RESOURCE_TYPES
  ordered: list[models.ResourceType] = []
  for item in raw:
    if isinstance(item, models.ResourceType):
      res_type = item
    else:
      cleaned = item.strip().lower()
      if not cleaned:
        continue
      res_type = models.ResourceType(cleaned)
    if res_type not in ordered:
      ordered.append(res_type)
  return tuple(ordered) or models.ALL_RESOURCE_TYPES


def normalize_folder_id(raw: str) -> str:
  """Strips an optional 'folders/' prefix and whitespace."""
  cleaned = raw.strip()
  if cleaned.startswith('folders/'):
    return cleaned.split('/', 1)[1].strip()
  return cleaned


def normalize_organization_id(raw: str) -> str:
  """Strips an optional 'organizations/' prefix and whitespace."""
  cleaned = raw.strip()
  if cleaned.startswith('organizations/'):
    return cleaned.split('/', 1)[1].strip()
  return cleaned


def validate_scope(scope: models.EvaluationScope) -> models.EvaluationScope:
  """Validates single_project, multi_project, folder, or organization scope."""
  deduped_projects = tuple(
      dict.fromkeys(p.strip() for p in scope.project_ids if p.strip())
  )
  folder_id = normalize_folder_id(scope.folder_id)
  org_id = normalize_organization_id(scope.organization_id)
  if scope.scope_type == models.ScopeType.SINGLE_PROJECT:
    if len(deduped_projects) != 1:
      raise ValueError(
          'single_project scope requires exactly one project_id.'
      )
    return models.EvaluationScope(
        scope_type=models.ScopeType.SINGLE_PROJECT,
        project_ids=deduped_projects,
        folder_id='',
        organization_id='',
    )
  if scope.scope_type == models.ScopeType.MULTI_PROJECT:
    if not deduped_projects:
      raise ValueError(
          'multi_project scope requires at least one project_id.'
      )
    return models.EvaluationScope(
        scope_type=models.ScopeType.MULTI_PROJECT,
        project_ids=deduped_projects,
        folder_id='',
        organization_id='',
    )
  if scope.scope_type == models.ScopeType.FOLDER:
    if not folder_id:
      raise ValueError('folder scope requires a folder_id.')
    return models.EvaluationScope(
        scope_type=models.ScopeType.FOLDER,
        project_ids=(),
        folder_id=folder_id,
        organization_id='',
    )
  if not org_id:
    raise ValueError('organization scope requires an organization_id.')
  return models.EvaluationScope(
      scope_type=models.ScopeType.ORGANIZATION,
      project_ids=(),
      folder_id='',
      organization_id=org_id,
  )


class ProjectScopeResolver(Protocol):
  """Expands projects, a folder, or a GCP org to active project IDs."""

  def resolve_projects(
      self, scope: models.EvaluationScope
  ) -> tuple[str, ...]:
    """Returns sorted/ordered active GCP project IDs matching scope."""

  def list_available_projects(self) -> tuple[str, ...]:
    """Returns project IDs known for UI discovery."""


class InMemoryProjectScopeResolver:
  """Deterministic scope resolver seeded with sample folder and org projects."""

  def __init__(
      self,
      org_projects: dict[str, tuple[str, ...]] | None = None,
      folder_projects: dict[str, tuple[str, ...]] | None = None,
  ) -> None:
    self._org_projects = org_projects or {
        models.DEFAULT_ORGANIZATION_ID: (
            'example-platform-pilot',
            'example-payments-prod',
            'example-analytics-prod',
        ),
    }
    self._folder_projects = folder_projects or {
        models.DEFAULT_FOLDER_ID: (
            'example-platform-pilot',
            'example-payments-prod',
        ),
    }

  def resolve_projects(
      self, scope: models.EvaluationScope
  ) -> tuple[str, ...]:
    normalized = validate_scope(scope)
    if normalized.scope_type in (
        models.ScopeType.SINGLE_PROJECT,
        models.ScopeType.MULTI_PROJECT,
    ):
      return normalized.project_ids
    if normalized.scope_type == models.ScopeType.FOLDER:
      projects = self._folder_projects.get(normalized.folder_id)
      if projects is None:
        raise ValueError(
            f'Unknown folder_id in memory mode: {normalized.folder_id!r}'
        )
      return projects
    projects = self._org_projects.get(normalized.organization_id)
    if projects is None:
      raise ValueError(
          f'Unknown organization_id in memory mode: '
          f'{normalized.organization_id!r}'
      )
    return projects

  def list_available_projects(self) -> tuple[str, ...]:
    all_ids: set[str] = set()
    for projects in self._org_projects.values():
      all_ids.update(projects)
    for projects in self._folder_projects.values():
      all_ids.update(projects)
    return tuple(sorted(all_ids))


class GcpProjectScopeResolver:
  """Live resolver using Cloud Asset Inventory for folder/org discovery."""

  def __init__(
      self,
      client: Any | None = None,
      known_projects: tuple[str, ...] = (),
      default_folder_id: str = '',
      default_organization_id: str = '',
  ) -> None:
    self._client = client
    self._known_projects = set(known_projects)
    self._default_folder_id = normalize_folder_id(default_folder_id)
    self._default_org_id = normalize_organization_id(default_organization_id)

  def _ensure_client(self) -> Any:
    if self._client is None:
      from google.cloud import asset_v1  # pylint: disable=g-import-not-at-top

      self._client = asset_v1.AssetServiceClient()
    return self._client

  def resolve_projects(
      self, scope: models.EvaluationScope
  ) -> tuple[str, ...]:
    normalized = validate_scope(scope)
    if normalized.scope_type in (
        models.ScopeType.SINGLE_PROJECT,
        models.ScopeType.MULTI_PROJECT,
    ):
      self._known_projects.update(normalized.project_ids)
      return normalized.project_ids

    from google.cloud import asset_v1  # pylint: disable=g-import-not-at-top

    client = self._ensure_client()
    cai_scope = (
        f'folders/{normalized.folder_id}'
        if normalized.scope_type == models.ScopeType.FOLDER
        else f'organizations/{normalized.organization_id}'
    )
    request = asset_v1.SearchAllResourcesRequest(
        scope=cai_scope,
        asset_types=[_PROJECT_ASSET_TYPE],
        query='state:ACTIVE',
    )
    logging.info('Discovering active GCP projects under %s', cai_scope)
    discovered: list[str] = []
    for item in client.search_all_resources(request=request):
      attrs = dict(item.additional_attributes or {})
      project_id = str(attrs.get('projectId') or '').strip()
      if not project_id and '/projects/' in item.name:
        project_id = item.name.split('/projects/', 1)[1].split('/', 1)[0]
      if project_id and project_id not in discovered:
        discovered.append(project_id)
    discovered.sort()
    self._known_projects.update(discovered)
    return tuple(discovered)

  def list_available_projects(self) -> tuple[str, ...]:
    if not self._known_projects and self._default_folder_id:
      return self.resolve_projects(
          models.EvaluationScope(
              scope_type=models.ScopeType.FOLDER,
              folder_id=self._default_folder_id,
          )
      )
    if not self._known_projects and self._default_org_id:
      return self.resolve_projects(
          models.EvaluationScope(
              scope_type=models.ScopeType.ORGANIZATION,
              organization_id=self._default_org_id,
          )
      )
    return tuple(sorted(self._known_projects))


class CloudResourceDataSource(Protocol):
  """Interface for reading Cloud SQL, GCE, Dataproc, and Vertex AI resources."""

  def get_resources(
      self,
      project_id: str,
      resource_types: tuple[models.ResourceType, ...] = (
          models.ALL_RESOURCE_TYPES
      ),
      location: str = '',
  ) -> tuple[models.CloudResourceSnapshot, ...]:
    """Returns unified snapshots for matching project services."""

  def get_resource_metrics(
      self,
      project_id: str,
      resource_type: models.ResourceType,
      location: str,
      resource_name: str,
  ) -> JsonDict:
    """Returns normalized health/error/saturation telemetry for a resource."""

  def get_resource_logs(
      self,
      project_id: str,
      resource_type: models.ResourceType,
      location: str,
      resource_name: str,
  ) -> tuple[str, ...]:
    """Returns recent warning and error log snippets for a resource."""

  def get_resource_changes(
      self,
      project_id: str,
      resource_type: models.ResourceType,
      location: str,
      resource_name: str,
  ) -> tuple[JsonDict, ...]:
    """Returns recent Admin Activity / configuration changes for a resource."""

  def get_security_findings(
      self,
      project_id: str,
      resource_types: tuple[models.ResourceType, ...] = (
          models.ALL_RESOURCE_TYPES
      ),
  ) -> tuple[models.RawSecurityFinding, ...]:
    """Returns vulnerability and security-posture records for matching assets."""


class InMemoryCloudResourceDataSource:
  """Deterministic Cloud SQL, GCE, Dataproc, and Vertex AI fixture backend."""

  def __init__(
      self,
      resources: tuple[models.CloudResourceSnapshot, ...] = (),
      findings: tuple[models.RawSecurityFinding, ...] = (),
  ) -> None:
    self.resources = resources or _default_sample_resources()
    self.findings = findings or _default_sample_findings()

  def get_resources(
      self,
      project_id: str,
      resource_types: tuple[models.ResourceType, ...] = (
          models.ALL_RESOURCE_TYPES
      ),
      location: str = '',
  ) -> tuple[models.CloudResourceSnapshot, ...]:
    wanted = set(resource_types)
    return tuple(
        r
        for r in self.resources
        if r.project_id == project_id
        and r.resource_type in wanted
        and (not location or r.location == location)
    )

  def get_resource_metrics(
      self,
      project_id: str,
      resource_type: models.ResourceType,
      location: str,
      resource_name: str,
  ) -> JsonDict:
    degraded = resource_name in (
        'orders-pg-primary',
        'hsm-proxy-vm-01',
        'fraud-scoring-endpoint',
    )
    return {
        'project_id': project_id,
        'resource_type': resource_type.value,
        'location': location,
        'resource_name': resource_name,
        'p99_latency_ms': 380.0 if degraded else 42.0,
        'error_rate': 0.024 if degraded else 0.001,
        'saturation_pct': 86.0 if degraded else 28.0,
    }

  def get_resource_logs(
      self,
      project_id: str,
      resource_type: models.ResourceType,
      location: str,
      resource_name: str,
  ) -> tuple[str, ...]:
    del project_id, location
    if resource_type == models.ResourceType.CLOUD_SQL and (
        resource_name == 'orders-pg-primary'
    ):
      return (
          'WARN connection pool utilization at 91% of max_connections',
          'ERROR checkpoint sync latency exceeded 250ms',
      )
    if resource_type == models.ResourceType.GCE and (
        resource_name == 'hsm-proxy-vm-01'
    ):
      return ('ERROR health-check probe timeout on port 8443',)
    if resource_type == models.ResourceType.VERTEX_AI and (
        resource_name == 'fraud-scoring-endpoint'
    ):
      return ('WARN model prediction queue wait exceeded 300ms',)
    return ('INFO healthcheck ok',)

  def get_resource_changes(
      self,
      project_id: str,
      resource_type: models.ResourceType,
      location: str,
      resource_name: str,
  ) -> tuple[JsonDict, ...]:
    return (
        {
            'project_id': project_id,
            'resource_type': resource_type.value,
            'location': location,
            'resource_name': resource_name,
            'method': f'{resource_type.value}.update',
            'actor': 'terraform-ci@example.com',
        },
    )

  def get_security_findings(
      self,
      project_id: str,
      resource_types: tuple[models.ResourceType, ...] = (
          models.ALL_RESOURCE_TYPES
      ),
  ) -> tuple[models.RawSecurityFinding, ...]:
    wanted = {rt.value for rt in resource_types}
    return tuple(
        f
        for f in self.findings
        if f['project_id'] == project_id and f['resource_type'] in wanted
    )


class GcpCloudAssetDataSource:
  """Live read-only inventory via Google Cloud Asset Inventory SearchAllResources.

  Metrics/P95 utilization, Cloud Logging queries, Admin Activity changes, and
  Security Command Center findings remain explicit stubs to extend with live
  Cloud Monitoring / SCC clients.
  """

  def __init__(self, client: Any | None = None) -> None:
    self._client = client

  def _ensure_client(self) -> Any:
    if self._client is None:
      from google.cloud import asset_v1  # pylint: disable=g-import-not-at-top

      self._client = asset_v1.AssetServiceClient()
    return self._client

  def get_resources(
      self,
      project_id: str,
      resource_types: tuple[models.ResourceType, ...] = (
          models.ALL_RESOURCE_TYPES
      ),
      location: str = '',
  ) -> tuple[models.CloudResourceSnapshot, ...]:
    from google.cloud import asset_v1  # pylint: disable=g-import-not-at-top

    target_types = [
        ASSET_TYPE_BY_RESOURCE[rt]
        for rt in resource_types
        if rt in ASSET_TYPE_BY_RESOURCE
    ]
    if not target_types:
      return ()
    query = f'location:{location}' if location else ''
    request = asset_v1.SearchAllResourcesRequest(
        scope=f'projects/{project_id}',
        asset_types=target_types,
        query=query,
    )
    logging.info(
        'Searching Cloud Asset Inventory project=%s asset_types=%s',
        project_id,
        ','.join(target_types),
    )
    snapshots: list[models.CloudResourceSnapshot] = []
    try:
      items = list(self._ensure_client().search_all_resources(request=request))
    except Exception as exc:  # pylint: disable=broad-exception-caught
      logging.warning(
          'Cloud Asset Inventory search failed for project=%s (%s); '
          'skipping project resources.',
          project_id,
          exc,
      )
      return ()
    for item in items:
      res_type = _RESOURCE_BY_ASSET_TYPE.get(item.asset_type)
      if res_type is None:
        continue
      labels = dict(item.labels or {})
      tier_raw = labels.get(
          'platform-tier',
          labels.get('tier', models.ServiceTier.TIER_2.value),
      )
      try:
        tier = models.ServiceTier(tier_raw)
      except ValueError:
        tier = models.ServiceTier.TIER_2
      attrs = dict(item.additional_attributes or {})
      config_pairs = tuple(
          sorted(
              (str(k), str(v))
              for k, v in attrs.items()
              if isinstance(v, (str, int, float, bool))
          )
      )
      name = item.display_name or item.name.rsplit('/', 1)[-1]
      state = getattr(item, 'state', '') or 'UNKNOWN'
      healthy = state.upper() in ('RUNNING', 'RUNNABLE', 'ACTIVE', 'READY')
      version = str(
          attrs.get('currentMasterVersion')
          or attrs.get('databaseVersion')
          or attrs.get('machineType')
          or attrs.get('latestReadyRevision')
          or attrs.get('version')
          or 'unknown'
      )
      snapshots.append(
          models.CloudResourceSnapshot(
              project_id=project_id,
              resource_type=res_type,
              location=item.location or location or 'global',
              name=name,
              tier=tier,
              state=state,
              version=version,
              capacity_units=1,
              ready_units=1 if healthy else 0,
              cpu_provisioned_millicores=0,
              cpu_p95_millicores=0,
              memory_provisioned_mib=0,
              memory_p95_mib=0,
              config=config_pairs,
              labels=tuple(sorted(labels.items())),
          )
      )
    return tuple(snapshots)

  def get_resource_metrics(
      self,
      project_id: str,
      resource_type: models.ResourceType,
      location: str,
      resource_name: str,
  ) -> JsonDict:
    return {
        'project_id': project_id,
        'resource_type': resource_type.value,
        'location': location,
        'resource_name': resource_name,
        'source': 'cloud_monitoring_stub',
    }

  def get_resource_logs(
      self,
      project_id: str,
      resource_type: models.ResourceType,
      location: str,
      resource_name: str,
  ) -> tuple[str, ...]:
    del project_id, resource_type, location, resource_name
    return ()

  def get_resource_changes(
      self,
      project_id: str,
      resource_type: models.ResourceType,
      location: str,
      resource_name: str,
  ) -> tuple[JsonDict, ...]:
    del project_id, resource_type, location, resource_name
    return ()

  def get_security_findings(
      self,
      project_id: str,
      resource_types: tuple[models.ResourceType, ...] = (
          models.ALL_RESOURCE_TYPES
      ),
  ) -> tuple[models.RawSecurityFinding, ...]:
    del project_id, resource_types
    return ()


def _default_sample_resources() -> tuple[models.CloudResourceSnapshot, ...]:
  return (
      models.CloudResourceSnapshot(
          project_id='example-platform-pilot',
          resource_type=models.ResourceType.CLOUD_RUN,
          location='us-central1',
          name='public-checkout-gateway',
          tier=models.ServiceTier.TIER_0,
          state='READY',
          version='us-central1-docker.pkg.dev/example-org/apps/gateway:latest',
          capacity_units=4,
          ready_units=4,
          cpu_provisioned_millicores=2000,
          cpu_p95_millicores=520,
          memory_provisioned_mib=2048,
          memory_p95_mib=640,
          config=(
              ('allow_unauthenticated', 'true'),
              ('cpu_always_allocated', 'true'),
              ('ingress', 'all'),
              ('min_instances', '4'),
              (
                  'service_account',
                  '123456-compute@developer.gserviceaccount.com',
              ),
          ),
          labels=(('platform-tier', 'tier-0'),),
      ),
      models.CloudResourceSnapshot(
          project_id='example-platform-pilot',
          resource_type=models.ResourceType.CLOUD_SQL,
          location='us-central1',
          name='orders-pg-primary',
          tier=models.ServiceTier.TIER_0,
          state='RUNNABLE',
          version='POSTGRES_15',
          capacity_units=1,
          ready_units=1,
          cpu_provisioned_millicores=8000,
          cpu_p95_millicores=6800,
          memory_provisioned_mib=32768,
          memory_p95_mib=27900,
          config=(
              ('backup_enabled', 'true'),
              ('machine_tier', 'db-custom-8-32768'),
              ('public_ip', 'true'),
          ),
          labels=(('platform-tier', 'tier-0'),),
      ),
      models.CloudResourceSnapshot(
          project_id='example-platform-pilot',
          resource_type=models.ResourceType.GCE,
          location='us-central1-a',
          name='legacy-batch-vm-01',
          tier=models.ServiceTier.TIER_2,
          state='RUNNING',
          version='debian-12',
          capacity_units=1,
          ready_units=1,
          cpu_provisioned_millicores=8000,
          cpu_p95_millicores=1800,
          memory_provisioned_mib=32768,
          memory_p95_mib=7400,
          config=(
              ('machine_type', 'n2-standard-8'),
              ('shielded_vm', 'true'),
          ),
          labels=(('platform-tier', 'tier-2'),),
      ),
      models.CloudResourceSnapshot(
          project_id='example-payments-prod',
          resource_type=models.ResourceType.CLOUD_RUN,
          location='us-central1',
          name='billing-webhook-svc',
          tier=models.ServiceTier.TIER_1,
          state='READY',
          version='us-central1-docker.pkg.dev/example-org/apps/webhook@sha256:9f8e7d6c',
          capacity_units=2,
          ready_units=2,
          cpu_provisioned_millicores=1000,
          cpu_p95_millicores=680,
          memory_provisioned_mib=1024,
          memory_p95_mib=720,
          config=(
              ('allow_unauthenticated', 'false'),
              ('cpu_always_allocated', 'false'),
              ('ingress', 'internal'),
              ('min_instances', '1'),
              (
                  'service_account',
                  'billing-webhook@example-payments-prod.iam.gserviceaccount.com',
              ),
          ),
          labels=(('platform-tier', 'tier-1'),),
      ),
      models.CloudResourceSnapshot(
          project_id='example-payments-prod',
          resource_type=models.ResourceType.CLOUD_SQL,
          location='us-central1',
          name='ledger-pg-primary',
          tier=models.ServiceTier.TIER_0,
          state='RUNNABLE',
          version='POSTGRES_16',
          capacity_units=1,
          ready_units=1,
          cpu_provisioned_millicores=16000,
          cpu_p95_millicores=5200,
          memory_provisioned_mib=65536,
          memory_p95_mib=24000,
          config=(
              ('backup_enabled', 'true'),
              ('machine_tier', 'db-custom-16-65536'),
              ('public_ip', 'false'),
          ),
          labels=(('platform-tier', 'tier-0'),),
      ),
      models.CloudResourceSnapshot(
          project_id='example-payments-prod',
          resource_type=models.ResourceType.GCE,
          location='us-central1-b',
          name='hsm-proxy-vm-01',
          tier=models.ServiceTier.TIER_0,
          state='DEGRADED',
          version='cos-stable-117',
          capacity_units=1,
          ready_units=0,
          cpu_provisioned_millicores=4000,
          cpu_p95_millicores=3100,
          memory_provisioned_mib=16384,
          memory_p95_mib=13200,
          config=(
              ('machine_type', 'e2-standard-4'),
              ('shielded_vm', 'true'),
          ),
          labels=(('platform-tier', 'tier-0'),),
      ),
      models.CloudResourceSnapshot(
          project_id='example-analytics-prod',
          resource_type=models.ResourceType.DATAPROC,
          location='us-central1',
          name='daily-etl-cluster',
          tier=models.ServiceTier.TIER_2,
          state='RUNNING',
          version='2.2-debian12',
          capacity_units=6,
          ready_units=6,
          cpu_provisioned_millicores=8000,
          cpu_p95_millicores=1600,
          memory_provisioned_mib=32768,
          memory_p95_mib=8192,
          config=(
              ('idle_delete_ttl', 'none'),
              ('worker_machine_type', 'n2-standard-8'),
          ),
          labels=(('platform-tier', 'tier-2'),),
      ),
      models.CloudResourceSnapshot(
          project_id='example-analytics-prod',
          resource_type=models.ResourceType.VERTEX_AI,
          location='us-central1',
          name='fraud-scoring-endpoint',
          tier=models.ServiceTier.TIER_1,
          state='RUNNING',
          version='us-docker.pkg.dev/vertex-ai/prediction/sklearn-cpu.1-3:latest',
          capacity_units=4,
          ready_units=4,
          cpu_provisioned_millicores=8000,
          cpu_p95_millicores=2400,
          memory_provisioned_mib=30720,
          memory_p95_mib=10240,
          config=(
              ('accelerator', 'none'),
              ('machine_type', 'n1-standard-8'),
          ),
          labels=(('platform-tier', 'tier-1'),),
      ),
  )


def _default_sample_findings() -> tuple[models.RawSecurityFinding, ...]:
  return (
      {
          'project_id': 'example-platform-pilot',
          'resource_type': 'gce',
          'location': 'us-central1-a',
          'resource_name': 'legacy-batch-vm-01',
          'finding_id': 'CVE-2026-4102',
          'finding_kind': 'cve',
          'tier': 'tier-2',
          'cvss_score': 7.2,
          'internet_exposed': False,
          'fix_available': True,
          'exploit_known': False,
          'package_name': 'openssh-server',
          'installed_version': '1:9.2p1-2+deb12u2',
          'fixed_version': '1:9.2p1-2+deb12u4',
          'summary': 'Outdated OpenSSH package detected on Debian 12 VM.',
      },
      {
          'project_id': 'example-payments-prod',
          'resource_type': 'cloud_run',
          'location': 'us-central1',
          'resource_name': 'billing-webhook-svc',
          'finding_id': 'CVE-2026-4610',
          'finding_kind': 'cve',
          'tier': 'tier-1',
          'cvss_score': 7.6,
          'internet_exposed': False,
          'fix_available': True,
          'exploit_known': False,
          'package_name': 'cryptography',
          'installed_version': '42.0.2',
          'fixed_version': '42.0.8',
          'summary': 'Outdated TLS/crypto wheel in Cloud Run serving image.',
      },
      {
          'project_id': 'example-payments-prod',
          'resource_type': 'cloud_sql',
          'location': 'us-central1',
          'resource_name': 'ledger-pg-primary',
          'finding_id': 'CVE-2026-4219',
          'finding_kind': 'cve',
          'tier': 'tier-0',
          'cvss_score': 7.8,
          'internet_exposed': False,
          'fix_available': True,
          'exploit_known': False,
          'package_name': 'postgresql',
          'installed_version': '16.2',
          'fixed_version': '16.4',
          'summary': 'Pending minor PostgreSQL 16 maintenance patch.',
      },
      {
          'project_id': 'example-payments-prod',
          'resource_type': 'gce',
          'location': 'us-central1-b',
          'resource_name': 'hsm-proxy-vm-01',
          'finding_id': 'CVE-2026-4305',
          'finding_kind': 'cve',
          'tier': 'tier-0',
          'cvss_score': 9.1,
          'internet_exposed': False,
          'fix_available': True,
          'exploit_known': True,
          'package_name': 'linux-kernel',
          'installed_version': '6.1.100',
          'fixed_version': '6.1.112',
          'summary': 'Container-Optimized OS kernel vulnerability with known exploitation.',
      },
      {
          'project_id': 'example-analytics-prod',
          'resource_type': 'dataproc',
          'location': 'us-central1',
          'resource_name': 'daily-etl-cluster',
          'finding_id': 'CVE-2026-4411',
          'finding_kind': 'cve',
          'tier': 'tier-2',
          'cvss_score': 7.9,
          'internet_exposed': False,
          'fix_available': True,
          'exploit_known': False,
          'package_name': 'org.apache.spark:spark-core',
          'installed_version': '3.5.1',
          'fixed_version': '3.5.3',
          'summary': 'Apache Spark patch available on Dataproc 2.2 image.',
      },
      {
          'project_id': 'example-analytics-prod',
          'resource_type': 'vertex_ai',
          'location': 'us-central1',
          'resource_name': 'fraud-scoring-endpoint',
          'finding_id': 'CVE-2026-4507',
          'finding_kind': 'cve',
          'tier': 'tier-1',
          'cvss_score': 8.2,
          'internet_exposed': True,
          'fix_available': False,
          'exploit_known': False,
          'package_name': 'openssl',
          'installed_version': '3.0.14',
          'fixed_version': '',
          'summary': 'Upstream serving container vulnerability awaiting vendor patch.',
      },
  )
