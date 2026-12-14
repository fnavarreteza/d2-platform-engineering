"""Shared helpers aligned with the FinOps Foundation Framework."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import immutabledict

from gke_day2_platform import models

# Canonical FinOps Foundation Framework domains and capabilities.
DOMAIN_UNDERSTAND = 'Understand Usage & Cost'
DOMAIN_OPTIMIZE = 'Optimize Usage & Cost'

CAPABILITY_ALLOCATION = 'Allocation'
CAPABILITY_WORKLOAD_OPT = 'Workload Optimization'
CAPABILITY_RATE_OPT = 'Rate Optimization'
CAPABILITY_ARCHITECTING = 'Architecting & Workload Placement'
CAPABILITY_SUSTAINABILITY = 'Sustainability'

SAFETY_HEADROOM = 1.25
MIN_SAVINGS_PCT = 15.0
STEADY_UTILIZATION_RATIO = 0.60
PRICING_BASIS = 'reference_list_estimate_usd'

REQUIRED_ALLOCATION_LABELS: tuple[str, ...] = ('cost-center', 'owner', 'env')

# Reference on-demand monthly USD rates per vCPU and per GiB RAM for ranking
# relative savings when a live Cloud Billing export is not attached.
_REFERENCE_MONTHLY_RATES = immutabledict.immutabledict({
    models.ResourceType.GKE: (24.0, 3.2),
    models.ResourceType.CLOUD_RUN: (46.0, 5.0),
    models.ResourceType.CLOUD_SQL: (30.0, 5.1),
    models.ResourceType.GCE: (22.0, 3.0),
    models.ResourceType.DATAPROC: (29.0, 3.8),
    models.ResourceType.VERTEX_AI: (35.0, 4.7),
})

_SEVERITY_RANK = immutabledict.immutabledict({
    'high': 3,
    'medium': 2,
    'low': 1,
})

_LEGACY_MACHINE_PREFIXES = ('n1-', 'f1-', 'g1-')


def compute_rightsizing_totals(
    *,
    units: int,
    cpu_req: int,
    cpu_p95: int,
    mem_req: int,
    mem_p95: int,
) -> tuple[int, int, int, int, float, float] | None:
  """Computes total provisioned vs. 1.25x P95 CPU/memory when savings >= 15%."""
  if units <= 0 or cpu_req <= 0 or mem_req <= 0:
    return None
  target_cpu = max(100, int(cpu_p95 * SAFETY_HEADROOM))
  target_mem = max(128, int(mem_p95 * SAFETY_HEADROOM))
  cpu_savings = (cpu_req - target_cpu) / float(cpu_req) * 100.0
  mem_savings = (mem_req - target_mem) / float(mem_req) * 100.0
  if cpu_savings < MIN_SAVINGS_PCT and mem_savings < MIN_SAVINGS_PCT:
    return None
  return (
      cpu_req * units,
      target_cpu * units,
      mem_req * units,
      target_mem * units,
      round(max(0.0, cpu_savings), 1),
      round(max(0.0, mem_savings), 1),
  )


def utilization_ratios(
    snapshot: models.CloudResourceSnapshot,
) -> tuple[float, float]:
  """Returns (cpu_p95_ratio, memory_p95_ratio) in [0.0, inf)."""
  cpu_ratio = (
      snapshot.cpu_p95_millicores / float(snapshot.cpu_provisioned_millicores)
      if snapshot.cpu_provisioned_millicores > 0
      else 0.0
  )
  mem_ratio = (
      snapshot.memory_p95_mib / float(snapshot.memory_provisioned_mib)
      if snapshot.memory_provisioned_mib > 0
      else 0.0
  )
  return cpu_ratio, mem_ratio


def estimate_monthly_reference_cost_usd(
    resource_type: models.ResourceType,
    total_cpu_millicores: int,
    total_memory_mib: int,
) -> float:
  """Estimates reference monthly compute cost in USD (not invoice actuals)."""
  cpu_rate, gib_rate = _REFERENCE_MONTHLY_RATES[resource_type]
  vcpus = max(0, total_cpu_millicores) / 1000.0
  gib = max(0, total_memory_mib) / 1024.0
  return round(vcpus * cpu_rate + gib * gib_rate, 2)


def snapshot_monthly_cost_usd(snapshot: models.CloudResourceSnapshot) -> float:
  """Returns estimated monthly compute cost for the full snapshot capacity."""
  return estimate_monthly_reference_cost_usd(
      snapshot.resource_type,
      snapshot.cpu_provisioned_millicores * max(0, snapshot.capacity_units),
      snapshot.memory_provisioned_mib * max(0, snapshot.capacity_units),
  )


def missing_allocation_labels(
    snapshot: models.CloudResourceSnapshot,
) -> tuple[str, ...]:
  """Lists required FinOps cost-allocation labels absent or blank on asset."""
  labels = {k.strip().lower(): v.strip() for k, v in snapshot.labels}
  return tuple(k for k in REQUIRED_ALLOCATION_LABELS if not labels.get(k))


def is_legacy_machine_type(machine_type: str) -> bool:
  """Returns True when a GCP machine family is previous-generation."""
  lowered = machine_type.strip().lower()
  return any(lowered.startswith(prefix) for prefix in _LEGACY_MACHINE_PREFIXES)


def build_allocation_assessment(
    snapshot: models.CloudResourceSnapshot, rule_id: str
) -> models.FinOpsAssessment | None:
  """Emits a FinOps Allocation finding when showback/chargeback labels lack."""
  missing = missing_allocation_labels(snapshot)
  if not missing:
    return None
  current_cost = snapshot_monthly_cost_usd(snapshot)
  cur_cpu = snapshot.cpu_provisioned_millicores * max(0, snapshot.capacity_units)
  cur_mem = snapshot.memory_provisioned_mib * max(0, snapshot.capacity_units)
  missing_csv = ', '.join(missing)
  patch_lines = [
      f'project_id: {snapshot.project_id}',
      f'resource_type: {snapshot.resource_type.value}',
      f'resource_name: {snapshot.name}',
      'labels:',
      *(f'  {label}: "<assign-{label}>"' for label in missing),
  ]
  return models.FinOpsAssessment(
      rule_id=rule_id,
      framework_domain=DOMAIN_UNDERSTAND,
      framework_capability=CAPABILITY_ALLOCATION,
      project_id=snapshot.project_id,
      resource_type=snapshot.resource_type,
      location=snapshot.location,
      resource_name=snapshot.name,
      tier=snapshot.tier,
      severity='low',
      current_monthly_est_usd=current_cost,
      estimated_monthly_savings_usd=0.0,
      current_cpu_millicores=cur_cpu,
      recommended_cpu_millicores=cur_cpu,
      current_memory_mib=cur_mem,
      recommended_memory_mib=cur_mem,
      estimated_cpu_savings_pct=0.0,
      estimated_memory_savings_pct=0.0,
      summary=(
          f'[{snapshot.resource_type.value}/Allocation] {snapshot.name} is '
          f'missing mandatory FinOps labels: {missing_csv}.'
      ),
      recommendation=(
          f'Add {missing_csv} labels on {snapshot.name} via IaC to enable '
          'accurate FinOps Foundation showback, chargeback, and unit economics.'
      ),
      remediation_action='propose_gitops_pr',
      remediation_patch_yaml='\n'.join(patch_lines),
      confidence=0.80,
  )


def build_rightsizing_assessment(
    snapshot: models.CloudResourceSnapshot,
    *,
    rule_id: str,
    recommendation: str,
    extra_patch_lines: Sequence[str] = (),
) -> models.FinOpsAssessment | None:
  """Emits a Workload Optimization rightsizing record using 1.25x P95."""
  computed = compute_rightsizing_totals(
      units=snapshot.capacity_units,
      cpu_req=snapshot.cpu_provisioned_millicores,
      cpu_p95=snapshot.cpu_p95_millicores,
      mem_req=snapshot.memory_provisioned_mib,
      mem_p95=snapshot.memory_p95_mib,
  )
  if computed is None:
    return None
  cur_cpu, rec_cpu, cur_mem, rec_mem, cpu_pct, mem_pct = computed
  current_cost = estimate_monthly_reference_cost_usd(
      snapshot.resource_type, cur_cpu, cur_mem
  )
  target_cost = estimate_monthly_reference_cost_usd(
      snapshot.resource_type, rec_cpu, rec_mem
  )
  savings = round(max(0.0, current_cost - target_cost), 2)
  severity = 'high' if max(cpu_pct, mem_pct) >= 50.0 else 'medium'
  patch_lines = [
      f'project_id: {snapshot.project_id}',
      f'resource_type: {snapshot.resource_type.value}',
      f'resource_name: {snapshot.name}',
      f'recommended_total_cpu_millicores: {rec_cpu}',
      f'recommended_total_memory_mib: {rec_mem}',
      *extra_patch_lines,
  ]
  return models.FinOpsAssessment(
      rule_id=rule_id,
      framework_domain=DOMAIN_OPTIMIZE,
      framework_capability=CAPABILITY_WORKLOAD_OPT,
      project_id=snapshot.project_id,
      resource_type=snapshot.resource_type,
      location=snapshot.location,
      resource_name=snapshot.name,
      tier=snapshot.tier,
      severity=severity,
      current_monthly_est_usd=current_cost,
      estimated_monthly_savings_usd=savings,
      current_cpu_millicores=cur_cpu,
      recommended_cpu_millicores=rec_cpu,
      current_memory_mib=cur_mem,
      recommended_memory_mib=rec_mem,
      estimated_cpu_savings_pct=cpu_pct,
      estimated_memory_savings_pct=mem_pct,
      summary=(
          f'[{snapshot.resource_type.value}/Workload Optimization] Rightsize '
          f'{snapshot.name} (save {cpu_pct}% CPU, {mem_pct}% memory; '
          f'est. ${savings:.2f}/mo).'
      ),
      recommendation=recommendation,
      remediation_action='propose_gitops_pr',
      remediation_patch_yaml='\n'.join(patch_lines),
      confidence=0.92,
  )


def build_cud_assessment(
    snapshot: models.CloudResourceSnapshot,
    *,
    rule_id: str,
    discount_pct: float,
    commitment_label: str,
) -> models.FinOpsAssessment | None:
  """Flags steady-state tier-0/tier-1 production assets for CUD review."""
  if snapshot.tier not in (models.ServiceTier.TIER_0, models.ServiceTier.TIER_1):
    return None
  cpu_ratio, mem_ratio = utilization_ratios(snapshot)
  if max(cpu_ratio, mem_ratio) < STEADY_UTILIZATION_RATIO:
    return None
  current_cost = snapshot_monthly_cost_usd(snapshot)
  if current_cost <= 0.0:
    return None
  savings = round(current_cost * (discount_pct / 100.0), 2)
  cur_cpu = snapshot.cpu_provisioned_millicores * snapshot.capacity_units
  cur_mem = snapshot.memory_provisioned_mib * snapshot.capacity_units
  return models.FinOpsAssessment(
      rule_id=rule_id,
      framework_domain=DOMAIN_OPTIMIZE,
      framework_capability=CAPABILITY_RATE_OPT,
      project_id=snapshot.project_id,
      resource_type=snapshot.resource_type,
      location=snapshot.location,
      resource_name=snapshot.name,
      tier=snapshot.tier,
      severity='medium',
      current_monthly_est_usd=current_cost,
      estimated_monthly_savings_usd=savings,
      current_cpu_millicores=cur_cpu,
      recommended_cpu_millicores=cur_cpu,
      current_memory_mib=cur_mem,
      recommended_memory_mib=cur_mem,
      estimated_cpu_savings_pct=0.0,
      estimated_memory_savings_pct=0.0,
      summary=(
          f'[{snapshot.resource_type.value}/Rate Optimization] Evaluate '
          f'{commitment_label} for steady {snapshot.tier.value} asset '
          f'{snapshot.name} (est. ${savings:.2f}/mo at {discount_pct:.0f}% off).'
      ),
      recommendation=(
          f'{snapshot.name} runs steadily at {round(max(cpu_ratio, mem_ratio) * 100)}% '
          f'peak P95 utilization. Coordinate with Finance/Procurement to cover '
          f'baseline spend under a {commitment_label} (requires human approval).'
      ),
      remediation_action='publish_admin_report',
      remediation_patch_yaml=(
          f'project_id: {snapshot.project_id}\n'
          f'resource_type: {snapshot.resource_type.value}\n'
          f'resource_name: {snapshot.name}\n'
          f'commitment_option: {commitment_label}\n'
          f'estimated_monthly_savings_usd: {savings:.2f}'
      ),
      confidence=0.75,
  )


def build_spot_assessment(
    snapshot: models.CloudResourceSnapshot,
    *,
    rule_id: str,
    discount_pct: float,
    recommendation: str,
    patch_yaml: str,
) -> models.FinOpsAssessment | None:
  """Suggests Spot/Preemptible pricing for fault-tolerant tier-2/non-prod."""
  if snapshot.tier not in (
      models.ServiceTier.TIER_2,
      models.ServiceTier.NON_PROD,
  ):
    return None
  current_cost = snapshot_monthly_cost_usd(snapshot)
  if current_cost <= 0.0:
    return None
  savings = round(current_cost * (discount_pct / 100.0), 2)
  cur_cpu = snapshot.cpu_provisioned_millicores * snapshot.capacity_units
  cur_mem = snapshot.memory_provisioned_mib * snapshot.capacity_units
  return models.FinOpsAssessment(
      rule_id=rule_id,
      framework_domain=DOMAIN_OPTIMIZE,
      framework_capability=CAPABILITY_RATE_OPT,
      project_id=snapshot.project_id,
      resource_type=snapshot.resource_type,
      location=snapshot.location,
      resource_name=snapshot.name,
      tier=snapshot.tier,
      severity='medium',
      current_monthly_est_usd=current_cost,
      estimated_monthly_savings_usd=savings,
      current_cpu_millicores=cur_cpu,
      recommended_cpu_millicores=cur_cpu,
      current_memory_mib=cur_mem,
      recommended_memory_mib=cur_mem,
      estimated_cpu_savings_pct=0.0,
      estimated_memory_savings_pct=0.0,
      summary=(
          f'[{snapshot.resource_type.value}/Rate Optimization] Shift eligible '
          f'{snapshot.tier.value} capacity on {snapshot.name} to Spot '
          f'(est. ${savings:.2f}/mo reference savings).'
      ),
      recommendation=recommendation,
      remediation_action='propose_gitops_pr',
      remediation_patch_yaml=patch_yaml,
      confidence=0.78,
  )


def sort_assessments(
    assessments: Sequence[models.FinOpsAssessment],
) -> tuple[models.FinOpsAssessment, ...]:
  """Orders assessments descending by estimated monthly savings then severity."""
  return tuple(
      sorted(
          assessments,
          key=lambda a: (
              a.estimated_monthly_savings_usd,
              _SEVERITY_RANK.get(a.severity, 0),
              a.rule_id,
          ),
          reverse=True,
      )
  )


def summarize_assessments(
    snapshots: Sequence[models.CloudResourceSnapshot],
    assessments: Sequence[models.FinOpsAssessment],
) -> tuple[
    float,
    float,
    float,
    dict[str, dict[str, float | int]],
    dict[str, int],
    dict[str, int],
]:
  """Aggregates estimated cost, savings, label compliance, and framework counts."""
  total_cost = round(sum(snapshot_monthly_cost_usd(s) for s in snapshots), 2)
  # Cap per-resource combined savings estimate at the resource's monthly cost so
  # overlapping rightsizing + Spot levers never overstate total savings > 100%.
  cost_by_resource = {
      (s.project_id, s.resource_type.value, s.name): snapshot_monthly_cost_usd(s)
      for s in snapshots
  }
  raw_savings_by_resource: dict[tuple[str, str, str], float] = {}
  by_service: dict[str, dict[str, float | int]] = {}
  by_domain: dict[str, int] = {
      DOMAIN_UNDERSTAND: 0,
      DOMAIN_OPTIMIZE: 0,
  }
  by_capability: dict[str, int] = {}

  for snap in snapshots:
    bucket = by_service.setdefault(
        snap.resource_type.value,
        {
            'resource_count': 0,
            'assessment_count': 0,
            'estimated_monthly_cost_usd': 0.0,
            'estimated_monthly_savings_usd': 0.0,
        },
    )
    bucket['resource_count'] = int(bucket['resource_count']) + 1
    bucket['estimated_monthly_cost_usd'] = round(
        float(bucket['estimated_monthly_cost_usd'])
        + snapshot_monthly_cost_usd(snap),
        2,
    )

  for item in assessments:
    key = (item.project_id, item.resource_type.value, item.resource_name)
    raw_savings_by_resource[key] = (
        raw_savings_by_resource.get(key, 0.0)
        + item.estimated_monthly_savings_usd
    )
    by_domain[item.framework_domain] = (
        by_domain.get(item.framework_domain, 0) + 1
    )
    by_capability[item.framework_capability] = (
        by_capability.get(item.framework_capability, 0) + 1
    )
    bucket = by_service.setdefault(
        item.resource_type.value,
        {
            'resource_count': 0,
            'assessment_count': 0,
            'estimated_monthly_cost_usd': 0.0,
            'estimated_monthly_savings_usd': 0.0,
        },
    )
    bucket['assessment_count'] = int(bucket['assessment_count']) + 1

  total_savings = 0.0
  for key, raw_val in raw_savings_by_resource.items():
    capped = round(min(raw_val, cost_by_resource.get(key, raw_val)), 2)
    total_savings += capped
    svc = key[1]
    by_service[svc]['estimated_monthly_savings_usd'] = round(
        float(by_service[svc]['estimated_monthly_savings_usd']) + capped, 2
    )

  compliant = sum(1 for s in snapshots if not missing_allocation_labels(s))
  compliance_pct = (
      round((compliant / float(len(snapshots))) * 100.0, 1)
      if snapshots
      else 100.0
  )
  return (
      total_cost,
      round(total_savings, 2),
      compliance_pct,
      by_service,
      by_domain,
      by_capability,
  )


def metric_float(metrics: Mapping[str, object] | None, key: str) -> float | None:
  """Safely extracts a numeric metric field when present."""
  if not metrics or key not in metrics:
    return None
  value = metrics[key]
  if isinstance(value, bool) or not isinstance(value, (int, float)):
    return None
  return float(value)
