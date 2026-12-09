"""Cloud Run HTTP server, management web console, and CLI entrypoint."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
import dataclasses
import os
import pathlib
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
from gke_day2_platform import contacts
from gke_day2_platform import gke_tools
from gke_day2_platform import guardrails
from gke_day2_platform import models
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
_CLUSTER_MODE = flags.DEFINE_enum(
    'cluster_mode',
    default='memory',
    enum_values=['memory', 'gke'],
    help='Cluster backend: in-memory fixture or live Kubernetes API.',
)
_CONTACTS_MODE = flags.DEFINE_enum(
    'contacts_mode',
    default='memory',
    enum_values=['memory', 'gcp'],
    help='Essential Contacts backend: in-memory fixture or live GCP v1 API.',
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
_PROMPT = flags.DEFINE_string(
    'prompt',
    default='Analyze GKE deployments in prod-gke-cluster-1 for drift and FinOps.',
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
    'full_audit', 'sre_triage', 'drift_check', 'finops', 'secops'
]


class Day2RunRequest(pydantic.BaseModel):
  """HTTP payload accepted by POST /v1/day2/run (ChatOps or scheduler)."""

  user_id: str = 'platform-ops'
  session_id: str = 'default-session'
  project_id: str | None = None
  prompt: str
  execution_mode: models.ExecutionMode | None = None


class Day2RunResponse(pydantic.BaseModel):
  """Structured HTTP response returned by the ADK Day-2 runtime."""

  autonomy_level: str
  execution_mode: str
  project_id: str
  response_text: str
  audit_events: int
  admin_reports_sent: int


class SettingsUpdateRequest(pydantic.BaseModel):
  """Admin update payload for platform operating mode and safety thresholds."""

  autonomy_level: Literal['L0', 'L1', 'L2', 'L3'] | None = None
  execution_mode: models.ExecutionMode | None = None
  max_blast_radius_ratio: float | None = pydantic.Field(
      default=None, gt=0.0, le=1.0
  )
  min_confidence: float | None = pydantic.Field(default=None, ge=0.0, le=1.0)
  default_project_id: str | None = None


class ProcessCreateRequest(pydantic.BaseModel):
  """Manual trigger payload for launching a Day-2 workflow process."""

  project_id: str
  cluster_name: str
  namespace: str = ''
  workflow: WorkflowType = 'full_audit'
  execution_mode: models.ExecutionMode | None = None
  desired_manifests_json: str = ''


class ContactOverrideRequest(pydantic.BaseModel):
  """Adds or updates a project-local Essential Contacts override."""

  email: str = pydantic.Field(min_length=3)
  categories: list[str] = pydantic.Field(min_length=1)
  language_tag: str = 'en'


class RemediationExecuteRequest(pydantic.BaseModel):
  """Manual execution trigger for a pending or approved remediation."""

  dry_run: bool = False


class RemediationRejectRequest(pydantic.BaseModel):
  """Manual rejection reason recorded for audit traceability."""

  reason: str = pydantic.Field(min_length=1)


class UserCreateRequest(pydantic.BaseModel):
  """Creates a managed console user with scoped RBAC role and projects."""

  email: str = pydantic.Field(min_length=3)
  display_name: str = pydantic.Field(min_length=1)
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
    default_project_id: str = models.DEFAULT_PROJECT_ID,
    contacts_resolver: contacts.EssentialContactsResolver | None = None,
) -> tuple[
    runners.InMemoryRunner, guardrails.PolicyGate, gke_tools.GkeDay2Toolset
]:
  """Initializes PolicyGate, Essential Contacts resolver, tools, and runner."""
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
  resolver = contacts_resolver or (
      contacts.GcpEssentialContactsResolver(known_projects=(default_project_id,))
      if contacts_mode == 'gcp'
      else contacts.InMemoryEssentialContactsResolver()
  )
  toolset = gke_tools.GkeDay2Toolset(
      data_source=data_source,
      policy_gate=gate,
      contacts_resolver=resolver,
      default_project_id=default_project_id,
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


def _extract_actor_email(request: fastapi.Request, dev_user_email: str) -> str:
  raw = request.headers.get('X-Goog-Authenticated-User-Email', '').strip()
  if raw:
    return raw.split(':', 1)[-1].strip().lower()
  return dev_user_email.strip().lower()


def _check_project_access(user: models.ConsoleUser, project_id: str) -> None:
  if (
      user.role != models.UserRole.ADMIN
      and user.assigned_projects
      and project_id not in user.assigned_projects
  ):
    raise fastapi.HTTPException(
        status_code=403,
        detail=f'User {user.email} is not assigned to project {project_id}.',
    )


def _format_report_markdown(report: models.AdminReportDict) -> str:
  recipients = ', '.join(report['recipients']) or '_none resolved_'
  categories = ', '.join(report['contact_categories']) or '_none_'
  rules = '\n'.join(f'- {r}' for r in report['violated_rules']) or '- None'
  patch = report['recommended_patch_yaml'] or '# No patch payload attached.'
  return (
      f"# Day-2 Report `{report['report_id']}`\n\n"
      f"- **Project:** `{report['project_id']}`\n"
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
      f"## Routing Reason\n\n{report['reason']}\n\n"
      f"## Violated Rules\n\n{rules}\n\n"
      f"## Recommended Patch\n\n```yaml\n{patch}\n```\n"
  )


def _run_deterministic_workflow(
    req: ProcessCreateRequest,
    actor: models.ConsoleUser,
    toolset: gke_tools.GkeDay2Toolset,
    gate: guardrails.PolicyGate,
    state: store.PlatformStateStore,
) -> models.ProcessRun:
  """Executes deterministic Day-2 checks and tracks findings & remediations."""
  effective_mode = req.execution_mode or gate.execution_mode
  run_id = store.new_id('run')
  started_at = store.utc_now_iso()
  findings: list[models.FindingRecord] = []
  report_ids: list[str] = []

  deployments = toolset.data_source.get_deployments(
      req.cluster_name, req.namespace
  )
  tier_by_dep = {d.name: d.tier for d in deployments}

  with gate.override_execution_mode(effective_mode):
    if req.workflow in ('full_audit', 'sre_triage'):
      for dep in deployments:
        metrics = toolset.query_gke_metrics(
            req.cluster_name, dep.namespace, dep.name
        )
        err_rate = float(metrics.get('http_5xx_rate') or 0.0)
        if dep.replicas_ready < dep.replicas_desired or err_rate >= 0.01:
          logs = toolset.query_gke_logs(
              req.cluster_name, dep.namespace, dep.name
          )
          findings.append(
              models.FindingRecord(
                  finding_id=store.new_id('fnd'),
                  run_id=run_id,
                  project_id=req.project_id,
                  cluster_name=req.cluster_name,
                  namespace=dep.namespace,
                  deployment=dep.name,
                  category='sre',
                  severity='high',
                  summary=(
                      f'{dep.name} degraded ({dep.replicas_ready}/'
                      f'{dep.replicas_desired} ready, 5xx={err_rate:.3f})'
                  ),
                  details={'metrics': metrics, 'logs': logs['log_lines']},
              )
          )

    if req.workflow in ('full_audit', 'drift_check'):
      if req.desired_manifests_json.strip():
        drift_report = toolset.detect_gke_manifest_drift(
            req.cluster_name,
            req.namespace or (deployments[0].namespace if deployments else ''),
            req.desired_manifests_json,
        )
        for item in drift_report['findings']:
          dep_name = str(item['deployment'])
          ns = str(item['namespace'])
          rec_id = store.new_id('rem')
          summary = (
              f"Reconcile {item['field']} drift on {dep_name} "
              f"({item['live_value']} -> {item['desired_value']})"
          )
          patch = f"deployment: {dep_name}\n{item['field']}: {item['desired_value']}"
          outcome = toolset.dispatch_recommendation(
              recommendation_id=rec_id,
              action_type='propose_gitops_pr',
              service_tier=tier_by_dep.get(
                  dep_name, models.ServiceTier.TIER_2
              ).value,
              target_ratio=0.10,
              dry_run_passed=True,
              confidence=0.90,
              summary=summary,
              project_id=req.project_id,
              categories_csv='TECHNICAL',
              recommended_patch_yaml=patch,
          )
          report_id = _record_dispatch_artifacts(
              rec_id=rec_id,
              run_id=run_id,
              project_id=req.project_id,
              cluster_name=req.cluster_name,
              namespace=ns,
              deployment=dep_name,
              action_type='propose_gitops_pr',
              service_tier=tier_by_dep.get(dep_name, models.ServiceTier.TIER_2),
              target_ratio=0.10,
              confidence=0.90,
              summary=summary,
              branch=f'day2/drift-{dep_name}',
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
                  project_id=req.project_id,
                  cluster_name=req.cluster_name,
                  namespace=ns,
                  deployment=dep_name,
                  category='drift',
                  severity=str(item['severity']),
                  summary=summary,
                  details=item,
              )
          )

    if req.workflow in ('full_audit', 'finops'):
      finops_report = toolset.analyze_finops_rightsizing(
          req.cluster_name, req.namespace
      )
      for rec in finops_report['recommendations']:
        dep_name = str(rec['deployment'])
        ns = str(rec['namespace'])
        rec_id = store.new_id('rem')
        summary = (
            f"Rightsize {dep_name} (save {rec['estimated_cpu_savings_pct']}% "
            f"CPU, {rec['estimated_memory_savings_pct']}% memory)"
        )
        patch = (
            f"deployment: {dep_name}\n"
            f"recommended_total_cpu_millicores: {rec['recommended_cpu_millicores']}\n"
            f"recommended_total_memory_mib: {rec['recommended_memory_mib']}"
        )
        outcome = toolset.dispatch_recommendation(
            recommendation_id=rec_id,
            action_type='propose_gitops_pr',
            service_tier=tier_by_dep.get(
                dep_name, models.ServiceTier.TIER_2
            ).value,
            target_ratio=0.10,
            dry_run_passed=True,
            confidence=0.92,
            summary=summary,
            project_id=req.project_id,
            categories_csv='BILLING,TECHNICAL',
            recommended_patch_yaml=patch,
        )
        report_id = _record_dispatch_artifacts(
            rec_id=rec_id,
            run_id=run_id,
            project_id=req.project_id,
            cluster_name=req.cluster_name,
            namespace=ns,
            deployment=dep_name,
            action_type='propose_gitops_pr',
            service_tier=tier_by_dep.get(dep_name, models.ServiceTier.TIER_2),
            target_ratio=0.10,
            confidence=0.92,
            summary=summary,
            branch=f'day2/finops-{dep_name}',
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
                project_id=req.project_id,
                cluster_name=req.cluster_name,
                namespace=ns,
                deployment=dep_name,
                category='finops',
                severity='medium',
                summary=summary,
                details=rec,
            )
        )

    if req.workflow in ('full_audit', 'secops'):
      cve_report = toolset.prioritize_reachable_cves(
          req.cluster_name, req.namespace
      )
      for cve in cve_report['cves']:
        dep_name = str(cve['deployment'])
        ns = str(cve['namespace'])
        tier_val = cve['tier']
        tier = (
            tier_val
            if isinstance(tier_val, models.ServiceTier)
            else models.ServiceTier(str(tier_val))
        )
        rec_id = store.new_id('rem')
        summary = (
            f"Patch {cve['cve_id']} on {dep_name} "
            f"(score {cve['priority_score']}, tier {tier.value})"
        )
        patch = f"deployment: {dep_name}\nremediate_cve: {cve['cve_id']}"
        outcome = toolset.dispatch_recommendation(
            recommendation_id=rec_id,
            action_type='propose_gitops_pr',
            service_tier=tier.value,
            target_ratio=0.10,
            dry_run_passed=True,
            confidence=0.88,
            summary=summary,
            project_id=req.project_id,
            categories_csv='SECURITY,TECHNICAL',
            recommended_patch_yaml=patch,
        )
        report_id = _record_dispatch_artifacts(
            rec_id=rec_id,
            run_id=run_id,
            project_id=req.project_id,
            cluster_name=req.cluster_name,
            namespace=ns,
            deployment=dep_name,
            action_type='propose_gitops_pr',
            service_tier=tier,
            target_ratio=0.10,
            confidence=0.88,
            summary=summary,
            branch=f"day2/secops-{str(cve['cve_id']).lower()}",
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
                project_id=req.project_id,
                cluster_name=req.cluster_name,
                namespace=ns,
                deployment=dep_name,
                category='cve',
                severity='high' if float(cve['cvss_score']) >= 8.0 else 'medium',
                summary=summary,
                details={
                    k: (v.value if isinstance(v, models.ServiceTier) else v)
                    for k, v in cve.items()
                },
            )
        )

  state.add_findings(findings)
  _sync_toolset_reports(toolset, state)
  gate.record_audit(
      agent_name=actor.email,
      tool_name=f'process:{req.workflow}',
      allowed=True,
      summary=(
          f'run={run_id} project={req.project_id} cluster={req.cluster_name} '
          f'mode={effective_mode.value} findings={len(findings)} '
          f'reports={len(report_ids)}'
      ),
  )
  run = models.ProcessRun(
      run_id=run_id,
      project_id=req.project_id,
      cluster_name=req.cluster_name,
      workflow=req.workflow,
      execution_mode=effective_mode,
      status=models.ProcessStatus.COMPLETED,
      initiated_by=actor.email,
      started_at_utc=started_at,
      finished_at_utc=store.utc_now_iso(),
      summary=(
          f'{len(findings)} finding(s), {len(report_ids)} report(s) recorded '
          f'in {effective_mode.value} mode.'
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
    cluster_name: str,
    namespace: str,
    deployment: str,
    action_type: str,
    service_tier: models.ServiceTier,
    target_ratio: float,
    confidence: float,
    summary: str,
    branch: str,
    patch: str,
    outcome: models.RecommendationDispatchDict,
    state: store.PlatformStateStore,
) -> str:
  admin_report = outcome.get('admin_report')
  report_id = admin_report['report_id'] if admin_report else ''
  if admin_report:
    state.save_report(admin_report)
  if outcome.get('executed'):
    status = models.RemediationStatus.EXECUTED
    exec_status = str(outcome.get('execution_result', {}).get('status', 'ok'))
  elif outcome.get('disposition') == models.RecommendationDisposition.DRY_RUN.value:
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
          cluster_name=cluster_name,
          namespace=namespace,
          deployment=deployment,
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
    default_project_id: str = models.DEFAULT_PROJECT_ID,
    dev_user_email: str = '',
    state_store: store.PlatformStateStore | None = None,
    contacts_resolver: contacts.EssentialContactsResolver | None = None,
) -> fastapi.FastAPI:
  """Constructs the FastAPI service and Day-2 management web interface."""
  runner, gate, toolset = create_runtime(
      autonomy_level=autonomy_level,
      cluster_mode=cluster_mode,
      execution_mode=execution_mode,
      contacts_mode=contacts_mode,
      default_project_id=default_project_id,
      contacts_resolver=contacts_resolver,
  )
  state: store.PlatformStateStore = state_store or store.InMemoryStateStore()
  api = fastapi.FastAPI(title='GKE Day-2 Agentic Platform')

  def require_user(
      request: fastapi.Request, allowed_roles: frozenset[models.UserRole]
  ) -> models.ConsoleUser:
    email = _extract_actor_email(request, dev_user_email)
    if not email:
      raise fastapi.HTTPException(
          status_code=401,
          detail='Authentication required via IAP identity header.',
      )
    user = state.find_user_by_email(email)
    if user is None or not user.active:
      raise fastapi.HTTPException(
          status_code=403,
          detail=f'User {email} is not authorized or is disabled.',
      )
    if user.role not in allowed_roles:
      raise fastapi.HTTPException(
          status_code=403,
          detail=f'Role {user.role.value} lacks permission for this operation.',
      )
    return user

  def current_settings() -> dict[str, object]:
    return store.serialize_dataclass(
        models.PlatformSettings(
            autonomy_level=gate.configured_level,
            execution_mode=gate.execution_mode,
            max_blast_radius_ratio=gate.max_blast_radius_ratio,
            min_confidence=gate.min_confidence,
            default_project_id=toolset.default_project_id,
            contacts_mode=contacts_mode,
        )
    )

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
  def healthz() -> dict[str, str]:
    return {
        'status': 'ok',
        'autonomy_level': gate.configured_level.name,
        'execution_mode': gate.execution_mode.value,
        'contacts_mode': contacts_mode,
    }

  @api.get('/v1/me')
  def get_me(request: fastapi.Request) -> dict[str, object]:
    user = require_user(request, _ALL_ROLES)
    return store.serialize_dataclass(user)

  # --- Setup / Operating Mode Configuration ---
  @api.get('/v1/settings')
  def get_settings(request: fastapi.Request) -> dict[str, object]:
    require_user(request, _ALL_ROLES)
    return current_settings()

  @api.patch('/v1/settings')
  def update_settings(
      req: SettingsUpdateRequest, request: fastapi.Request
  ) -> dict[str, object]:
    actor = require_user(request, _ADMIN_ROLES)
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
    gate.record_audit(
        agent_name=actor.email,
        tool_name='settings:update',
        allowed=True,
        summary=f'level={updated["autonomy_level"]} mode={updated["execution_mode"]}',
    )
    return updated

  # --- Projects & Google Cloud Essential Contacts ---
  @api.get('/v1/projects')
  def list_projects(request: fastapi.Request) -> dict[str, object]:
    user = require_user(request, _ALL_ROLES)
    cluster_map: dict[str, tuple[str, ...]] = {}
    if isinstance(toolset.data_source, gke_tools.InMemoryClusterDataSource):
      cluster_map = toolset.data_source.list_project_clusters()
    all_ids = sorted(
        set(toolset.contacts_resolver.list_projects())
        | set(cluster_map)
        | {toolset.default_project_id}
    )
    if user.role != models.UserRole.ADMIN and user.assigned_projects:
      all_ids = [p for p in all_ids if p in user.assigned_projects]
    return {
        'projects': [
            {'project_id': pid, 'clusters': list(cluster_map.get(pid, ()))}
            for pid in all_ids
        ]
    }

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
    gate.record_audit(
        agent_name=actor.email,
        tool_name='contacts:remove_override',
        allowed=True,
        summary=f'project={project_id} removed_override=true',
    )
    return {'status': 'deleted'}

  # --- Processes ---
  @api.get('/v1/processes')
  def list_processes(
      request: fastapi.Request, project_id: str = ''
  ) -> dict[str, object]:
    user = require_user(request, _ALL_ROLES)
    if project_id:
      _check_project_access(user, project_id)
    runs = state.list_processes(project_id=project_id)
    if user.role != models.UserRole.ADMIN and user.assigned_projects:
      runs = tuple(r for r in runs if r.project_id in user.assigned_projects)
    return {'processes': [store.serialize_dataclass(r) for r in runs]}

  @api.post('/v1/processes', status_code=201)
  def trigger_process(
      req: ProcessCreateRequest, request: fastapi.Request
  ) -> dict[str, object]:
    actor = require_user(request, _OPERATOR_ROLES)
    _check_project_access(actor, req.project_id)
    run = _run_deterministic_workflow(req, actor, toolset, gate, state)
    return store.serialize_dataclass(run)

  @api.post('/v1/processes/{run_id}/cancel')
  def cancel_process(
      run_id: str, request: fastapi.Request
  ) -> dict[str, object]:
    actor = require_user(request, _OPERATOR_ROLES)
    existing = state.get_process(run_id)
    if existing is None:
      raise fastapi.HTTPException(status_code=404, detail='Process not found.')
    _check_project_access(actor, existing.project_id)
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
      q: str = '',
  ) -> dict[str, object]:
    user = require_user(request, _ALL_ROLES)
    if project_id:
      _check_project_access(user, project_id)
    _sync_toolset_reports(toolset, state)
    reports = state.list_reports(
        project_id=project_id, disposition=disposition, query=q
    )
    if user.role != models.UserRole.ADMIN and user.assigned_projects:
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
    if output_format == 'json':
      return responses.JSONResponse(
          content=report,
          headers={
              'Content-Disposition': (
                  f'attachment; filename="{report_id}.json"'
              )
          },
      )
    return responses.PlainTextResponse(
        content=_format_report_markdown(report),
        media_type='text/markdown',
        headers={
            'Content-Disposition': f'attachment; filename="{report_id}.md"'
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
        reason=f"Manual resend by {actor.email} (source {report_id}).",
        summary=original['summary'],
        project_id=original['project_id'],
        categories_csv=','.join(original['contact_categories']),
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
  ) -> dict[str, object]:
    user = require_user(request, _ALL_ROLES)
    if project_id:
      _check_project_access(user, project_id)
    findings = state.list_findings(
        project_id=project_id, category=category, run_id=run_id
    )
    if user.role != models.UserRole.ADMIN and user.assigned_projects:
      findings = tuple(
          f for f in findings if f.project_id in user.assigned_projects
      )
    return {'results': [store.serialize_dataclass(f) for f in findings]}

  @api.get('/v1/audit')
  def list_audit(request: fastapi.Request) -> dict[str, object]:
    require_user(request, _ALL_ROLES)
    return {
        'audit': [
            store.serialize_dataclass(entry)
            for entry in reversed(gate.audit_log)
        ]
    }

  # --- Manual Remediations ---
  @api.get('/v1/remediations')
  def list_remediations(
      request: fastapi.Request, project_id: str = '', status: str = ''
  ) -> dict[str, object]:
    user = require_user(request, _ALL_ROLES)
    if project_id:
      _check_project_access(user, project_id)
    items = state.list_remediations(project_id=project_id, status=status)
    if user.role != models.UserRole.ADMIN and user.assigned_projects:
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
        summary=f'remediation={remediation_id} project={rem.project_id}',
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
        repo=rem.repo,
        branch=rem.branch,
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
            f'remediation={remediation_id} dry_run={req.dry_run} '
            f'disposition={outcome["disposition"]} executed={outcome["executed"]}'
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
        summary=f'remediation={remediation_id} project={rem.project_id}',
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
    target_project = (
        req.project_id.strip()
        if req.project_id and req.project_id.strip()
        else toolset.default_project_id
    )
    _check_project_access(actor, target_project)
    with gate.override_execution_mode(req.execution_mode) as effective_mode:
      scoped_prompt = f'[project_id={target_project}] {req.prompt}'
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
        project_id=target_project,
        response_text=output,
        audit_events=len(gate.audit_log),
        admin_reports_sent=sum(
            1
            for r in toolset.admin_reports
            if r['delivery_status'] == 'sent'
        ),
    )

  return api


def main(argv: Sequence[str]) -> None:
  if len(argv) > 1:
    raise app.UsageError(f'Unexpected positional arguments: {argv[1:]}')
  level = _LEVEL_MAP[_AUTONOMY_LEVEL.value]
  exec_mode = models.ExecutionMode(_EXECUTION_MODE.value)
  default_project = (
      _DEFAULT_PROJECT_ID.value.strip()
      or os.environ.get('GOOGLE_CLOUD_PROJECT', '').strip()
      or models.DEFAULT_PROJECT_ID
  )
  if _MODE.value == 'server':
    api = build_fastapi_app(
        autonomy_level=level,
        cluster_mode=_CLUSTER_MODE.value,
        execution_mode=exec_mode,
        contacts_mode=_CONTACTS_MODE.value,
        default_project_id=default_project,
        dev_user_email=_DEV_USER_EMAIL.value,
    )
    uvicorn.run(api, host='0.0.0.0', port=_PORT.value)
    return

  runner, gate, _ = create_runtime(
      autonomy_level=level,
      cluster_mode=_CLUSTER_MODE.value,
      execution_mode=exec_mode,
      contacts_mode=_CONTACTS_MODE.value,
      default_project_id=default_project,
  )
  logging.info(
      'Running GKE Day-2 CLI project=%s level=%s execution_mode=%s '
      'contacts_mode=%s',
      default_project,
      gate.configured_level.name,
      gate.execution_mode.value,
      _CONTACTS_MODE.value,
  )
  result = asyncio.run(
      run_prompt(runner, 'cli-user', 'cli-session', _PROMPT.value)
  )
  print(result)


if __name__ == '__main__':
  app.run(main)
