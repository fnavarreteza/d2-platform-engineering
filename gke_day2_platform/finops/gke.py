"""FinOps Foundation evaluator for Google Kubernetes Engine (GKE) workloads."""

from __future__ import annotations

from collections.abc import Mapping

from gke_day2_platform import models
from gke_day2_platform.finops import common


def evaluate(
    snapshot: models.CloudResourceSnapshot,
    metrics: Mapping[str, object] | None = None,
) -> tuple[models.FinOpsAssessment, ...]:
  """Evaluates a GKE Deployment snapshot against FinOps Foundation guidance."""
  del metrics
  findings: list[models.FinOpsAssessment] = []
  rightsize = common.build_rightsizing_assessment(
      snapshot,
      rule_id='FINOPS-GKE-001',
      recommendation=(
          f'Update CPU/memory requests on GKE Deployment {snapshot.name} to '
          '1.25x P95 via GitOps (and enable VPA in recommendation mode to '
          'prevent future slack).'
      ),
      extra_patch_lines=('strategy: update_container_requests_to_1_25x_p95',),
  )
  if rightsize is not None:
    findings.append(rightsize)

  cpu_ratio, _ = common.utilization_ratios(snapshot)
  if snapshot.capacity_units >= 4 and 0.0 < cpu_ratio < 0.35:
    target_min = max(2, snapshot.capacity_units // 2)
    cur_cpu = snapshot.cpu_provisioned_millicores * snapshot.capacity_units
    cur_mem = snapshot.memory_provisioned_mib * snapshot.capacity_units
    cur_cost = common.snapshot_monthly_cost_usd(snapshot)
    findings.append(
        models.FinOpsAssessment(
            rule_id='FINOPS-GKE-002',
            framework_domain=common.DOMAIN_OPTIMIZE,
            framework_capability=common.CAPABILITY_WORKLOAD_OPT,
            project_id=snapshot.project_id,
            resource_type=snapshot.resource_type,
            location=snapshot.location,
            resource_name=snapshot.name,
            tier=snapshot.tier,
            severity='medium',
            current_monthly_est_usd=cur_cost,
            estimated_monthly_savings_usd=round(cur_cost * 0.25, 2),
            current_cpu_millicores=cur_cpu,
            recommended_cpu_millicores=cur_cpu,
            current_memory_mib=cur_mem,
            recommended_memory_mib=cur_mem,
            estimated_cpu_savings_pct=0.0,
            estimated_memory_savings_pct=0.0,
            summary=(
                f'[gke/Workload Optimization] {snapshot.name} holds '
                f'{snapshot.capacity_units} replicas at {round(cpu_ratio * 100)}% '
                'CPU P95; tune HPA minReplicas.'
            ),
            recommendation=(
                f'Attach or tighten HorizontalPodAutoscaler on {snapshot.name} '
                f'(minReplicas: {target_min}, maxReplicas: {snapshot.capacity_units}, '
                'targetCPUUtilizationPercentage: 70) so off-peak replicas scale in.'
            ),
            remediation_action='propose_gitops_pr',
            remediation_patch_yaml=(
                f'deployment: {snapshot.name}\n'
                'hpa:\n'
                f'  minReplicas: {target_min}\n'
                f'  maxReplicas: {snapshot.capacity_units}\n'
                '  targetCPUUtilizationPercentage: 70'
            ),
            confidence=0.86,
        )
    )

  cud = common.build_cud_assessment(
      snapshot,
      rule_id='FINOPS-GKE-003',
      discount_pct=25.0,
      commitment_label='1-year GKE/Compute Flexible CUD',
  )
  if cud is not None:
    findings.append(cud)

  spot = common.build_spot_assessment(
      snapshot,
      rule_id='FINOPS-GKE-004',
      discount_pct=45.0,
      recommendation=(
          f'Schedule stateless/interruptible {snapshot.tier.value} workload '
          f'{snapshot.name} onto GKE Spot VMs (or Autopilot Spot pods) with a '
          'PodDisruptionBudget and graceful termination handler.'
      ),
      patch_yaml=(
          f'deployment: {snapshot.name}\n'
          'nodeSelector:\n'
          '  cloud.google.com/gke-spot: "true"'
      ),
  )
  if spot is not None:
    findings.append(spot)

  alloc = common.build_allocation_assessment(snapshot, 'FINOPS-GKE-ALLOC')
  if alloc is not None:
    findings.append(alloc)

  return tuple(findings)
