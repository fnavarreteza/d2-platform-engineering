"""Typed domain models for the GKE Day-2 agentic engineering platform."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import dataclasses
import enum
from typing import TypedDict

DEFAULT_PROJECT_ID = 'example-platform-pilot'


class RawCveInput(TypedDict):
  """Input CVE record returned by a container vulnerability scanner."""

  project_id: str
  cve_id: str
  cluster: str
  namespace: str
  deployment: str
  tier: str
  cvss_score: float
  internet_exposed: bool
  fix_available: bool


class DeploymentListReport(TypedDict):
  """JSON-serializable report of live GKE Deployments."""

  cluster: str
  namespace: str
  count: int
  deployments: Sequence[Mapping[str, object]]


class DriftReport(TypedDict):
  """JSON-serializable configuration drift report."""

  cluster: str
  namespace: str
  drift_count: int
  findings: Sequence[Mapping[str, object]]


class FinOpsReport(TypedDict):
  """JSON-serializable GKE FinOps rightsizing report."""

  cluster: str
  namespace: str
  recommendation_count: int
  recommendations: Sequence[Mapping[str, object]]


class CveReport(TypedDict):
  """JSON-serializable prioritized CVE report."""

  cluster: str
  namespace: str
  cve_count: int
  cves: Sequence[Mapping[str, object]]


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


class AdminReportDict(TypedDict):
  """Structured report targeted to a GCP project's Essential Contacts."""

  report_id: str
  timestamp_utc: str
  project_id: str
  recommendation_id: str
  action_type: str
  service_tier: str
  disposition: str
  delivery_status: str
  reason: str
  summary: str
  recommended_patch_yaml: str
  contact_categories: tuple[str, ...]
  recipients: tuple[str, ...]
  requires_human_approval: bool
  violated_rules: tuple[str, ...]


class RecommendationDispatchDict(TypedDict, total=False):
  """Outcome of routing an evaluated Day-2 recommendation."""

  recommendation_id: str
  project_id: str
  disposition: str
  executed: bool
  notified: bool
  reason: str
  requires_human_approval: bool
  execution_result: PrProposalDict
  admin_report: AdminReportDict


class AutonomyLevel(enum.IntEnum):
  """Bounded autonomy tiers controlling what agents may execute.

  Attributes:
    L0_OBSERVER: Read-only inventory, telemetry correlation, and triage.
    L1_PR_COPILOT: Propose validated GitOps Pull Requests; human merge required.
    L2_ASSISTED: Execute bounded reversible actions after explicit approval.
    L3_BOUNDED: Policy-approved low-risk remediation with blast-radius caps.
  """

  L0_OBSERVER = 0
  L1_PR_COPILOT = 1
  L2_ASSISTED = 2
  L3_BOUNDED = 3


class ExecutionMode(str, enum.Enum):
  """Operating modes controlling simulation, reporting, and execution.

  Attributes:
    DRY_RUN: Simulate checks and resolve contacts; never mutate or send reports.
    NOTIFICATION_ONLY: Never mutate or open PRs; deliver reports to contacts.
    AUTOMATIC: Execute when PolicyGate, confidence, and tier allow; otherwise
      downgrade to notification_only and deliver a report.
  """

  DRY_RUN = 'dry_run'
  NOTIFICATION_ONLY = 'notification_only'
  AUTOMATIC = 'automatic'


class RecommendationDisposition(str, enum.Enum):
  """Final routing outcome for an evaluated Day-2 recommendation."""

  DRY_RUN = 'dry_run'
  NOTIFICATION_ONLY = 'notification_only'
  EXECUTE = 'execute'


class ServiceTier(str, enum.Enum):
  """Business criticality tier of a GKE workload."""

  TIER_0 = 'tier-0'
  TIER_1 = 'tier-1'
  TIER_2 = 'tier-2'
  NON_PROD = 'non-prod'


class UserRole(str, enum.Enum):
  """Role-based access tier for the Day-2 management web console."""

  VIEWER = 'viewer'
  OPERATOR = 'operator'
  ADMIN = 'admin'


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
  """Mutable runtime governance configuration exposed via setup API and UI."""

  autonomy_level: AutonomyLevel
  execution_mode: ExecutionMode
  max_blast_radius_ratio: float
  min_confidence: float
  default_project_id: str
  contacts_mode: str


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
  """Execution record for a manually or externally triggered Day-2 workflow."""

  run_id: str
  project_id: str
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
  cluster_name: str
  namespace: str
  deployment: str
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
  cluster_name: str
  namespace: str
  deployment: str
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
