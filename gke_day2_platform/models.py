"""Typed domain models for the multi-service GCP Day-2 agentic platform."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import dataclasses
import enum
from typing import TypedDict

DEFAULT_PROJECT_ID = 'example-platform-pilot'
DEFAULT_FOLDER_ID = '987654321098'
DEFAULT_ORGANIZATION_ID = '123456789012'


class ScopeType(str, enum.Enum):
  """Target Google Cloud hierarchy scope for Day-2 evaluations."""

  SINGLE_PROJECT = 'single_project'
  MULTI_PROJECT = 'multi_project'
  FOLDER = 'folder'
  ORGANIZATION = 'organization'


class ResourceType(str, enum.Enum):
  """Supported Google Cloud workload/service platforms for Day-2 evaluation."""

  GKE = 'gke'
  CLOUD_RUN = 'cloud_run'
  CLOUD_SQL = 'cloud_sql'
  GCE = 'gce'
  DATAPROC = 'dataproc'
  VERTEX_AI = 'vertex_ai'


ALL_RESOURCE_TYPES: tuple[ResourceType, ...] = (
    ResourceType.GKE,
    ResourceType.CLOUD_RUN,
    ResourceType.CLOUD_SQL,
    ResourceType.GCE,
    ResourceType.DATAPROC,
    ResourceType.VERTEX_AI,
)


class RawCveInput(TypedDict):
  """Input CVE or security finding record for a workload/resource."""

  project_id: str
  cve_id: str
  cluster: str
  namespace: str
  deployment: str
  tier: str
  cvss_score: float
  internet_exposed: bool
  fix_available: bool


class RawSecurityFinding(TypedDict, total=False):
  """Normalized CVE or posture record across all GCP resource types."""

  project_id: str
  resource_type: str
  location: str
  resource_name: str
  finding_id: str
  finding_kind: str
  severity: str
  tier: str
  cvss_score: float
  internet_exposed: bool
  fix_available: bool
  exploit_known: bool
  package_name: str
  installed_version: str
  fixed_version: str
  summary: str
  recommendation: str
  remediation_action: str
  remediation_patch_yaml: str
  source: str


class DeploymentListReport(TypedDict):
  """JSON-serializable report of live GKE Deployments."""

  cluster: str
  namespace: str
  count: int
  deployments: Sequence[Mapping[str, object]]


class CloudResourceListReport(TypedDict):
  """JSON-serializable report of multi-service GCP resources for a project."""

  project_id: str
  resource_types: tuple[str, ...]
  count: int
  resources: Sequence[Mapping[str, object]]


class ScopeResolutionReport(TypedDict):
  """JSON-serializable result of expanding an evaluation scope to projects."""

  scope_type: str
  folder_id: str
  organization_id: str
  project_count: int
  project_ids: tuple[str, ...]


class DriftReport(TypedDict):
  """JSON-serializable configuration drift report."""

  cluster: str
  namespace: str
  drift_count: int
  findings: Sequence[Mapping[str, object]]


class ResourceDriftReport(TypedDict):
  """JSON-serializable configuration drift report for any GCP resource type."""

  project_id: str
  resource_type: str
  location: str
  drift_count: int
  findings: Sequence[Mapping[str, object]]


class FinOpsReport(TypedDict):
  """JSON-serializable GKE FinOps rightsizing report."""

  cluster: str
  namespace: str
  recommendation_count: int
  recommendations: Sequence[Mapping[str, object]]


class ScopeFinOpsReport(TypedDict):
  """JSON-serializable FinOps evaluation report across projects and services."""

  project_ids: tuple[str, ...]
  resource_types: tuple[str, ...]
  pricing_basis: str
  recommendation_count: int
  recommendations: Sequence[Mapping[str, object]]
  assessment_count: int
  assessments: Sequence[Mapping[str, object]]
  total_estimated_monthly_cost_usd: float
  total_estimated_monthly_savings_usd: float
  allocation_compliance_pct: float
  by_service: Mapping[str, Mapping[str, float | int]]
  by_domain: Mapping[str, int]
  by_capability: Mapping[str, int]


class ScopeForecastReport(TypedDict):
  """JSON-serializable Smoke Detector forecast report across scoped assets."""

  project_ids: tuple[str, ...]
  resource_types: tuple[str, ...]
  telemetry_mode: str
  horizon_hours: float
  monitored_series_count: int
  forecast_count: int
  imminent_count: int
  warning_count: int
  watch_count: int
  by_status: Mapping[str, int]
  by_service: Mapping[str, int]
  forecasts: Sequence[Mapping[str, object]]


class CveReport(TypedDict):
  """JSON-serializable prioritized CVE report."""

  cluster: str
  namespace: str
  cve_count: int
  cves: Sequence[Mapping[str, object]]


class ScopeSecurityReport(TypedDict):
  """JSON-serializable CVE and posture report across projects and services."""

  project_ids: tuple[str, ...]
  resource_types: tuple[str, ...]
  security_mode: str
  finding_count: int
  fixable_count: int
  exploited_count: int
  by_severity: Mapping[str, int]
  by_kind: Mapping[str, int]
  findings: Sequence[Mapping[str, object]]


class ProjectContactsReport(TypedDict):
  """JSON-serializable list of resolved Essential Contacts for a GCP project."""

  project_id: str
  categories: tuple[str, ...]
  count: int
  contacts: Sequence[Mapping[str, object]]


class PolicyDecisionDict(TypedDict):
  """JSON-serializable guardrail evaluation result."""

  allowed: bool
  requires_human_approval: bool
  reason: str
  violated_rules: tuple[str, ...]


class PrProposalDict(TypedDict, total=False):
  """JSON-serializable GitOps PR proposal or rejection result."""

  status: str
  repo: str
  branch: str
  summary: str
  requires_human_approval: bool
  patch_bytes: int
  reason: str
  violated_rules: list[str]


class PatchPlanDict(TypedDict, total=False):
  """JSON-serializable bounded L3 canary patch plan recorded or rejected."""

  status: str
  project_id: str
  resource_type: str
  resource_name: str
  finding_id: str
  target_ratio: float
  summary: str
  requires_human_approval: bool
  patch_bytes: int
  reason: str
  violated_rules: list[str]


class AdminReportDict(TypedDict):
  """Structured report targeted to a GCP project's Essential Contacts."""

  report_id: str
  timestamp_utc: str
  project_id: str
  resource_type: str
  resource_name: str
  recommendation_id: str
  action_type: str
  service_tier: str
  disposition: str
  delivery_status: str
  reason: str
  summary: str
  recommendation: str
  recommended_patch_yaml: str
  contact_categories: tuple[str, ...]
  recipients: tuple[str, ...]
  requires_human_approval: bool
  violated_rules: tuple[str, ...]


class RecommendationDispatchDict(TypedDict, total=False):
  """Outcome of routing an evaluated Day-2 recommendation."""

  recommendation_id: str
  project_id: str
  resource_type: str
  resource_name: str
  disposition: str
  executed: bool
  notified: bool
  reason: str
  requires_human_approval: bool
  execution_result: PrProposalDict | PatchPlanDict
  admin_report: AdminReportDict


class AutonomyLevel(enum.IntEnum):
  """Bounded autonomy tiers controlling what agents may execute."""

  L0_OBSERVER = 0
  L1_PR_COPILOT = 1
  L2_ASSISTED = 2
  L3_BOUNDED = 3


class ExecutionMode(str, enum.Enum):
  """Operating modes controlling simulation, reporting, and execution."""

  DRY_RUN = 'dry_run'
  NOTIFICATION_ONLY = 'notification_only'
  AUTOMATIC = 'automatic'


class RecommendationDisposition(str, enum.Enum):
  """Final routing outcome for an evaluated Day-2 recommendation."""

  DRY_RUN = 'dry_run'
  NOTIFICATION_ONLY = 'notification_only'
  EXECUTE = 'execute'


class ServiceTier(str, enum.Enum):
  """Business criticality tier of a cloud workload or resource."""

  TIER_0 = 'tier-0'
  TIER_1 = 'tier-1'
  TIER_2 = 'tier-2'
  NON_PROD = 'non-prod'


class UserRole(str, enum.Enum):
  """Role-based access tier for the Day-2 management web console."""

  VIEWER = 'viewer'
  OPERATOR = 'operator'
  ADMIN = 'admin'


class AuthMode(str, enum.Enum):
  """Authentication verification mode for HTTP callers."""

  IAP_STRICT = 'iap_strict'
  IAP_HEADER = 'iap_header'
  DEV = 'dev'


class ProcessStatus(str, enum.Enum):
  """Lifecycle status of a Day-2 audit or remediation process run."""

  QUEUED = 'queued'
  RUNNING = 'running'
  COMPLETED = 'completed'
  FAILED = 'failed'
  CANCELLED = 'cancelled'


class RemediationStatus(str, enum.Enum):
  """Lifecycle status of a tracked manual or automated remediation."""

  PENDING_REVIEW = 'pending_review'
  APPROVED = 'approved'
  EXECUTED = 'executed'
  REJECTED = 'rejected'
  DRY_RUN_PREVIEW = 'dry_run_preview'


@dataclasses.dataclass(frozen=True)
class EvaluationScope:
  """Canonical selector for projects, a folder, or an entire organization."""

  scope_type: ScopeType = ScopeType.SINGLE_PROJECT
  project_ids: tuple[str, ...] = (DEFAULT_PROJECT_ID,)
  folder_id: str = ''
  organization_id: str = ''


@dataclasses.dataclass(frozen=True)
class CloudResourceSnapshot:
  """Unified snapshot across GKE, Cloud SQL, GCE, Dataproc, and Vertex AI."""

  project_id: str
  resource_type: ResourceType
  location: str
  name: str
  tier: ServiceTier
  state: str
  version: str
  capacity_units: int
  ready_units: int
  cpu_provisioned_millicores: int
  cpu_p95_millicores: int
  memory_provisioned_mib: int
  memory_p95_mib: int
  config: tuple[tuple[str, str], ...] = ()
  labels: tuple[tuple[str, str], ...] = ()


@dataclasses.dataclass(frozen=True)
class ResourceDriftFinding:
  """Configuration drift detected between desired spec and a live resource."""

  project_id: str
  resource_type: ResourceType
  location: str
  resource_name: str
  field: str
  desired_value: str
  live_value: str
  severity: str


@dataclasses.dataclass(frozen=True)
class ResourceFinOpsRecommendation:
  """Rightsizing recommendation for any supported over-provisioned resource."""

  project_id: str
  resource_type: ResourceType
  location: str
  resource_name: str
  tier: ServiceTier
  current_cpu_millicores: int
  recommended_cpu_millicores: int
  current_memory_mib: int
  recommended_memory_mib: int
  estimated_cpu_savings_pct: float
  estimated_memory_savings_pct: float


@dataclasses.dataclass(frozen=True)
class FinOpsAssessment:
  """FinOps Foundation-aligned recommendation emitted by a service evaluator."""

  rule_id: str
  framework_domain: str
  framework_capability: str
  project_id: str
  resource_type: ResourceType
  location: str
  resource_name: str
  tier: ServiceTier
  severity: str
  current_monthly_est_usd: float
  estimated_monthly_savings_usd: float
  current_cpu_millicores: int
  recommended_cpu_millicores: int
  current_memory_mib: int
  recommended_memory_mib: int
  estimated_cpu_savings_pct: float
  estimated_memory_savings_pct: float
  summary: str
  recommendation: str
  remediation_action: str
  remediation_patch_yaml: str
  confidence: float = 0.85


@dataclasses.dataclass(frozen=True)
class MetricSeries:
  """Chronologically ordered metric samples used by the Smoke Detector."""

  project_id: str
  resource_type: ResourceType
  location: str
  resource_name: str
  tier: ServiceTier
  metric_name: str
  unit: str
  offset_hours: tuple[float, ...]
  values: tuple[float, ...]
  source: str = 'memory'


@dataclasses.dataclass(frozen=True)
class SmokeDetectorForecast:
  """Early-warning forecast predicting a potential service or infra issue."""

  forecast_id: str
  project_id: str
  resource_type: ResourceType
  location: str
  resource_name: str
  tier: ServiceTier
  metric_name: str
  unit: str
  current_value: float
  baseline_ewma: float
  warning_threshold: float
  critical_threshold: float
  slope_per_hour: float
  r_squared: float
  z_score: float
  accelerating: bool
  predicted_value_at_horizon: float
  time_to_breach_hours: float | None
  status: str
  severity: str
  risk_score: float
  confidence: float
  likely_issue: str
  summary: str
  recommendation: str
  remediation_action: str
  remediation_patch_yaml: str
  recent_values: tuple[float, ...]
  source: str = 'memory'


@dataclasses.dataclass(frozen=True)
class PrioritizedSecurityFinding:
  """CVE or posture finding with priority score, guidance, and patch plan."""

  project_id: str
  resource_type: ResourceType
  location: str
  resource_name: str
  finding_id: str
  finding_kind: str
  severity: str
  tier: ServiceTier
  cvss_score: float
  internet_exposed: bool
  fix_available: bool
  exploit_known: bool
  package_name: str
  installed_version: str
  fixed_version: str
  priority_score: float
  summary: str
  recommendation: str
  remediation_action: str
  remediation_patch_yaml: str
  source: str


@dataclasses.dataclass(frozen=True)
class EssentialContact:
  """Resolved notification contact for a Google Cloud project."""

  project_id: str
  email: str
  categories: tuple[str, ...]
  validation_state: str = 'VALID'
  language_tag: str = 'en'
  source: str = 'gcp_essential_contacts'
  resource_name: str = ''


@dataclasses.dataclass(frozen=True)
class PlatformSettings:
  """Mutable runtime governance, scope, and service selection settings."""

  autonomy_level: AutonomyLevel
  execution_mode: ExecutionMode
  max_blast_radius_ratio: float
  min_confidence: float
  scope_type: ScopeType
  target_project_ids: tuple[str, ...]
  folder_id: str
  organization_id: str
  enabled_resource_types: tuple[ResourceType, ...]
  default_project_id: str
  contacts_mode: str
  inventory_mode: str
  security_mode: str
  telemetry_mode: str = 'memory'
  auth_mode: str = 'iap_header'
  public_lb_enabled: bool = False


@dataclasses.dataclass(frozen=True)
class AuthenticatedIdentity:
  """Verified caller identity extracted from IAP JWT, Google OIDC, or dev mode."""

  email: str
  auth_method: str
  subject: str = ''
  issuer: str = ''
  audience: str = ''


@dataclasses.dataclass(frozen=True)
class ConsoleUser:
  """Managed user record authorized to access the Day-2 web interface."""

  user_id: str
  email: str
  display_name: str
  role: UserRole
  assigned_projects: tuple[str, ...] = ()
  active: bool = True


@dataclasses.dataclass(frozen=True)
class ProcessRun:
  """Execution record for a triggered Day-2 workflow across a scope."""

  run_id: str
  scope_type: ScopeType
  target_project_ids: tuple[str, ...]
  folder_id: str
  organization_id: str
  resource_types: tuple[ResourceType, ...]
  cluster_name: str
  workflow: str
  execution_mode: ExecutionMode
  status: ProcessStatus
  initiated_by: str
  started_at_utc: str
  finished_at_utc: str = ''
  summary: str = ''
  finding_count: int = 0
  report_ids: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True)
class FindingRecord:
  """Structured diagnostic finding displayed under Results in the web UI."""

  finding_id: str
  run_id: str
  project_id: str
  resource_type: ResourceType
  location: str
  resource_name: str
  category: str
  severity: str
  summary: str
  details: Mapping[str, object]


@dataclasses.dataclass(frozen=True)
class RemediationRecord:
  """Candidate remediation manageable manually from the web console."""

  remediation_id: str
  run_id: str
  project_id: str
  resource_type: ResourceType
  location: str
  resource_name: str
  action_type: str
  service_tier: ServiceTier
  target_ratio: float
  confidence: float
  dry_run_passed: bool
  summary: str
  repo: str
  branch: str
  recommended_patch_yaml: str
  status: RemediationStatus
  recommendation: str = ''
  fix_available: bool = True
  human_approved: bool = False
  approved_by: str = ''
  approved_at_utc: str = ''
  rejected_by: str = ''
  rejection_reason: str = ''
  report_id: str = ''
  execution_status: str = ''


@dataclasses.dataclass(frozen=True)
class GkeDeploymentSnapshot:
  """Snapshot of a live GKE Deployment and its recent resource utilization."""

  cluster: str
  namespace: str
  name: str
  tier: ServiceTier
  replicas_desired: int
  replicas_ready: int
  image: str
  cpu_request_millicores: int
  cpu_p95_millicores: int
  memory_request_mib: int
  memory_p95_mib: int
  labels: tuple[tuple[str, str], ...] = ()
  project_id: str = DEFAULT_PROJECT_ID


@dataclasses.dataclass(frozen=True)
class DriftFinding:
  """Configuration drift detected between GitOps desired state and live GKE."""

  cluster: str
  namespace: str
  deployment: str
  field: str
  desired_value: str
  live_value: str
  severity: str


@dataclasses.dataclass(frozen=True)
class FinOpsRecommendation:
  """Rightsizing recommendation for an over-provisioned GKE Deployment."""

  cluster: str
  namespace: str
  deployment: str
  current_cpu_millicores: int
  recommended_cpu_millicores: int
  current_memory_mib: int
  recommended_memory_mib: int
  estimated_cpu_savings_pct: float
  estimated_memory_savings_pct: float


@dataclasses.dataclass(frozen=True)
class CveFinding:
  """Container vulnerability prioritized by reachability and workload tier."""

  cve_id: str
  deployment: str
  namespace: str
  tier: ServiceTier
  cvss_score: float
  internet_exposed: bool
  fix_available: bool
  priority_score: float


@dataclasses.dataclass(frozen=True)
class PolicyDecision:
  """Result of evaluating a proposed Day-2 action against safety guardrails."""

  allowed: bool
  requires_human_approval: bool
  reason: str
  violated_rules: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True)
class RecommendationDecision:
  """Decision routing a recommendation to dry_run, notification, or execute."""

  disposition: RecommendationDisposition
  policy_decision: PolicyDecision
  reason: str


@dataclasses.dataclass(frozen=True)
class AuditRecord:
  """Immutable audit entry recorded for every governed tool or console op."""

  timestamp_utc: str
  agent_name: str
  tool_name: str
  autonomy_level: AutonomyLevel
  allowed: bool
  summary: str
