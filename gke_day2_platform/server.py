"""Cloud Run HTTP server, management web console, and CLI entrypoint."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Sequence
import dataclasses
import json
import os
import pathlib
import re
from typing import Literal

from absl import app
from absl import flags
from absl import logging
import fastapi
from fastapi import responses
from google.adk import runners
from google.genai import types
import pydantic
import uvicorn

from gke_day2_platform import agents as day2_agents
from gke_day2_platform import auth
from gke_day2_platform import cloud_resources
from gke_day2_platform import contacts
from gke_day2_platform import gke_tools
from gke_day2_platform import guardrails
from gke_day2_platform import models
from gke_day2_platform import pdf_report
from gke_day2_platform import security
from gke_day2_platform import smoke_detector
from gke_day2_platform import store

_WEB_DIR = pathlib.Path(__file__).resolve().parent / 'web'

_MODE = flags.DEFINE_enum(
    'mode',
    default='cli',
    enum_values=['cli', 'server'],
    help='Execution mode: single CLI invocation or FastAPI Cloud Run server.',
)
_AUTONOMY_LEVEL = flags.DEFINE_enum(
    'autonomy_level',
    default='L0',
    enum_values=['L0', 'L1', 'L2', 'L3'],
    help='Bounded autonomy tier enforced by PolicyGate.',
)
_EXECUTION_MODE = flags.DEFINE_enum(
    'execution_mode',
    default='notification_only',
    enum_values=['dry_run', 'notification_only', 'automatic'],
    help='Operating mode: dry_run, notification_only (report), or automatic.',
)
_SCOPE_TYPE = flags.DEFINE_enum(
    'scope_type',
    default='single_project',
    enum_values=['single_project', 'multi_project', 'folder', 'organization'],
    help='Default evaluation scope: single_project, multi_project, folder, or organization.',
)
_TARGET_PROJECT_IDS = flags.DEFINE_string(
    'target_project_ids',
    default='',
    help='Comma-separated GCP project IDs for multi_project (or single_project).',
)
_FOLDER_ID = flags.DEFINE_string(
    'folder_id',
    default='',
    help='GCP folder numeric ID used when scope_type=folder.',
)
_ORGANIZATION_ID = flags.DEFINE_string(
    'organization_id',
    default='',
    help='GCP organization numeric ID used when scope_type=organization.',
)
_RESOURCE_TYPES = flags.DEFINE_string(
    'resource_types',
    default='gke,cloud_run,cloud_sql,gce,dataproc,vertex_ai',
    help='Comma-separated GCP services to evaluate.',
)
_CLUSTER_MODE = flags.DEFINE_enum(
    'cluster_mode',
    default='memory',
    enum_values=['memory', 'gke'],
    help='GKE cluster backend: in-memory fixture or live Kubernetes API.',
)
_INVENTORY_MODE = flags.DEFINE_enum(
    'inventory_mode',
    default='memory',
    enum_values=['memory', 'gcp'],
    help='Org discovery & multi-service inventory backend: memory or gcp (CAI).',
)
_CONTACTS_MODE = flags.DEFINE_enum(
    'contacts_mode',
    default='memory',
    enum_values=['memory', 'gcp'],
    help='Essential Contacts backend: in-memory fixture or live GCP v1 API.',
)
_SECURITY_MODE = flags.DEFINE_enum(
    'security_mode',
    default='memory',
    enum_values=['memory', 'baseline', 'gcp'],
    help=(
        'Security scanner mode: memory (posture baselines + fixture CVEs), '
        'baseline (deterministic asset posture rules only), or gcp (baselines '
        '+ Security Command Center v1 + Artifact Analysis).'
    ),
)
_TELEMETRY_MODE = flags.DEFINE_enum(
    'telemetry_mode',
    default='memory',
    enum_values=['memory', 'gcp'],
    help=(
        'Smoke Detector time-series backend: memory (sample trajectories) or '
        'gcp (Cloud Monitoring v3 ListTimeSeries).'
    ),
)
_STATE_MODE = flags.DEFINE_enum(
    'state_mode',
    default='memory',
    enum_values=['memory', 'firestore'],
    help=(
        'Persistence backend for reports, runs, findings, remediations, and '
        'console users: memory (ephemeral) or firestore (Cloud Firestore Native).'
    ),
)
_FIRESTORE_DATABASE = flags.DEFINE_string(
    'firestore_database',
    default='(default)',
    help='Cloud Firestore database ID when --state_mode=firestore.',
)
_DEFAULT_PROJECT_ID = flags.DEFINE_string(
    'default_project_id',
    default='',
    help='Default GCP project ID (falls back to GOOGLE_CLOUD_PROJECT).',
)
_DEV_USER_EMAIL = flags.DEFINE_string(
    'dev_user_email',
    default='',
    help='Local dev fallback email when IAP identity header is absent.',
)
_AUTH_MODE = flags.DEFINE_enum(
    'auth_mode',
    default='iap_header',
    enum_values=['iap_strict', 'iap_header', 'dev'],
    help=(
        'HTTP authentication mode: iap_strict (verified Google IAP JWT / '
        'OIDC Bearer only), iap_header (IAP JWT when present or trusted IAP '
        'email header), or dev (local fallback).'
    ),
)
_IAP_EXPECTED_AUDIENCE = flags.DEFINE_string(
    'iap_expected_audience',
    default=os.environ.get('IAP_EXPECTED_AUDIENCE', ''),
    help='Expected IAP JWT aud claim (/projects/<num>/global/backendServices/<id>).',
)
_IAP_PROJECT_NUMBER = flags.DEFINE_string(
    'iap_project_number',
    default=os.environ.get('IAP_PROJECT_NUMBER', ''),
    help='GCP project number used to validate IAP JWT backendServices audience.',
)
_OIDC_EXPECTED_AUDIENCE = flags.DEFINE_string(
    'oidc_expected_audience',
    default=os.environ.get('OIDC_EXPECTED_AUDIENCE', ''),
    help='Expected Google OIDC audience for service-to-service Bearer calls.',
)
_ALLOWED_OIDC_EMAILS = flags.DEFINE_string(
    'allowed_oidc_emails',
    default=os.environ.get('ALLOWED_OIDC_EMAILS', ''),
    help='Comma-separated service account emails allowed for OIDC Bearer auth.',
)
_BOOTSTRAP_ADMIN_EMAIL = flags.DEFINE_string(
    'bootstrap_admin_email',
    default=os.environ.get('BOOTSTRAP_ADMIN_EMAIL', ''),
    help='Comma-separated Google account email(s) seeded as console admin.',
)
_INVOKER_SA_EMAIL = flags.DEFINE_string(
    'invoker_sa_email',
    default=os.environ.get('INVOKER_SA_EMAIL', ''),
    help='Service account email seeded as operator for Scheduler/PubSub OIDC.',
)
_AUTO_PROVISION_IAP_VIEWER = flags.DEFINE_boolean(
    'auto_provision_iap_viewer',
    default=False,
    help='Auto-provision verified IAP Google accounts as console viewers.',
)
_PUBLIC_LB_ENABLED = flags.DEFINE_boolean(
    'public_lb_enabled',
    default=False,
    help='Indicates the service is fronted by an External LB + IAP.',
)
_PROMPT = flags.DEFINE_string(
    'prompt',
    default=(
        'Run drift, FinOps rightsizing, and security evaluations across GKE, '
        'Cloud SQL, GCE, Dataproc, and Vertex AI.'
    ),
    help='Prompt executed when --mode=cli.',
)
_PORT = flags.DEFINE_integer(
    'port',
    default=int(os.environ.get('PORT', '8080')),
    help='HTTP port for FastAPI server mode (defaults to $PORT or 8080).',
    lower_bound=1,
    upper_bound=65535,
)

_LEVEL_MAP = {
    'L0': models.AutonomyLevel.L0_OBSERVER,
    'L1': models.AutonomyLevel.L1_PR_COPILOT,
    'L2': models.AutonomyLevel.L2_ASSISTED,
    'L3': models.AutonomyLevel.L3_BOUNDED,
}

_ALL_ROLES = frozenset({
    models.UserRole.VIEWER,
    models.UserRole.OPERATOR,
    models.UserRole.ADMIN,
})
_OPERATOR_ROLES = frozenset({
    models.UserRole.OPERATOR,
    models.UserRole.ADMIN,
})
_ADMIN_ROLES = frozenset({models.UserRole.ADMIN})

WorkflowType = Literal[
    'full_audit',
    'sre_triage',
    'drift_check',
    'finops',
    'secops',
    'smoke_detector',
]


@dataclasses.dataclass
class _RuntimeScopeConfig:
  scope_type: models.ScopeType
  target_project_ids: tuple[str, ...]
  folder_id: str
  organization_id: str
  enabled_resource_types: tuple[models.ResourceType, ...]


_EMAIL_PATTERN = r'^[^@\s]+@[^@\s]+\.[^@\s]+$'
_SAFE_FILENAME_RE = re.compile(r'[^A-Za-z0-9._-]')
_SECURITY_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
    "base-uri 'self'; form-action 'self'"
)


class Day2RunRequest(pydantic.BaseModel):
  """HTTP payload accepted by POST /v1/day2/run (ChatOps or scheduler)."""

  user_id: str = pydantic.Field(default='platform-ops', max_length=128)
  session_id: str = pydantic.Field(default='default-session', max_length=128)
  scope_type: models.ScopeType | None = None
  project_ids: list[str] | None = None
  folder_id: str | None = None
  organization_id: str | None = None
  resource_types: list[models.ResourceType] | None = None
  prompt: str = pydantic.Field(min_length=1, max_length=8000)
  execution_mode: models.ExecutionMode | None = None


class Day2RunResponse(pydantic.BaseModel):
  """Structured HTTP response returned by the ADK Day-2 runtime."""

  autonomy_level: str
  execution_mode: str
  scope_type: str
  project_ids: list[str]
  resource_types: list[str]
  response_text: str
  audit_events: int
  admin_reports_sent: int


class SettingsUpdateRequest(pydantic.BaseModel):
  """Admin update payload for mode, thresholds, scope, and GCP services."""

  autonomy_level: Literal['L0', 'L1', 'L2', 'L3'] | None = None
  execution_mode: models.ExecutionMode | None = None
  max_blast_radius_ratio: float | None = pydantic.Field(
      default=None, gt=0.0, le=1.0
  )
  min_confidence: float | None = pydantic.Field(default=None, ge=0.0, le=1.0)
  scope_type: models.ScopeType | None = None
  target_project_ids: list[str] | None = None
  folder_id: str | None = None
  organization_id: str | None = None
  enabled_resource_types: list[models.ResourceType] | None = pydantic.Field(
      default=None, min_length=1
  )
  default_project_id: str | None = None


class ProcessCreateRequest(pydantic.BaseModel):
  """Manual trigger payload across projects, a folder, or an organization."""

  scope_type: models.ScopeType | None = None
  project_ids: list[str] | None = None
  folder_id: str | None = None
  organization_id: str | None = None
  resource_types: list[models.ResourceType] | None = None
  location: str = ''
  cluster_name: str = ''
  namespace: str = ''
  workflow: WorkflowType = 'full_audit'
  execution_mode: models.ExecutionMode | None = None
  desired_specs_json: str = pydantic.Field(default='', max_length=200000)
  horizon_hours: float = pydantic.Field(
      default=smoke_detector.DEFAULT_HORIZON_HOURS, gt=0.0, le=168.0
  )


class ContactOverrideRequest(pydantic.BaseModel):
  """Adds or updates a project-local Essential Contacts override."""

  email: str = pydantic.Field(
      min_length=3, max_length=254, pattern=_EMAIL_PATTERN
  )
  categories: list[str] = pydantic.Field(min_length=1)
  language_tag: str = pydantic.Field(default='en', max_length=16)


class RemediationExecuteRequest(pydantic.BaseModel):
  """Manual execution trigger for a pending or approved remediation."""

  dry_run: bool = False


class RemediationRejectRequest(pydantic.BaseModel):
  """Manual rejection reason recorded for audit traceability."""

  reason: str = pydantic.Field(min_length=1, max_length=1000)


class UserCreateRequest(pydantic.BaseModel):
  """Creates a managed console user with scoped RBAC role and projects."""

  email: str = pydantic.Field(
      min_length=3, max_length=254, pattern=_EMAIL_PATTERN
  )
  display_name: str = pydantic.Field(min_length=1, max_length=128)
  role: models.UserRole = models.UserRole.VIEWER
  assigned_projects: list[str] = pydantic.Field(default_factory=list)


class UserUpdateRequest(pydantic.BaseModel):
  """Updates role, project scope, display name, or active state."""

  display_name: str | None = None
  role: models.UserRole | None = None
  assigned_projects: list[str] | None = None
  active: bool | None = None


def create_runtime(
    autonomy_level: models.AutonomyLevel,
    cluster_mode: str = 'memory',
    execution_mode: models.ExecutionMode = (
        models.ExecutionMode.NOTIFICATION_ONLY
    ),
    contacts_mode: str = 'memory',
    inventory_mode: str = 'memory',
    security_mode: str = 'memory',
    telemetry_mode: str = 'memory',
    state_mode: str = 'memory',
    firestore_database: str = '(default)',
    default_project_id: str = models.DEFAULT_PROJECT_ID,
    default_folder_id: str = '',
    default_organization_id: str = '',
    known_projects: tuple[str, ...] = (),
    contacts_resolver: contacts.EssentialContactsResolver | None = None,
    resource_data_source: (
        cloud_resources.CloudResourceDataSource | None
    ) = None,
    scope_resolver: cloud_resources.ProjectScopeResolver | None = None,
    security_scanner: security.SecurityScanner | None = None,
    metric_series_provider: (
        smoke_detector.MetricSeriesProvider | None
    ) = None,
) -> tuple[
    runners.InMemoryRunner, guardrails.PolicyGate, gke_tools.GkeDay2Toolset
]:
  """Initializes PolicyGate, resolvers, scanners, tools, and ADK runner."""
  gate = guardrails.PolicyGate(
      configured_level=autonomy_level,
      execution_mode=execution_mode,
  )
  data_source: gke_tools.ClusterDataSource = (
      gke_tools.KubernetesClusterDataSource(
          use_in_cluster=True, default_project_id=default_project_id
      )
      if cluster_mode == 'gke'
      else gke_tools.InMemoryClusterDataSource()
  )
  seed_projects = tuple(dict.fromkeys((default_project_id, *known_projects)))
  resolved_contacts = contacts_resolver or (
      contacts.GcpEssentialContactsResolver(known_projects=seed_projects)
      if contacts_mode == 'gcp'
      else contacts.InMemoryEssentialContactsResolver()
  )
  resolved_resources = resource_data_source or (
      cloud_resources.GcpCloudAssetDataSource()
      if inventory_mode == 'gcp'
      else cloud_resources.InMemoryCloudResourceDataSource()
  )
  resolved_scope = scope_resolver or (
      cloud_resources.GcpProjectScopeResolver(
          known_projects=seed_projects,
          default_folder_id=default_folder_id,
          default_organization_id=default_organization_id,
      )
      if inventory_mode == 'gcp'
      else cloud_resources.InMemoryProjectScopeResolver()
  )
  resolved_scanner: security.SecurityScanner = security_scanner or (
      security.CompositeSecurityScanner((
          security.PostureBaselineScanner(),
          security.GcpSecurityCommandCenterScanner(),
          security.GcpArtifactAnalysisScanner(),
      ))
      if security_mode == 'gcp'
      else security.PostureBaselineScanner()
  )
  resolved_telemetry: smoke_detector.MetricSeriesProvider = (
      metric_series_provider
      or (
          smoke_detector.GcpCloudMonitoringSeriesProvider()
          if telemetry_mode == 'gcp'
          else smoke_detector.InMemoryMetricSeriesProvider()
      )
  )
  toolset = gke_tools.GkeDay2Toolset(
      data_source=data_source,
      policy_gate=gate,
      contacts_resolver=resolved_contacts,
      default_project_id=default_project_id,
      resource_data_source=resolved_resources,
      scope_resolver=resolved_scope,
      security_scanner=resolved_scanner,
      security_mode=security_mode,
      metric_series_provider=resolved_telemetry,
      telemetry_mode=telemetry_mode,
  )
  root_agent = day2_agents.build_day2_platform_agent(
      toolset=toolset, policy_gate=gate
  )
  runner = runners.InMemoryRunner(agent=root_agent, app_name='gke-day2-mvp')
  return runner, gate, toolset


async def run_prompt(
    runner: runners.InMemoryRunner,
    user_id: str,
    session_id: str,
    prompt: str,
) -> str:
  """Executes a single turn through the ADK runner and collects final text."""
  session = await runner.session_service.get_session(
      app_name=runner.app_name, user_id=user_id, session_id=session_id
  )
  if session is None:
    await runner.session_service.create_session(
        app_name=runner.app_name, user_id=user_id, session_id=session_id
    )
  content = types.Content(
      role='user', parts=[types.Part.from_text(text=prompt)]
  )
  chunks: list[str] = []
  async for event in runner.run_async(
      user_id=user_id, session_id=session_id, new_message=content
  ):
    if event.content and event.content.parts:
      for part in event.content.parts:
        if part.text:
          chunks.append(part.text)
  return '\n'.join(chunks)


def _sync_toolset_reports(
    toolset: gke_tools.GkeDay2Toolset, state: store.PlatformStateStore
) -> None:
  for report in toolset.admin_reports:
    if state.get_report(report['report_id']) is None:
      state.save_report(report)


def _seed_bootstrap_users(
    state: store.PlatformStateStore,
    *,
    bootstrap_admin_emails: Sequence[str],
    invoker_sa_email: str,
    assigned_projects: tuple[str, ...],
) -> None:
  """Seeds initial Google Cloud admin users and invoker SA into the store."""
  for email in bootstrap_admin_emails:
    normalized = email.strip().lower()
    if not normalized:
      continue
    existing = state.find_user_by_email(normalized)
    if existing is None:
      state.save_user(
          models.ConsoleUser(
              user_id=store.new_id('usr'),
              email=normalized,
              display_name=normalized.split('@', 1)[0],
              role=models.UserRole.ADMIN,
              assigned_projects=assigned_projects,
              active=True,
          )
      )
    elif existing.role != models.UserRole.ADMIN or not existing.active:
      state.save_user(
          dataclasses.replace(
              existing,
              role=models.UserRole.ADMIN,
              active=True,
          )
      )
  invoker = invoker_sa_email.strip().lower()
  if invoker and state.find_user_by_email(invoker) is None:
    state.save_user(
        models.ConsoleUser(
            user_id=store.new_id('usr'),
            email=invoker,
            display_name='GCP Scheduler/PubSub Invoker',
            role=models.UserRole.OPERATOR,
            assigned_projects=assigned_projects,
            active=True,
        )
    )


def _check_project_access(user: models.ConsoleUser, project_id: str) -> None:
  if (
      user.role != models.UserRole.ADMIN
      and project_id not in user.assigned_projects
  ):
    raise fastapi.HTTPException(
        status_code=403,
        detail=f'User {user.email} is not assigned to project {project_id}.',
    )


def _resolve_request_scope(
    *,
    scope_type: models.ScopeType | None,
    project_ids: Sequence[str] | None,
    folder_id: str | None = None,
    organization_id: str | None,
    defaults: _RuntimeScopeConfig,
    toolset: gke_tools.GkeDay2Toolset,
    actor: models.ConsoleUser,
) -> tuple[models.EvaluationScope, tuple[str, ...]]:
  chosen_type = scope_type or defaults.scope_type
  chosen_projects = (
      tuple(project_ids)
      if project_ids is not None
      else defaults.target_project_ids or (toolset.default_project_id,)
  )
  chosen_folder = (
      folder_id if folder_id is not None else defaults.folder_id
  )
  chosen_org = (
      organization_id if organization_id is not None else defaults.organization_id
  )
  if chosen_type == models.ScopeType.ORGANIZATION:
    chosen_projects = ()
    chosen_folder = ''
  elif chosen_type == models.ScopeType.FOLDER:
    chosen_projects = ()
    chosen_org = ''
  else:
    chosen_folder = ''
    chosen_org = ''
  try:
    normalized = cloud_resources.validate_scope(
        models.EvaluationScope(
            scope_type=chosen_type,
            project_ids=chosen_projects,
            folder_id=chosen_folder,
            organization_id=chosen_org,
        )
    )
    resolved_projects = toolset.scope_resolver.resolve_projects(normalized)
  except ValueError as exc:
    raise fastapi.HTTPException(status_code=422, detail=str(exc)) from exc
  for pid in resolved_projects:
    _check_project_access(actor, pid)
  return normalized, resolved_projects


def _format_report_markdown(report: models.AdminReportDict) -> str:
  recipients = ', '.join(report['recipients']) or '_none resolved_'
  categories = ', '.join(report['contact_categories']) or '_none_'
  rules = '\n'.join(f'- {r}' for r in report['violated_rules']) or '- None'
  patch = report['recommended_patch_yaml'] or '# No patch payload attached.'
  return (
      f"# Day-2 Report `{report['report_id']}`\n\n"
      f"- **Project:** `{report['project_id']}`\n"
      f"- **Service:** `{report['resource_type']}`\n"
      f"- **Resource:** `{report['resource_name'] or 'n/a'}`\n"
      f"- **Recommendation:** `{report['recommendation_id']}`\n"
      f"- **Timestamp (UTC):** `{report['timestamp_utc']}`\n"
      f"- **Action:** `{report['action_type']}`\n"
      f"- **Service Tier:** `{report['service_tier']}`\n"
      f"- **Disposition:** `{report['disposition']}`\n"
      f"- **Delivery Status:** `{report['delivery_status']}`\n"
      f"- **Human Approval Required:** `{report['requires_human_approval']}`\n"
      f"- **Essential Contacts Categories:** {categories}\n"
      f"- **Recipients:** {recipients}\n\n"
      f"## Summary\n\n{report['summary']}\n\n"
      f"## Security / Remediation Recommendation\n\n"
      f"{report['recommendation'] or '_See summary and recommended patch below._'}\n\n"
      f"## Routing Reason\n\n{report['reason']}\n\n"
      f"## Violated Rules\n\n{rules}\n\n"
      f"## Recommended Patch\n\n```yaml\n{patch}\n```\n"
  )


def _run_deterministic_workflow(
    req: ProcessCreateRequest,
    scope: models.EvaluationScope,
    target_projects: tuple[str, ...],
    resource_types: tuple[models.ResourceType, ...],
    actor: models.ConsoleUser,
    toolset: gke_tools.GkeDay2Toolset,
    gate: guardrails.PolicyGate,
    state: store.PlatformStateStore,
) -> models.ProcessRun:
  """Executes SRE, drift, FinOps, and SecOps across scoped projects/services."""
  effective_mode = req.execution_mode or gate.execution_mode
  run_id = store.new_id('run')
  started_at = store.utc_now_iso()
  findings: list[models.FindingRecord] = []
  report_ids: list[str] = []
  res_types_csv = ','.join(rt.value for rt in resource_types)

  desired_by_type: dict[str, list[dict[str, object]]] = {}
  if req.desired_specs_json.strip():
    try:
      raw_specs = json.loads(req.desired_specs_json)
    except json.JSONDecodeError as exc:
      raise fastapi.HTTPException(
          status_code=422, detail=f'Invalid desired_specs_json: {exc}'
      ) from exc
    default_rt = resource_types[0].value if len(resource_types) == 1 else 'gke'
    for item in raw_specs:
      rt_key = str(item.get('resource_type', default_rt))
      try:
        models.ResourceType(rt_key)
      except ValueError as exc:
        raise fastapi.HTTPException(
            status_code=422, detail=f'Unsupported resource_type: {rt_key!r}'
        ) from exc
      desired_by_type.setdefault(rt_key, []).append(item)

  with gate.override_execution_mode(effective_mode):
    for project_id in target_projects:
      snapshots = toolset.get_unified_resources(
          project_id=project_id,
          resource_types=resource_types,
          location=req.location,
          cluster_name=req.cluster_name,
          namespace=req.namespace,
      )
      tier_by_key = {(s.resource_type.value, s.name): s.tier for s in snapshots}

      if req.workflow in ('full_audit', 'sre_triage'):
        for snap in snapshots:
          metrics = toolset.query_resource_metrics(
              project_id, snap.resource_type.value, snap.location, snap.name
          )
          err_rate = float(metrics.get('error_rate') or 0.0)
          if snap.ready_units < snap.capacity_units or err_rate >= 0.01:
            logs = toolset.query_resource_logs(
                project_id, snap.resource_type.value, snap.location, snap.name
            )
            findings.append(
                models.FindingRecord(
                    finding_id=store.new_id('fnd'),
                    run_id=run_id,
                    project_id=project_id,
                    resource_type=snap.resource_type,
                    location=snap.location,
                    resource_name=snap.name,
                    category='sre',
                    severity='high',
                    summary=(
                        f'[{snap.resource_type.value}] {snap.name} degraded '
                        f'({snap.ready_units}/{snap.capacity_units} ready, '
                        f'error_rate={err_rate:.3f})'
                    ),
                    details={'metrics': metrics, 'logs': logs['log_lines']},
                )
            )

      if req.workflow in ('full_audit', 'drift_check') and desired_by_type:
        for rt_value, specs in desired_by_type.items():
          if models.ResourceType(rt_value) not in resource_types:
            continue
          drift_report = toolset.detect_resource_drift(
              project_id=project_id,
              resource_type=rt_value,
              desired_specs_json=json.dumps(specs),
              location=req.location,
          )
          for item in drift_report['findings']:
            res_name = str(item['resource_name'])
            loc = str(item['location'])
            res_enum = models.ResourceType(rt_value)
            tier = tier_by_key.get((rt_value, res_name), models.ServiceTier.TIER_2)
            rec_id = store.new_id('rem')
            summary = (
                f"[{rt_value}] Reconcile {item['field']} drift on {res_name} "
                f"({item['live_value']} -> {item['desired_value']})"
            )
            patch = (
                f"project_id: {project_id}\n"
                f"resource_type: {rt_value}\n"
                f"resource_name: {res_name}\n"
                f"{item['field']}: {item['desired_value']}"
            )
            outcome = toolset.dispatch_recommendation(
                recommendation_id=rec_id,
                action_type='propose_gitops_pr',
                service_tier=tier.value,
                target_ratio=0.10,
                dry_run_passed=True,
                confidence=0.90,
                summary=summary,
                project_id=project_id,
                resource_type=rt_value,
                resource_name=res_name,
                categories_csv='TECHNICAL',
                recommended_patch_yaml=patch,
            )
            report_id = _record_dispatch_artifacts(
                rec_id=rec_id,
                run_id=run_id,
                project_id=project_id,
                resource_type=res_enum,
                location=loc,
                resource_name=res_name,
                action_type='propose_gitops_pr',
                service_tier=tier,
                target_ratio=0.10,
                confidence=0.90,
                summary=summary,
                branch=f'day2/drift-{rt_value}-{res_name}',
                patch=patch,
                outcome=outcome,
                state=state,
            )
            if report_id:
              report_ids.append(report_id)
            findings.append(
                models.FindingRecord(
                    finding_id=store.new_id('fnd'),
                    run_id=run_id,
                    project_id=project_id,
                    resource_type=res_enum,
                    location=loc,
                    resource_name=res_name,
                    category='drift',
                    severity=str(item['severity']),
                    summary=summary,
                    details=item,
                )
            )

      if req.workflow in ('full_audit', 'finops'):
        finops_report = toolset.evaluate_scope_finops(
            scope_type='single_project',
            project_ids_csv=project_id,
            resource_types_csv=res_types_csv,
        )
        for item in finops_report['assessments']:
          rt_value = str(item['resource_type'])
          res_enum = models.ResourceType(rt_value)
          res_name = str(item['resource_name'])
          loc = str(item['location'])
          if req.location and loc != req.location:
            continue
          tier = models.ServiceTier(str(item['tier']))
          rule_id = str(item['rule_id'])
          action_type = str(item['remediation_action'])
          confidence = float(item['confidence'])
          summary = str(item['summary'])
          recommendation = str(item['recommendation'])
          patch = str(item['remediation_patch_yaml'])
          rec_id = store.new_id('rem')
          outcome = toolset.dispatch_recommendation(
              recommendation_id=rec_id,
              action_type=action_type,
              service_tier=tier.value,
              target_ratio=0.10,
              dry_run_passed=True,
              confidence=confidence,
              summary=summary,
              project_id=project_id,
              resource_type=rt_value,
              resource_name=res_name,
              categories_csv='BILLING,TECHNICAL',
              recommendation=recommendation,
              recommended_patch_yaml=patch,
          )
          report_id = _record_dispatch_artifacts(
              rec_id=rec_id,
              run_id=run_id,
              project_id=project_id,
              resource_type=res_enum,
              location=loc,
              resource_name=res_name,
              action_type=action_type,
              service_tier=tier,
              target_ratio=0.10,
              confidence=confidence,
              summary=summary,
              branch=f'day2/finops-{rt_value}-{rule_id.lower()}',
              patch=patch,
              recommendation=recommendation,
              fix_available=action_type != 'publish_admin_report',
              outcome=outcome,
              state=state,
          )
          if report_id:
            report_ids.append(report_id)
          findings.append(
              models.FindingRecord(
                  finding_id=store.new_id('fnd'),
                  run_id=run_id,
                  project_id=project_id,
                  resource_type=res_enum,
                  location=loc,
                  resource_name=res_name,
                  category='finops',
                  severity=str(item['severity']),
                  summary=summary,
                  details=item,
              )
          )

      if req.workflow in ('full_audit', 'secops'):
        sec_report = toolset.evaluate_scope_security(
            scope_type='single_project',
            project_ids_csv=project_id,
            resource_types_csv=res_types_csv,
        )
        for item in sec_report['findings']:
          rt_value = str(item['resource_type'])
          res_enum = models.ResourceType(rt_value)
          res_name = str(item['resource_name'])
          loc = str(item['location'])
          if req.location and loc != req.location:
            continue
          tier = models.ServiceTier(str(item['tier']))
          finding_code = str(item['finding_id'])
          finding_kind = str(item.get('finding_kind') or 'cve')
          severity = str(item.get('severity') or 'MEDIUM').lower()
          fix_avail = bool(item.get('fix_available', False))
          action_type = str(
              item.get('remediation_action') or 'propose_gitops_pr'
          )
          recommendation = str(item.get('recommendation') or '')
          patch = str(item.get('remediation_patch_yaml') or '')
          confidence = 0.90 if fix_avail else 0.50
          rec_id = store.new_id('rem')
          pkg = str(item.get('package_name') or '')
          fixed_ver = str(item.get('fixed_version') or '')
          detail_tag = f' [{pkg} -> {fixed_ver}]' if pkg and fixed_ver else ''
          summary = (
              f'[{rt_value}/{severity.upper()}] {finding_code} on {res_name}'
              f'{detail_tag} (score {item["priority_score"]}, tier {tier.value})'
          )
          outcome = toolset.dispatch_recommendation(
              recommendation_id=rec_id,
              action_type=action_type,
              service_tier=tier.value,
              target_ratio=0.10,
              dry_run_passed=True,
              confidence=confidence,
              summary=summary,
              project_id=project_id,
              resource_type=rt_value,
              resource_name=res_name,
              categories_csv='SECURITY,TECHNICAL',
              recommendation=recommendation,
              recommended_patch_yaml=patch,
          )
          report_id = _record_dispatch_artifacts(
              rec_id=rec_id,
              run_id=run_id,
              project_id=project_id,
              resource_type=res_enum,
              location=loc,
              resource_name=res_name,
              action_type=action_type,
              service_tier=tier,
              target_ratio=0.10,
              confidence=confidence,
              summary=summary,
              branch=f'day2/secops-{rt_value}-{finding_code.lower()}',
              patch=patch,
              recommendation=recommendation,
              fix_available=fix_avail,
              outcome=outcome,
              state=state,
          )
          if report_id:
            report_ids.append(report_id)
          findings.append(
              models.FindingRecord(
                  finding_id=store.new_id('fnd'),
                  run_id=run_id,
                  project_id=project_id,
                  resource_type=res_enum,
                  location=loc,
                  resource_name=res_name,
                  category='posture' if finding_kind == 'posture' else 'cve',
                  severity=severity,
                  summary=summary,
                  details=item,
              )
          )

      if req.workflow in ('full_audit', 'smoke_detector'):
        fc_report = toolset.run_smoke_detector(
            scope_type='single_project',
            project_ids_csv=project_id,
            resource_types_csv=res_types_csv,
            horizon_hours=req.horizon_hours,
        )
        for fc in fc_report['forecasts']:
          rt_value = str(fc['resource_type'])
          res_enum = models.ResourceType(rt_value)
          res_name = str(fc['resource_name'])
          loc = str(fc['location'])
          if req.location and loc != req.location:
            continue
          status = str(fc['status'])
          summary = str(fc['summary'])
          findings.append(
              models.FindingRecord(
                  finding_id=store.new_id('fnd'),
                  run_id=run_id,
                  project_id=project_id,
                  resource_type=res_enum,
                  location=loc,
                  resource_name=res_name,
                  category='smoke_detector',
                  severity=str(fc['severity']),
                  summary=summary,
                  details=fc,
              )
          )
          if status not in ('critical_imminent', 'warning_trending'):
            continue
          tier = models.ServiceTier(str(fc['tier']))
          action_type = str(fc['remediation_action'])
          confidence = float(fc['confidence'])
          recommendation = f"{fc['likely_issue']} {fc['recommendation']}"
          patch = str(fc['remediation_patch_yaml'])
          rec_id = store.new_id('rem')
          outcome = toolset.dispatch_recommendation(
              recommendation_id=rec_id,
              action_type=action_type,
              service_tier=tier.value,
              target_ratio=0.10,
              dry_run_passed=True,
              confidence=confidence,
              summary=summary,
              project_id=project_id,
              resource_type=rt_value,
              resource_name=res_name,
              categories_csv='TECHNICAL_INCIDENTS,TECHNICAL',
              recommendation=recommendation,
              recommended_patch_yaml=patch,
          )
          report_id = _record_dispatch_artifacts(
              rec_id=rec_id,
              run_id=run_id,
              project_id=project_id,
              resource_type=res_enum,
              location=loc,
              resource_name=res_name,
              action_type=action_type,
              service_tier=tier,
              target_ratio=0.10,
              confidence=confidence,
              summary=summary,
              branch=f"day2/smoke-{rt_value}-{fc['metric_name']}",
              patch=patch,
              recommendation=recommendation,
              outcome=outcome,
              state=state,
          )
          if report_id:
            report_ids.append(report_id)

  state.add_findings(findings)
  _sync_toolset_reports(toolset, state)
  gate.record_audit(
      agent_name=actor.email,
      tool_name=f'process:{req.workflow}',
      allowed=True,
      summary=(
          f'run={run_id} scope={scope.scope_type.value} '
          f'projects={len(target_projects)} services={res_types_csv} '
          f'mode={effective_mode.value} findings={len(findings)} '
          f'reports={len(report_ids)}'
      ),
  )
  run = models.ProcessRun(
      run_id=run_id,
      scope_type=scope.scope_type,
      target_project_ids=target_projects,
      folder_id=scope.folder_id,
      organization_id=scope.organization_id,
      resource_types=resource_types,
      cluster_name=req.cluster_name,
      workflow=req.workflow,
      execution_mode=effective_mode,
      status=models.ProcessStatus.COMPLETED,
      initiated_by=actor.email,
      started_at_utc=started_at,
      finished_at_utc=store.utc_now_iso(),
      summary=(
          f'{len(target_projects)} project(s), {len(resource_types)} '
          f'service(s): {len(findings)} finding(s), {len(report_ids)} '
          f'report(s) in {effective_mode.value} mode.'
      ),
      finding_count=len(findings),
      report_ids=tuple(report_ids),
  )
  return state.save_process(run)


def _record_dispatch_artifacts(
    *,
    rec_id: str,
    run_id: str,
    project_id: str,
    resource_type: models.ResourceType,
    location: str,
    resource_name: str,
    action_type: str,
    service_tier: models.ServiceTier,
    target_ratio: float,
    confidence: float,
    summary: str,
    branch: str,
    patch: str,
    outcome: models.RecommendationDispatchDict,
    state: store.PlatformStateStore,
    recommendation: str = '',
    fix_available: bool = True,
) -> str:
  admin_report = outcome.get('admin_report')
  report_id = admin_report['report_id'] if admin_report else ''
  if admin_report:
    state.save_report(admin_report)
  if outcome.get('executed'):
    status = models.RemediationStatus.EXECUTED
    exec_status = str(outcome.get('execution_result', {}).get('status', 'ok'))
  elif (
      outcome.get('disposition')
      == models.RecommendationDisposition.DRY_RUN.value
  ):
    status = models.RemediationStatus.DRY_RUN_PREVIEW
    exec_status = 'simulated_dry_run'
  else:
    status = models.RemediationStatus.PENDING_REVIEW
    exec_status = (
        admin_report['delivery_status'] if admin_report else 'pending'
    )
  state.save_remediation(
      models.RemediationRecord(
          remediation_id=rec_id,
          run_id=run_id,
          project_id=project_id,
          resource_type=resource_type,
          location=location,
          resource_name=resource_name,
          action_type=action_type,
          service_tier=service_tier,
          target_ratio=target_ratio,
          confidence=confidence,
          dry_run_passed=True,
          summary=summary,
          repo='example-org/gitops-gke',
          branch=branch,
          recommended_patch_yaml=patch,
          status=status,
          recommendation=recommendation,
          fix_available=fix_available,
          report_id=report_id,
          execution_status=exec_status,
      )
  )
  return report_id


def build_fastapi_app(
    autonomy_level: models.AutonomyLevel,
    cluster_mode: str = 'memory',
    execution_mode: models.ExecutionMode = (
        models.ExecutionMode.NOTIFICATION_ONLY
    ),
    contacts_mode: str = 'memory',
    inventory_mode: str = 'memory',
    security_mode: str = 'memory',
    telemetry_mode: str = 'memory',
    state_mode: str = 'memory',
    firestore_database: str = '(default)',
    default_project_id: str = models.DEFAULT_PROJECT_ID,
    scope_type: models.ScopeType = models.ScopeType.SINGLE_PROJECT,
    target_project_ids: tuple[str, ...] = (),
    folder_id: str = '',
    organization_id: str = '',
    enabled_resource_types: tuple[models.ResourceType, ...] = (
        models.ALL_RESOURCE_TYPES
    ),
    dev_user_email: str = '',
    auth_mode: models.AuthMode | str = models.AuthMode.IAP_HEADER,
    iap_expected_audience: str = '',
    iap_project_number: str = '',
    oidc_expected_audience: str = '',
    allowed_oidc_emails: Sequence[str] = (),
    bootstrap_admin_emails: Sequence[str] = (),
    invoker_sa_email: str = '',
    auto_provision_iap_viewer: bool = False,
    public_lb_enabled: bool = False,
    auth_verifier: auth.GoogleAuthVerifier | None = None,
    state_store: store.PlatformStateStore | None = None,
    contacts_resolver: contacts.EssentialContactsResolver | None = None,
    resource_data_source: (
        cloud_resources.CloudResourceDataSource | None
    ) = None,
    scope_resolver: cloud_resources.ProjectScopeResolver | None = None,
    security_scanner: security.SecurityScanner | None = None,
    metric_series_provider: (
        smoke_detector.MetricSeriesProvider | None
    ) = None,
) -> fastapi.FastAPI:
  """Constructs the FastAPI service and Day-2 management web interface."""
  resolved_auth_mode = (
      auth_mode
      if isinstance(auth_mode, models.AuthMode)
      else models.AuthMode(auth_mode)
  )
  initial_projects = target_project_ids or (default_project_id,)
  initial_folder = cloud_resources.normalize_folder_id(folder_id) or (
      models.DEFAULT_FOLDER_ID if inventory_mode == 'memory' else ''
  )
  initial_org = cloud_resources.normalize_organization_id(organization_id) or (
      models.DEFAULT_ORGANIZATION_ID if inventory_mode == 'memory' else ''
  )
  scope_cfg = _RuntimeScopeConfig(
      scope_type=scope_type,
      target_project_ids=initial_projects,
      folder_id=initial_folder,
      organization_id=initial_org,
      enabled_resource_types=cloud_resources.parse_resource_types(
          enabled_resource_types
      ),
  )
  runner, gate, toolset = create_runtime(
      autonomy_level=autonomy_level,
      cluster_mode=cluster_mode,
      execution_mode=execution_mode,
      contacts_mode=contacts_mode,
      inventory_mode=inventory_mode,
      security_mode=security_mode,
      telemetry_mode=telemetry_mode,
      default_project_id=default_project_id,
      default_folder_id=initial_folder,
      default_organization_id=initial_org,
      known_projects=initial_projects,
      contacts_resolver=contacts_resolver,
      resource_data_source=resource_data_source,
      scope_resolver=scope_resolver,
      security_scanner=security_scanner,
      metric_series_provider=metric_series_provider,
  )
  if state_store is not None:
    state: store.PlatformStateStore = state_store
  elif state_mode == 'firestore':
    state = store.FirestoreStateStore(
        project_id=default_project_id,
        database=firestore_database,
        seed_defaults=resolved_auth_mode != models.AuthMode.IAP_STRICT,
    )
  else:
    state = store.InMemoryStateStore(
        seed_defaults=resolved_auth_mode != models.AuthMode.IAP_STRICT
    )

  # Restore persisted allowlisted runtime config & contact overrides on startup.
  # Auth/IAP boundaries remain strictly immutable from Cloud Run startup flags.
  try:
    persisted_cfg = state.get_runtime_config()
    if persisted_cfg:
      if 'autonomy_level' in persisted_cfg and str(persisted_cfg['autonomy_level']) in _LEVEL_MAP:
        gate.configured_level = _LEVEL_MAP[str(persisted_cfg['autonomy_level'])]
      if 'execution_mode' in persisted_cfg:
        try:
          gate.execution_mode = models.ExecutionMode(str(persisted_cfg['execution_mode']))
        except ValueError:
          pass
      if 'max_blast_radius_ratio' in persisted_cfg:
        ratio = float(persisted_cfg['max_blast_radius_ratio'])
        if 0.01 <= ratio <= 1.0:
          gate.max_blast_radius_ratio = ratio
      if 'min_confidence' in persisted_cfg:
        conf = float(persisted_cfg['min_confidence'])
        if 0.5 <= conf <= 1.0:
          gate.min_confidence = conf
      if 'enabled_resource_types' in persisted_cfg and isinstance(persisted_cfg['enabled_resource_types'], list):
        try:
          scope_cfg.enabled_resource_types = cloud_resources.parse_resource_types(
              [str(rt) for rt in persisted_cfg['enabled_resource_types']]
          )
        except ValueError:
          pass
      if 'default_project_id' in persisted_cfg and str(persisted_cfg['default_project_id']).strip():
        toolset.default_project_id = str(persisted_cfg['default_project_id']).strip()
      if 'scope_type' in persisted_cfg:
        try:
          restored_scope = models.ScopeType(str(persisted_cfg['scope_type']))
          restored_projects = tuple(
              str(p).strip()
              for p in (persisted_cfg.get('target_project_ids') or ())
              if str(p).strip()
          ) or scope_cfg.target_project_ids
          restored_folder = cloud_resources.normalize_folder_id(
              str(persisted_cfg.get('folder_id') or '')
          )
          restored_org = cloud_resources.normalize_organization_id(
              str(persisted_cfg.get('organization_id') or '')
          )
          cloud_resources.validate_scope(
              models.EvaluationScope(
                  scope_type=restored_scope,
                  project_ids=(
                      ()
                      if restored_scope in (models.ScopeType.FOLDER, models.ScopeType.ORGANIZATION)
                      else restored_projects
                  ),
                  folder_id=restored_folder if restored_scope == models.ScopeType.FOLDER else '',
                  organization_id=restored_org if restored_scope == models.ScopeType.ORGANIZATION else '',
              )
          )
          scope_cfg.scope_type = restored_scope
          scope_cfg.target_project_ids = restored_projects
          scope_cfg.folder_id = restored_folder
          scope_cfg.organization_id = restored_org
        except ValueError as exc:
          logging.warning('Ignoring invalid persisted scope config: %s', exc)
  except Exception as exc:  # pylint: disable=broad-exception-caught
    logging.warning('Failed to restore persisted runtime config: %s', exc)

  try:
    for saved_override in state.list_contact_overrides():
      toolset.contacts_resolver.add_override(saved_override)
  except Exception as exc:  # pylint: disable=broad-exception-caught
    logging.warning('Failed to restore persisted contact overrides: %s', exc)
  _seed_bootstrap_users(
      state,
      bootstrap_admin_emails=bootstrap_admin_emails,
      invoker_sa_email=invoker_sa_email,
      assigned_projects=initial_projects,
  )
  combined_oidc_emails = tuple(
      dict.fromkeys(
          e.strip().lower()
          for e in (*allowed_oidc_emails, invoker_sa_email)
          if e and e.strip()
      )
  )
  verifier = auth_verifier or auth.GoogleAuthVerifier(
      auth_mode=resolved_auth_mode,
      iap_expected_audience=iap_expected_audience,
      iap_project_number=iap_project_number,
      oidc_expected_audience=oidc_expected_audience,
      allowed_oidc_emails=combined_oidc_emails,
      dev_user_email=dev_user_email,
  )
  strict_docs_disabled = resolved_auth_mode == models.AuthMode.IAP_STRICT
  api = fastapi.FastAPI(
      title='GCP Day-2 Agentic Platform',
      docs_url=None if strict_docs_disabled else '/docs',
      redoc_url=None if strict_docs_disabled else '/redoc',
      openapi_url=None if strict_docs_disabled else '/openapi.json',
  )

  @api.middleware('http')
  async def add_security_headers(request: fastapi.Request, call_next):
    response = await call_next(request)
    response.headers.setdefault('Content-Security-Policy', _SECURITY_CSP)
    response.headers.setdefault('X-Frame-Options', 'DENY')
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('Referrer-Policy', 'no-referrer')
    response.headers.setdefault(
        'Permissions-Policy', 'geolocation=(), microphone=(), camera=()'
    )
    if (
        public_lb_enabled
        or request.headers.get('x-forwarded-proto', '').lower() == 'https'
    ):
      response.headers.setdefault(
          'Strict-Transport-Security', 'max-age=31536000; includeSubDomains'
      )
    if request.url.path.startswith('/v1/'):
      response.headers.setdefault('Cache-Control', 'no-store')
    return response

  def _authenticate_request(
      request: fastapi.Request,
  ) -> models.AuthenticatedIdentity:
    try:
      identity = verifier.authenticate_headers(request.headers)
    except auth.AuthError as exc:
      raise fastapi.HTTPException(
          status_code=401,
          detail=str(exc),
      ) from exc
    if identity is None:
      raise fastapi.HTTPException(
          status_code=401,
          detail=(
              'Authentication required via Google Cloud IAP or Google OIDC.'
              if resolved_auth_mode == models.AuthMode.IAP_STRICT
              else 'Authentication required via IAP identity header.'
          ),
      )
    return identity

  def _resolve_console_user(
      identity: models.AuthenticatedIdentity,
  ) -> models.ConsoleUser | None:
    user = state.find_user_by_email(identity.email)
    if (
        user is None
        and auto_provision_iap_viewer
        and identity.auth_method == 'iap_jwt'
    ):
      user = state.save_user(
          models.ConsoleUser(
              user_id=store.new_id('usr'),
              email=identity.email,
              display_name=identity.email.split('@', 1)[0],
              role=models.UserRole.VIEWER,
              assigned_projects=scope_cfg.target_project_ids,
              active=True,
          )
      )
    return user

  def require_user(
      request: fastapi.Request, allowed_roles: frozenset[models.UserRole]
  ) -> models.ConsoleUser:
    identity = _authenticate_request(request)
    user = _resolve_console_user(identity)
    if user is None or not user.active:
      raise fastapi.HTTPException(
          status_code=403,
          detail=f'User {identity.email} is not authorized or is disabled.',
      )
    if user.role not in allowed_roles:
      raise fastapi.HTTPException(
          status_code=403,
          detail=f'Role {user.role.value} lacks permission for this operation.',
      )
    return user

  def current_settings() -> dict[str, object]:
    payload = store.serialize_dataclass(
        models.PlatformSettings(
            autonomy_level=gate.configured_level,
            execution_mode=gate.execution_mode,
            max_blast_radius_ratio=gate.max_blast_radius_ratio,
            min_confidence=gate.min_confidence,
            scope_type=scope_cfg.scope_type,
            target_project_ids=scope_cfg.target_project_ids,
            folder_id=scope_cfg.folder_id,
            organization_id=scope_cfg.organization_id,
            enabled_resource_types=scope_cfg.enabled_resource_types,
            default_project_id=toolset.default_project_id,
            contacts_mode=contacts_mode,
            inventory_mode=inventory_mode,
            security_mode=security_mode,
            telemetry_mode=telemetry_mode,
            auth_mode=resolved_auth_mode.value,
            public_lb_enabled=public_lb_enabled,
        )
    )
    payload['state_mode'] = state_mode
    payload['firestore_database'] = firestore_database if state_mode == 'firestore' else ''
    return payload

  # --- Web Interface ---
  @api.get('/', include_in_schema=False)
  def web_index() -> responses.FileResponse:
    return responses.FileResponse(_WEB_DIR / 'index.html')

  @api.get('/static/styles.css', include_in_schema=False)
  def web_styles() -> responses.FileResponse:
    return responses.FileResponse(_WEB_DIR / 'styles.css', media_type='text/css')

  @api.get('/static/app.js', include_in_schema=False)
  def web_script() -> responses.FileResponse:
    return responses.FileResponse(
        _WEB_DIR / 'app.js', media_type='application/javascript'
    )

  # --- Health & Identity ---
  @api.get('/healthz')
  def healthz() -> dict[str, object]:
    return {
        'status': 'ok',
        'autonomy_level': gate.configured_level.name,
        'execution_mode': gate.execution_mode.value,
        'scope_type': scope_cfg.scope_type.value,
        'contacts_mode': contacts_mode,
        'inventory_mode': inventory_mode,
        'security_mode': security_mode,
        'telemetry_mode': telemetry_mode,
        'auth_mode': resolved_auth_mode.value,
        'public_lb_enabled': public_lb_enabled,
    }

  @api.get('/v1/auth/session')
  def get_auth_session(request: fastapi.Request) -> dict[str, object]:
    identity = _authenticate_request(request)
    user = _resolve_console_user(identity)
    authorized = user is not None and user.active
    return {
        'authenticated': True,
        'authorized': authorized,
        'email': identity.email,
        'auth_method': identity.auth_method,
        'auth_mode': resolved_auth_mode.value,
        'public_lb_enabled': public_lb_enabled,
        'iap_logout_url': (
            auth.IAP_LOGOUT_PATH if identity.auth_method == 'iap_jwt' else ''
        ),
        'user': store.serialize_dataclass(user) if authorized else None,
    }

  @api.get('/v1/me')
  def get_me(request: fastapi.Request) -> dict[str, object]:
    identity = _authenticate_request(request)
    user = _resolve_console_user(identity)
    if user is None or not user.active:
      raise fastapi.HTTPException(
          status_code=403,
          detail=f'User {identity.email} is not authorized or is disabled.',
      )
    payload = store.serialize_dataclass(user)
    payload['auth_method'] = identity.auth_method
    payload['auth_mode'] = resolved_auth_mode.value
    payload['public_lb_enabled'] = public_lb_enabled
    payload['iap_logout_url'] = (
        auth.IAP_LOGOUT_PATH if identity.auth_method == 'iap_jwt' else ''
    )
    return payload

  # --- Setup / Operating Mode, Scope & Services ---
  @api.get('/v1/settings')
  def get_settings(request: fastapi.Request) -> dict[str, object]:
    require_user(request, _ALL_ROLES)
    return current_settings()

  @api.patch('/v1/settings')
  def update_settings(
      req: SettingsUpdateRequest, request: fastapi.Request
  ) -> dict[str, object]:
    actor = require_user(request, _ADMIN_ROLES)
    next_scope_type = req.scope_type or scope_cfg.scope_type
    next_projects = (
        tuple(p.strip() for p in req.target_project_ids if p.strip())
        if req.target_project_ids is not None
        else scope_cfg.target_project_ids
    )
    next_folder = (
        cloud_resources.normalize_folder_id(req.folder_id)
        if req.folder_id is not None
        else scope_cfg.folder_id
    )
    next_org = (
        cloud_resources.normalize_organization_id(req.organization_id)
        if req.organization_id is not None
        else scope_cfg.organization_id
    )
    if (
        req.scope_type is not None
        or req.target_project_ids is not None
        or req.folder_id is not None
        or req.organization_id is not None
    ):
      try:
        cloud_resources.validate_scope(
            models.EvaluationScope(
                scope_type=next_scope_type,
                project_ids=(
                    ()
                    if next_scope_type
                    in (models.ScopeType.FOLDER, models.ScopeType.ORGANIZATION)
                    else next_projects
                ),
                folder_id=(
                    next_folder
                    if next_scope_type == models.ScopeType.FOLDER
                    else ''
                ),
                organization_id=(
                    next_org
                    if next_scope_type == models.ScopeType.ORGANIZATION
                    else ''
                ),
            )
        )
      except ValueError as exc:
        raise fastapi.HTTPException(status_code=422, detail=str(exc)) from exc
      scope_cfg.scope_type = next_scope_type
      scope_cfg.target_project_ids = next_projects
      scope_cfg.folder_id = next_folder
      scope_cfg.organization_id = next_org
    if req.enabled_resource_types is not None:
      scope_cfg.enabled_resource_types = cloud_resources.parse_resource_types(
          req.enabled_resource_types
      )
    if req.autonomy_level is not None:
      gate.configured_level = _LEVEL_MAP[req.autonomy_level]
    if req.execution_mode is not None:
      gate.execution_mode = req.execution_mode
    if req.max_blast_radius_ratio is not None:
      gate.max_blast_radius_ratio = req.max_blast_radius_ratio
    if req.min_confidence is not None:
      gate.min_confidence = req.min_confidence
    if req.default_project_id is not None and req.default_project_id.strip():
      toolset.default_project_id = req.default_project_id.strip()
    updated = current_settings()
    state.save_runtime_config(updated, updated_by=actor.email)
    gate.record_audit(
        agent_name=actor.email,
        tool_name='settings:update',
        allowed=True,
        summary=(
            f'level={updated["autonomy_level"]} '
            f'mode={updated["execution_mode"]} '
            f'scope={updated["scope_type"]}'
        ),
    )
    return updated

  # --- Scope Preview, Projects, Resources & Essential Contacts ---
  @api.get('/v1/scope/preview')
  def preview_scope(
      request: fastapi.Request,
      scope_type: models.ScopeType | None = None,
      project_ids: str = '',
      folder_id: str | None = None,
      organization_id: str | None = None,
  ) -> models.ScopeResolutionReport:
    user = require_user(request, _ALL_ROLES)
    parsed_ids = (
        [p.strip() for p in project_ids.split(',') if p.strip()]
        if project_ids.strip()
        else None
    )
    normalized, resolved = _resolve_request_scope(
        scope_type=scope_type,
        project_ids=parsed_ids,
        folder_id=folder_id,
        organization_id=organization_id,
        defaults=scope_cfg,
        toolset=toolset,
        actor=user,
    )
    return {
        'scope_type': normalized.scope_type.value,
        'folder_id': normalized.folder_id,
        'organization_id': normalized.organization_id,
        'project_count': len(resolved),
        'project_ids': resolved,
    }

  @api.get('/v1/projects')
  def list_projects(
      request: fastapi.Request,
      organization_id: str = '',
      folder_id: str = '',
  ) -> dict[str, object]:
    user = require_user(request, _ALL_ROLES)
    cluster_map: dict[str, tuple[str, ...]] = {}
    if isinstance(toolset.data_source, gke_tools.InMemoryClusterDataSource):
      cluster_map = toolset.data_source.list_project_clusters()

    norm_org = cloud_resources.normalize_organization_id(organization_id)
    norm_folder = cloud_resources.normalize_folder_id(folder_id)

    if norm_org:
      if user.role != models.UserRole.ADMIN:
        raise fastapi.HTTPException(
            status_code=403,
            detail='Only admin users may query arbitrary organization_id scopes.',
        )
      try:
        discovered = toolset.scope_resolver.resolve_projects(
            models.EvaluationScope(
                scope_type=models.ScopeType.ORGANIZATION,
                organization_id=norm_org,
            )
        )
      except ValueError as exc:
        raise fastapi.HTTPException(status_code=422, detail=str(exc)) from exc
      except Exception as exc:  # pylint: disable=broad-exception-caught
        logging.warning(
            'Organization project discovery failed for org=%s: %s',
            norm_org,
            exc,
        )
        raise fastapi.HTTPException(
            status_code=403,
            detail=(
                f'Unable to list projects in organization {norm_org}. '
                'Ensure Cloud Run runs with --inventory_mode=gcp and grant '
                'least-privilege read-only roles/cloudasset.viewer and '
                'roles/resourcemanager.organizationViewer to the observer '
                'service account on that organization.'
            ),
        ) from exc
      all_ids = sorted(discovered)
    elif norm_folder:
      if user.role != models.UserRole.ADMIN:
        raise fastapi.HTTPException(
            status_code=403,
            detail='Only admin users may query arbitrary folder_id scopes.',
        )
      try:
        discovered = toolset.scope_resolver.resolve_projects(
            models.EvaluationScope(
                scope_type=models.ScopeType.FOLDER,
                folder_id=norm_folder,
            )
        )
      except ValueError as exc:
        raise fastapi.HTTPException(status_code=422, detail=str(exc)) from exc
      except Exception as exc:  # pylint: disable=broad-exception-caught
        logging.warning(
            'Folder project discovery failed for folder=%s: %s',
            norm_folder,
            exc,
        )
        raise fastapi.HTTPException(
            status_code=403,
            detail=(
                f'Unable to list projects in folder {norm_folder}. '
                'Ensure Cloud Run runs with --inventory_mode=gcp and grant '
                'least-privilege read-only roles/cloudasset.viewer and '
                'roles/resourcemanager.folderViewer to the observer service '
                'account on that folder.'
            ),
        ) from exc
      all_ids = sorted(discovered)
    else:
      org_discovered: tuple[str, ...] = ()
      if scope_cfg.organization_id:
        try:
          org_discovered = toolset.scope_resolver.resolve_projects(
              models.EvaluationScope(
                  scope_type=models.ScopeType.ORGANIZATION,
                  organization_id=scope_cfg.organization_id,
              )
          )
        except Exception as exc:  # pylint: disable=broad-exception-caught
          logging.warning(
              'Default organization project discovery failed for org=%s: %s',
              scope_cfg.organization_id,
              exc,
          )
          org_discovered = ()
      try:
        available_projects = toolset.scope_resolver.list_available_projects()
      except Exception as exc:  # pylint: disable=broad-exception-caught
        logging.warning('list_available_projects failed: %s', exc)
        available_projects = ()
      all_ids = sorted(
          set(org_discovered)
          | set(available_projects)
          | set(toolset.contacts_resolver.list_projects())
          | set(scope_cfg.target_project_ids)
          | set(cluster_map)
          | {toolset.default_project_id}
      )

    if user.role != models.UserRole.ADMIN:
      all_ids = [p for p in all_ids if p in user.assigned_projects]

    if scope_cfg.scope_type in (
        models.ScopeType.SINGLE_PROJECT,
        models.ScopeType.MULTI_PROJECT,
    ):
      selected_set = set(scope_cfg.target_project_ids)
    else:
      try:
        active_in_scope = toolset.scope_resolver.resolve_projects(
            models.EvaluationScope(
                scope_type=scope_cfg.scope_type,
                folder_id=(
                    scope_cfg.folder_id
                    if scope_cfg.scope_type == models.ScopeType.FOLDER
                    else ''
                ),
                organization_id=(
                    scope_cfg.organization_id
                    if scope_cfg.scope_type == models.ScopeType.ORGANIZATION
                    else ''
                ),
            )
        )
        selected_set = set(active_in_scope)
      except ValueError:
        selected_set = set(all_ids)

    return {
        'organization_id': norm_org or scope_cfg.organization_id,
        'folder_id': norm_folder or scope_cfg.folder_id,
        'scope_type': scope_cfg.scope_type.value,
        'selected_project_ids': [pid for pid in all_ids if pid in selected_set],
        'projects': [
            {
                'project_id': pid,
                'clusters': list(cluster_map.get(pid, ())),
                'selected': pid in selected_set,
            }
            for pid in all_ids
        ],
    }

  @api.get('/v1/resources')
  def list_resources(
      request: fastapi.Request,
      project_id: str = '',
      resource_types: str = '',
      location: str = '',
  ) -> models.CloudResourceListReport:
    user = require_user(request, _ALL_ROLES)
    target = project_id.strip() or toolset.default_project_id
    _check_project_access(user, target)
    try:
      return toolset.list_cloud_resources(
          project_id=target,
          resource_types_csv=resource_types,
          location=location,
      )
    except ValueError as exc:
      raise fastapi.HTTPException(status_code=422, detail=str(exc)) from exc

  @api.get('/v1/security/summary')
  def security_summary(
      request: fastapi.Request,
      scope_type: models.ScopeType | None = None,
      project_ids: str = '',
      folder_id: str | None = None,
      organization_id: str | None = None,
      resource_types: str = '',
  ) -> models.ScopeSecurityReport:
    user = require_user(request, _ALL_ROLES)
    parsed_ids = (
        [p.strip() for p in project_ids.split(',') if p.strip()]
        if project_ids.strip()
        else None
    )
    normalized, resolved = _resolve_request_scope(
        scope_type=scope_type,
        project_ids=parsed_ids,
        folder_id=folder_id,
        organization_id=organization_id,
        defaults=scope_cfg,
        toolset=toolset,
        actor=user,
    )
    rt_csv = (
        resource_types
        if resource_types.strip()
        else ','.join(rt.value for rt in scope_cfg.enabled_resource_types)
    )
    try:
      return toolset.evaluate_scope_security(
          scope_type=normalized.scope_type.value,
          project_ids_csv=','.join(resolved),
          folder_id=normalized.folder_id,
          organization_id=normalized.organization_id,
          resource_types_csv=rt_csv,
      )
    except ValueError as exc:
      raise fastapi.HTTPException(status_code=422, detail=str(exc)) from exc

  @api.get('/v1/finops/summary')
  def finops_summary(
      request: fastapi.Request,
      scope_type: models.ScopeType | None = None,
      project_ids: str = '',
      folder_id: str | None = None,
      organization_id: str | None = None,
      resource_types: str = '',
  ) -> models.ScopeFinOpsReport:
    user = require_user(request, _ALL_ROLES)
    parsed_ids = (
        [p.strip() for p in project_ids.split(',') if p.strip()]
        if project_ids.strip()
        else None
    )
    normalized, resolved = _resolve_request_scope(
        scope_type=scope_type,
        project_ids=parsed_ids,
        folder_id=folder_id,
        organization_id=organization_id,
        defaults=scope_cfg,
        toolset=toolset,
        actor=user,
    )
    rt_csv = (
        resource_types
        if resource_types.strip()
        else ','.join(rt.value for rt in scope_cfg.enabled_resource_types)
    )
    try:
      return toolset.evaluate_scope_finops(
          scope_type=normalized.scope_type.value,
          project_ids_csv=','.join(resolved),
          folder_id=normalized.folder_id,
          organization_id=normalized.organization_id,
          resource_types_csv=rt_csv,
      )
    except ValueError as exc:
      raise fastapi.HTTPException(status_code=422, detail=str(exc)) from exc

  @api.get('/v1/smoke-detector/forecast')
  def smoke_detector_forecast(
      request: fastapi.Request,
      scope_type: models.ScopeType | None = None,
      project_ids: str = '',
      folder_id: str | None = None,
      organization_id: str | None = None,
      resource_types: str = '',
      horizon_hours: float = fastapi.Query(
          default=smoke_detector.DEFAULT_HORIZON_HOURS, gt=0.0, le=168.0
      ),
      include_healthy: bool = False,
  ) -> models.ScopeForecastReport:
    user = require_user(request, _ALL_ROLES)
    parsed_ids = (
        [p.strip() for p in project_ids.split(',') if p.strip()]
        if project_ids.strip()
        else None
    )
    normalized, resolved = _resolve_request_scope(
        scope_type=scope_type,
        project_ids=parsed_ids,
        folder_id=folder_id,
        organization_id=organization_id,
        defaults=scope_cfg,
        toolset=toolset,
        actor=user,
    )
    rt_csv = (
        resource_types
        if resource_types.strip()
        else ','.join(rt.value for rt in scope_cfg.enabled_resource_types)
    )
    try:
      return toolset.run_smoke_detector(
          scope_type=normalized.scope_type.value,
          project_ids_csv=','.join(resolved),
          folder_id=normalized.folder_id,
          organization_id=normalized.organization_id,
          resource_types_csv=rt_csv,
          horizon_hours=horizon_hours,
          include_healthy=include_healthy,
      )
    except ValueError as exc:
      raise fastapi.HTTPException(status_code=422, detail=str(exc)) from exc

  @api.get('/v1/projects/{project_id}/contacts')
  def get_project_contacts(
      project_id: str,
      request: fastapi.Request,
      categories: str = 'ALL',
      include_invalid: bool = False,
  ) -> models.ProjectContactsReport:
    user = require_user(request, _ALL_ROLES)
    _check_project_access(user, project_id)
    try:
      return toolset.list_project_essential_contacts(
          project_id=project_id,
          categories_csv=categories,
          include_invalid=include_invalid,
      )
    except ValueError as exc:
      raise fastapi.HTTPException(status_code=422, detail=str(exc)) from exc

  @api.post('/v1/projects/{project_id}/contacts', status_code=201)
  def add_project_contact_override(
      project_id: str,
      req: ContactOverrideRequest,
      request: fastapi.Request,
  ) -> dict[str, object]:
    actor = require_user(request, _ADMIN_ROLES)
    try:
      saved = toolset.contacts_resolver.add_override(
          models.EssentialContact(
              project_id=project_id,
              email=req.email,
              categories=tuple(req.categories),
              language_tag=req.language_tag,
              source='manual_override',
          )
      )
    except ValueError as exc:
      raise fastapi.HTTPException(status_code=422, detail=str(exc)) from exc
    state.save_contact_override(saved)
    gate.record_audit(
        agent_name=actor.email,
        tool_name='contacts:add_override',
        allowed=True,
        summary=f'project={project_id} categories={",".join(saved.categories)}',
    )
    return store.serialize_dataclass(saved)

  @api.delete('/v1/projects/{project_id}/contacts/{email}')
  def delete_project_contact_override(
      project_id: str, email: str, request: fastapi.Request
  ) -> dict[str, str]:
    actor = require_user(request, _ADMIN_ROLES)
    removed = toolset.contacts_resolver.remove_override(project_id, email)
    if not removed:
      raise fastapi.HTTPException(
          status_code=404,
          detail='Manual contact override not found for this project.',
      )
    state.delete_contact_override(project_id, email)
    gate.record_audit(
        agent_name=actor.email,
        tool_name='contacts:remove_override',
        allowed=True,
        summary=f'project={project_id} removed_override=true',
    )
    return {'status': 'deleted'}

  # --- Processes ---
  def _serialize_process_with_metrics(
      run: models.ProcessRun,
  ) -> dict[str, object]:
    payload = store.serialize_dataclass(run)
    run_findings = state.list_findings(run_id=run.run_id)
    run_rems = [r for r in state.list_remediations() if r.run_id == run.run_id]
    payload['finding_count'] = max(len(run_findings), int(run.finding_count or 0))
    payload['severity_counts'] = pdf_report.summarize_finding_severities(
        run_findings
    )
    payload['remediation_count'] = len(run_rems)
    payload['pdf_report_url'] = f'/v1/processes/{run.run_id}/report.pdf'
    return payload

  @api.get('/v1/processes')
  def list_processes(
      request: fastapi.Request, project_id: str = ''
  ) -> dict[str, object]:
    user = require_user(request, _ALL_ROLES)
    if project_id:
      _check_project_access(user, project_id)
    runs = state.list_processes(project_id=project_id)
    if user.role != models.UserRole.ADMIN:
      allowed = set(user.assigned_projects)
      runs = tuple(r for r in runs if set(r.target_project_ids) <= allowed)
    return {
        'processes': [_serialize_process_with_metrics(r) for r in runs]
    }

  @api.post('/v1/processes', status_code=201)
  def trigger_process(
      req: ProcessCreateRequest, request: fastapi.Request
  ) -> dict[str, object]:
    actor = require_user(request, _OPERATOR_ROLES)
    normalized, resolved_projects = _resolve_request_scope(
        scope_type=req.scope_type,
        project_ids=req.project_ids,
        folder_id=req.folder_id,
        organization_id=req.organization_id,
        defaults=scope_cfg,
        toolset=toolset,
        actor=actor,
    )
    res_types = cloud_resources.parse_resource_types(
        req.resource_types
        if req.resource_types is not None
        else scope_cfg.enabled_resource_types
    )
    run = _run_deterministic_workflow(
        req, normalized, resolved_projects, res_types, actor, toolset, gate, state
    )
    return _serialize_process_with_metrics(run)

  @api.get('/v1/processes/{run_id}/report.pdf')
  def export_process_pdf(
      run_id: str, request: fastapi.Request
  ) -> fastapi.Response:
    user = require_user(request, _ALL_ROLES)
    run = state.get_process(run_id)
    if run is None:
      raise fastapi.HTTPException(status_code=404, detail='Process not found.')
    for pid in run.target_project_ids:
      _check_project_access(user, pid)
    _sync_toolset_reports(toolset, state)
    findings = state.list_findings(run_id=run_id)
    remediations = tuple(
        r for r in state.list_remediations() if r.run_id == run_id
    )
    reports = tuple(
        rep
        for rid in run.report_ids
        if (rep := state.get_report(rid)) is not None
    )
    pdf_bytes = pdf_report.build_run_pdf_report(
        run=run,
        findings=findings,
        remediations=remediations,
        reports=reports,
        autonomy_level=gate.configured_level.name.split('_', 1)[0],
        generated_by=user.email,
    )
    safe_id = re.sub(r'[^A-Za-z0-9._-]', '_', run_id)
    gate.record_audit(
        agent_name=user.email,
        tool_name='process:export_pdf',
        allowed=True,
        summary=f'run={run_id} findings={len(findings)}',
    )
    return fastapi.Response(
        content=pdf_bytes,
        media_type='application/pdf',
        headers={
            'Content-Disposition': (
                f'attachment; filename="day2-run-{safe_id}-report.pdf"'
            ),
            'Cache-Control': 'no-store',
        },
    )

  @api.post('/v1/processes/{run_id}/cancel')
  def cancel_process(
      run_id: str, request: fastapi.Request
  ) -> dict[str, object]:
    actor = require_user(request, _OPERATOR_ROLES)
    existing = state.get_process(run_id)
    if existing is None:
      raise fastapi.HTTPException(status_code=404, detail='Process not found.')
    for pid in existing.target_project_ids:
      _check_project_access(actor, pid)
    if existing.status not in (
        models.ProcessStatus.QUEUED,
        models.ProcessStatus.RUNNING,
    ):
      raise fastapi.HTTPException(
          status_code=409,
          detail=f'Cannot cancel process in status {existing.status.value}.',
      )
    cancelled = dataclasses.replace(
        existing,
        status=models.ProcessStatus.CANCELLED,
        finished_at_utc=store.utc_now_iso(),
        summary=f'Cancelled manually by {actor.email}.',
    )
    state.save_process(cancelled)
    gate.record_audit(
        agent_name=actor.email,
        tool_name='process:cancel',
        allowed=True,
        summary=f'run={run_id}',
    )
    return store.serialize_dataclass(cancelled)

  # --- Reports, Results & Audit ---
  @api.get('/v1/reports')
  def list_reports(
      request: fastapi.Request,
      project_id: str = '',
      disposition: str = '',
      resource_type: str = '',
      q: str = '',
  ) -> dict[str, object]:
    user = require_user(request, _ALL_ROLES)
    if project_id:
      _check_project_access(user, project_id)
    _sync_toolset_reports(toolset, state)
    reports = state.list_reports(
        project_id=project_id,
        disposition=disposition,
        query=q,
        resource_type=resource_type,
    )
    if user.role != models.UserRole.ADMIN:
      reports = tuple(
          r for r in reports if r['project_id'] in user.assigned_projects
      )
    return {'reports': list(reports)}

  @api.get('/v1/reports/{report_id}')
  def get_report(
      report_id: str, request: fastapi.Request
  ) -> models.AdminReportDict:
    user = require_user(request, _ALL_ROLES)
    _sync_toolset_reports(toolset, state)
    report = state.get_report(report_id)
    if report is None:
      raise fastapi.HTTPException(status_code=404, detail='Report not found.')
    _check_project_access(user, report['project_id'])
    return report

  @api.get('/v1/reports/{report_id}/export')
  def export_report(
      report_id: str,
      request: fastapi.Request,
      output_format: Literal['md', 'json'] = fastapi.Query(
          default='md', alias='format'
      ),
  ) -> fastapi.Response:
    user = require_user(request, _ALL_ROLES)
    _sync_toolset_reports(toolset, state)
    report = state.get_report(report_id)
    if report is None:
      raise fastapi.HTTPException(status_code=404, detail='Report not found.')
    _check_project_access(user, report['project_id'])
    safe_name = _SAFE_FILENAME_RE.sub('_', report_id) or 'report'
    if output_format == 'json':
      return responses.JSONResponse(
          content=report,
          headers={
              'Content-Disposition': f'attachment; filename="{safe_name}.json"'
          },
      )
    return responses.PlainTextResponse(
        content=_format_report_markdown(report),
        media_type='text/markdown',
        headers={
            'Content-Disposition': f'attachment; filename="{safe_name}.md"'
        },
    )

  @api.post('/v1/reports/{report_id}/resend')
  def resend_report(
      report_id: str, request: fastapi.Request
  ) -> models.AdminReportDict:
    actor = require_user(request, _OPERATOR_ROLES)
    if gate.execution_mode == models.ExecutionMode.DRY_RUN:
      raise fastapi.HTTPException(
          status_code=409,
          detail='Cannot resend notifications while platform mode is dry_run.',
      )
    _sync_toolset_reports(toolset, state)
    original = state.get_report(report_id)
    if original is None:
      raise fastapi.HTTPException(status_code=404, detail='Report not found.')
    _check_project_access(actor, original['project_id'])
    resent = toolset.publish_admin_report(
        recommendation_id=original['recommendation_id'],
        action_type=original['action_type'],
        service_tier=original['service_tier'],
        reason=f'Manual resend by {actor.email} (source {report_id}).',
        summary=original['summary'],
        project_id=original['project_id'],
        resource_type=original['resource_type'],
        resource_name=original['resource_name'],
        categories_csv=','.join(original['contact_categories']),
        recommendation=original.get('recommendation', ''),
        recommended_patch_yaml=original['recommended_patch_yaml'],
        requires_human_approval=original['requires_human_approval'],
        violated_rules_csv=','.join(original['violated_rules']),
    )
    state.save_report(resent)
    gate.record_audit(
        agent_name=actor.email,
        tool_name='report:resend',
        allowed=True,
        summary=(
            f'source={report_id} new={resent["report_id"]} '
            f'project={resent["project_id"]} '
            f'service={resent["resource_type"]} '
            f'recipients={len(resent["recipients"])}'
        ),
    )
    return resent

  @api.get('/v1/results')
  def list_results(
      request: fastapi.Request,
      project_id: str = '',
      category: str = '',
      run_id: str = '',
      resource_type: str = '',
  ) -> dict[str, object]:
    user = require_user(request, _ALL_ROLES)
    if project_id:
      _check_project_access(user, project_id)
    findings = state.list_findings(
        project_id=project_id,
        category=category,
        run_id=run_id,
        resource_type=resource_type,
    )
    if user.role != models.UserRole.ADMIN:
      findings = tuple(
          f for f in findings if f.project_id in user.assigned_projects
      )
    return {'results': [store.serialize_dataclass(f) for f in findings]}

  @api.get('/v1/audit')
  def list_audit(request: fastapi.Request) -> dict[str, object]:
    user = require_user(request, _ALL_ROLES)
    entries = list(reversed(gate.audit_log))
    if user.role != models.UserRole.ADMIN:
      assigned = set(user.assigned_projects)
      entries = [
          e
          for e in entries
          if e.agent_name.lower() == user.email.lower()
          or any(f'project={pid}' in e.summary for pid in assigned)
      ]
    return {
        'audit': [store.serialize_dataclass(entry) for entry in entries]
    }

  # --- Manual Remediations ---
  @api.get('/v1/remediations')
  def list_remediations(
      request: fastapi.Request,
      project_id: str = '',
      status: str = '',
      resource_type: str = '',
  ) -> dict[str, object]:
    user = require_user(request, _ALL_ROLES)
    if project_id:
      _check_project_access(user, project_id)
    items = state.list_remediations(
        project_id=project_id, status=status, resource_type=resource_type
    )
    if user.role != models.UserRole.ADMIN:
      items = tuple(i for i in items if i.project_id in user.assigned_projects)
    return {'remediations': [store.serialize_dataclass(i) for i in items]}

  @api.post('/v1/remediations/{remediation_id}/approve')
  def approve_remediation(
      remediation_id: str, request: fastapi.Request
  ) -> dict[str, object]:
    actor = require_user(request, _OPERATOR_ROLES)
    rem = state.get_remediation(remediation_id)
    if rem is None:
      raise fastapi.HTTPException(
          status_code=404, detail='Remediation not found.'
      )
    _check_project_access(actor, rem.project_id)
    if rem.status in (
        models.RemediationStatus.EXECUTED,
        models.RemediationStatus.REJECTED,
    ):
      raise fastapi.HTTPException(
          status_code=409,
          detail=f'Remediation is already {rem.status.value}.',
      )
    updated = dataclasses.replace(
        rem,
        status=models.RemediationStatus.APPROVED,
        human_approved=True,
        approved_by=actor.email,
        approved_at_utc=store.utc_now_iso(),
    )
    state.save_remediation(updated)
    gate.record_audit(
        agent_name=actor.email,
        tool_name='remediation:approve',
        allowed=True,
        summary=(
            f'remediation={remediation_id} project={rem.project_id} '
            f'service={rem.resource_type.value}'
        ),
    )
    return store.serialize_dataclass(updated)

  @api.post('/v1/remediations/{remediation_id}/execute')
  def execute_remediation(
      remediation_id: str,
      req: RemediationExecuteRequest,
      request: fastapi.Request,
  ) -> dict[str, object]:
    actor = require_user(request, _OPERATOR_ROLES)
    rem = state.get_remediation(remediation_id)
    if rem is None:
      raise fastapi.HTTPException(
          status_code=404, detail='Remediation not found.'
      )
    _check_project_access(actor, rem.project_id)
    if rem.status in (
        models.RemediationStatus.EXECUTED,
        models.RemediationStatus.REJECTED,
    ):
      raise fastapi.HTTPException(
          status_code=409,
          detail=f'Remediation is already {rem.status.value}.',
      )
    if not req.dry_run and gate.execution_mode == models.ExecutionMode.DRY_RUN:
      raise fastapi.HTTPException(
          status_code=409,
          detail='Live execution blocked while platform mode is dry_run.',
      )
    requested_mode = (
        models.ExecutionMode.DRY_RUN.value
        if req.dry_run
        else models.ExecutionMode.AUTOMATIC.value
    )
    outcome = toolset.dispatch_recommendation(
        recommendation_id=rem.remediation_id,
        action_type=rem.action_type,
        service_tier=rem.service_tier.value,
        target_ratio=rem.target_ratio,
        dry_run_passed=rem.dry_run_passed,
        confidence=rem.confidence,
        summary=rem.summary,
        project_id=rem.project_id,
        resource_type=rem.resource_type.value,
        resource_name=rem.resource_name,
        repo=rem.repo,
        branch=rem.branch,
        recommendation=rem.recommendation,
        recommended_patch_yaml=rem.recommended_patch_yaml,
        human_approved=rem.human_approved,
        requested_mode=requested_mode,
    )
    _sync_toolset_reports(toolset, state)
    admin_report = outcome.get('admin_report')
    new_status = rem.status
    exec_status = outcome['disposition']
    if outcome.get('executed'):
      new_status = models.RemediationStatus.EXECUTED
      exec_status = str(outcome.get('execution_result', {}).get('status', 'ok'))
    elif req.dry_run:
      exec_status = 'simulated_dry_run'
    elif admin_report:
      exec_status = f"blocked:{admin_report['delivery_status']}"
    updated = dataclasses.replace(
        rem,
        status=new_status,
        report_id=admin_report['report_id'] if admin_report else rem.report_id,
        execution_status=exec_status,
    )
    state.save_remediation(updated)
    gate.record_audit(
        agent_name=actor.email,
        tool_name='remediation:execute',
        allowed=bool(outcome.get('executed') or req.dry_run),
        summary=(
            f'remediation={remediation_id} service={rem.resource_type.value} '
            f'dry_run={req.dry_run} disposition={outcome["disposition"]} '
            f'executed={outcome["executed"]}'
        ),
    )
    return {
        'remediation': store.serialize_dataclass(updated),
        'outcome': outcome,
    }

  @api.post('/v1/remediations/{remediation_id}/reject')
  def reject_remediation(
      remediation_id: str,
      req: RemediationRejectRequest,
      request: fastapi.Request,
  ) -> dict[str, object]:
    actor = require_user(request, _OPERATOR_ROLES)
    rem = state.get_remediation(remediation_id)
    if rem is None:
      raise fastapi.HTTPException(
          status_code=404, detail='Remediation not found.'
      )
    _check_project_access(actor, rem.project_id)
    if rem.status == models.RemediationStatus.EXECUTED:
      raise fastapi.HTTPException(
          status_code=409, detail='Cannot reject an executed remediation.'
      )
    updated = dataclasses.replace(
        rem,
        status=models.RemediationStatus.REJECTED,
        rejected_by=actor.email,
        rejection_reason=req.reason.strip(),
    )
    state.save_remediation(updated)
    gate.record_audit(
        agent_name=actor.email,
        tool_name='remediation:reject',
        allowed=True,
        summary=(
            f'remediation={remediation_id} project={rem.project_id} '
            f'service={rem.resource_type.value}'
        ),
    )
    return store.serialize_dataclass(updated)

  # --- Managed Console Users ---
  @api.get('/v1/users')
  def list_users(request: fastapi.Request) -> dict[str, object]:
    require_user(request, _ADMIN_ROLES)
    return {
        'users': [store.serialize_dataclass(u) for u in state.list_users()]
    }

  @api.post('/v1/users', status_code=201)
  def create_user(
      req: UserCreateRequest, request: fastapi.Request
  ) -> dict[str, object]:
    actor = require_user(request, _ADMIN_ROLES)
    normalized_email = req.email.strip().lower()
    if state.find_user_by_email(normalized_email) is not None:
      raise fastapi.HTTPException(
          status_code=409, detail=f'User {normalized_email} already exists.'
      )
    user = models.ConsoleUser(
        user_id=store.new_id('usr'),
        email=normalized_email,
        display_name=req.display_name.strip(),
        role=req.role,
        assigned_projects=tuple(
            p.strip() for p in req.assigned_projects if p.strip()
        ),
        active=True,
    )
    state.save_user(user)
    gate.record_audit(
        agent_name=actor.email,
        tool_name='users:create',
        allowed=True,
        summary=f'user_id={user.user_id} role={user.role.value}',
    )
    return store.serialize_dataclass(user)

  @api.patch('/v1/users/{user_id}')
  def update_user(
      user_id: str, req: UserUpdateRequest, request: fastapi.Request
  ) -> dict[str, object]:
    actor = require_user(request, _ADMIN_ROLES)
    existing = state.get_user(user_id)
    if existing is None:
      raise fastapi.HTTPException(status_code=404, detail='User not found.')
    updated = dataclasses.replace(
        existing,
        display_name=(
            req.display_name.strip()
            if req.display_name is not None
            else existing.display_name
        ),
        role=req.role if req.role is not None else existing.role,
        assigned_projects=(
            tuple(p.strip() for p in req.assigned_projects if p.strip())
            if req.assigned_projects is not None
            else existing.assigned_projects
        ),
        active=req.active if req.active is not None else existing.active,
    )
    state.save_user(updated)
    gate.record_audit(
        agent_name=actor.email,
        tool_name='users:update',
        allowed=True,
        summary=(
            f'user_id={user_id} role={updated.role.value} '
            f'active={updated.active}'
        ),
    )
    return store.serialize_dataclass(updated)

  @api.delete('/v1/users/{user_id}')
  def delete_user(user_id: str, request: fastapi.Request) -> dict[str, str]:
    actor = require_user(request, _ADMIN_ROLES)
    if actor.user_id == user_id:
      raise fastapi.HTTPException(
          status_code=409, detail='Cannot delete the active admin session user.'
      )
    if not state.delete_user(user_id):
      raise fastapi.HTTPException(status_code=404, detail='User not found.')
    gate.record_audit(
        agent_name=actor.email,
        tool_name='users:delete',
        allowed=True,
        summary=f'user_id={user_id}',
    )
    return {'status': 'deleted'}

  # --- Free-form ADK Agent Endpoint ---
  @api.post('/v1/day2/run', response_model=Day2RunResponse)
  async def trigger_day2(
      req: Day2RunRequest, request: fastapi.Request
  ) -> Day2RunResponse:
    actor = require_user(request, _OPERATOR_ROLES)
    normalized, resolved_projects = _resolve_request_scope(
        scope_type=req.scope_type,
        project_ids=req.project_ids,
        folder_id=req.folder_id,
        organization_id=req.organization_id,
        defaults=scope_cfg,
        toolset=toolset,
        actor=actor,
    )
    res_types = cloud_resources.parse_resource_types(
        req.resource_types
        if req.resource_types is not None
        else scope_cfg.enabled_resource_types
    )
    res_values = [rt.value for rt in res_types]
    with gate.override_execution_mode(req.execution_mode) as effective_mode:
      scoped_prompt = (
          f'[scope_type={normalized.scope_type.value} '
          f'projects={",".join(resolved_projects)} '
          f'resource_types={",".join(res_values)}] {req.prompt}'
      )
      output = await run_prompt(
          runner=runner,
          user_id=req.user_id,
          session_id=req.session_id,
          prompt=scoped_prompt,
      )
    _sync_toolset_reports(toolset, state)
    return Day2RunResponse(
        autonomy_level=gate.configured_level.name,
        execution_mode=effective_mode.value,
        scope_type=normalized.scope_type.value,
        project_ids=list(resolved_projects),
        resource_types=res_values,
        response_text=output,
        audit_events=len(gate.audit_log),
        admin_reports_sent=sum(
            1 for r in toolset.admin_reports if r['delivery_status'] == 'sent'
        ),
    )

  @api.post('/v1/day2/pubsub', response_model=Day2RunResponse)
  async def trigger_day2_pubsub(request: fastapi.Request) -> Day2RunResponse:
    actor = require_user(request, _OPERATOR_ROLES)
    try:
      envelope = await request.json()
    except Exception as exc:
      raise fastapi.HTTPException(
          status_code=422, detail=f'Invalid JSON Pub/Sub envelope: {exc}'
      ) from exc
    if isinstance(envelope, dict) and 'message' in envelope:
      msg = envelope.get('message') or {}
      raw_data = str(msg.get('data') or '')
      if not raw_data:
        raise fastapi.HTTPException(
            status_code=422, detail='Pub/Sub message.data is required.'
        )
      try:
        decoded = base64.b64decode(raw_data).decode('utf-8')
        payload_dict = json.loads(decoded)
      except Exception as exc:
        raise fastapi.HTTPException(
            status_code=422, detail=f'Invalid base64 Pub/Sub payload: {exc}'
        ) from exc
    elif isinstance(envelope, dict):
      payload_dict = envelope
    else:
      raise fastapi.HTTPException(
          status_code=422, detail='Unsupported Pub/Sub payload shape.'
      )
    try:
      req = Day2RunRequest(**payload_dict)
    except pydantic.ValidationError as exc:
      raise fastapi.HTTPException(status_code=422, detail=exc.errors()) from exc
    gate.record_audit(
        agent_name=actor.email,
        tool_name='pubsub:push',
        allowed=True,
        summary=f'session_id={req.session_id}',
    )
    return await trigger_day2(req, request)

  return api


def main(argv: Sequence[str]) -> None:
  if len(argv) > 1:
    raise app.UsageError(f'Unexpected positional arguments: {argv[1:]}')
  level = _LEVEL_MAP[_AUTONOMY_LEVEL.value]
  exec_mode = models.ExecutionMode(_EXECUTION_MODE.value)
  scope_type = models.ScopeType(_SCOPE_TYPE.value)
  default_project = (
      _DEFAULT_PROJECT_ID.value.strip()
      or os.environ.get('GOOGLE_CLOUD_PROJECT', '').strip()
      or models.DEFAULT_PROJECT_ID
  )
  target_projects = tuple(
      p.strip() for p in _TARGET_PROJECT_IDS.value.split(',') if p.strip()
  ) or (default_project,)
  enabled_resources = cloud_resources.parse_resource_types(
      _RESOURCE_TYPES.value.split(',')
  )
  if _MODE.value == 'server':
    api = build_fastapi_app(
        autonomy_level=level,
        cluster_mode=_CLUSTER_MODE.value,
        execution_mode=exec_mode,
        contacts_mode=_CONTACTS_MODE.value,
        inventory_mode=_INVENTORY_MODE.value,
        security_mode=_SECURITY_MODE.value,
        telemetry_mode=_TELEMETRY_MODE.value,
        state_mode=_STATE_MODE.value,
        firestore_database=_FIRESTORE_DATABASE.value,
        default_project_id=default_project,
        scope_type=scope_type,
        target_project_ids=target_projects,
        folder_id=_FOLDER_ID.value,
        organization_id=_ORGANIZATION_ID.value,
        enabled_resource_types=enabled_resources,
        dev_user_email=_DEV_USER_EMAIL.value,
        auth_mode=models.AuthMode(_AUTH_MODE.value),
        iap_expected_audience=_IAP_EXPECTED_AUDIENCE.value,
        iap_project_number=_IAP_PROJECT_NUMBER.value,
        oidc_expected_audience=_OIDC_EXPECTED_AUDIENCE.value,
        allowed_oidc_emails=auth.parse_email_csv(_ALLOWED_OIDC_EMAILS.value),
        bootstrap_admin_emails=auth.parse_email_csv(
            _BOOTSTRAP_ADMIN_EMAIL.value
        ),
        invoker_sa_email=_INVOKER_SA_EMAIL.value,
        auto_provision_iap_viewer=_AUTO_PROVISION_IAP_VIEWER.value,
        public_lb_enabled=_PUBLIC_LB_ENABLED.value,
    )
    uvicorn.run(api, host='0.0.0.0', port=_PORT.value)
    return

  runner, gate, _ = create_runtime(
      autonomy_level=level,
      cluster_mode=_CLUSTER_MODE.value,
      execution_mode=exec_mode,
      contacts_mode=_CONTACTS_MODE.value,
      inventory_mode=_INVENTORY_MODE.value,
      security_mode=_SECURITY_MODE.value,
      telemetry_mode=_TELEMETRY_MODE.value,
      default_project_id=default_project,
      default_folder_id=_FOLDER_ID.value,
      default_organization_id=_ORGANIZATION_ID.value,
      known_projects=target_projects,
  )
  logging.info(
      'Running GCP Day-2 CLI scope=%s level=%s mode=%s services=%s',
      scope_type.value,
      gate.configured_level.name,
      gate.execution_mode.value,
      ','.join(rt.value for rt in enabled_resources),
  )
  result = asyncio.run(
      run_prompt(runner, 'cli-user', 'cli-session', _PROMPT.value)
  )
  print(result)


if __name__ == '__main__':
  app.run(main)
