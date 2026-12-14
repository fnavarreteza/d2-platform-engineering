"""FinOps Foundation evaluator for Cloud Run services."""

from __future__ import annotations

from collections.abc import Mapping

from gke_day2_platform import models
from gke_day2_platform.finops import common


def evaluate(
    snapshot: models.CloudResourceSnapshot,
    metrics: Mapping[str, object] | None = None,
) -> tuple[models.FinOpsAssessment, ...]:
  """Evaluates a Cloud Run service snapshot against FinOps Foundation guidance."""
  del metrics
  cfg = dict(snapshot.config)
  findings: list[models.FinOpsAssessment] = []

  rightsize = common.build_rightsizing_assessment(
      snapshot,
      rule_id='FINOPS-RUN-001',
      recommendation=(
          f'Rightsize container CPU and memory limits on Cloud Run service '
          f'{snapshot.name} to 1.25x P95 demand via declarative Terraform/YAML '
          'and verify request concurrency headroom.'
      ),
      extra_patch_lines=('strategy: update_cloud_run_container_limits',),
  )
  if rightsize is not None:
    findings.append(rightsize)

  cpu_ratio, _ = common.utilization_ratios(snapshot)
  cur_cpu = snapshot.cpu_provisioned_millicores * max(0, snapshot.capacity_units)
  cur_mem = snapshot.memory_provisioned_mib * max(0, snapshot.capacity_units)
  cur_cost = common.snapshot_monthly_cost_usd(snapshot)

  try:
    min_instances = int(cfg.get('min_instances', '0') or '0')
  except ValueError:
    min_instances = 0

  if min_instances >= 2 and 0.0 < cpu_ratio < 0.35:
    target_min = 1 if snapshot.tier == models.ServiceTier.TIER_0 else 0
    min_savings = round(cur_cost * 0.30, 2)
    findings.append(
        models.FinOpsAssessment(
            rule_id='FINOPS-RUN-002',
            framework_domain=common.DOMAIN_OPTIMIZE,
            framework_capability=common.CAPABILITY_WORKLOAD_OPT,
            project_id=snapshot.project_id,
            resource_type=snapshot.resource_type,
            location=snapshot.location,
            resource_name=snapshot.name,
            tier=snapshot.tier,
            severity='medium',
            current_monthly_est_usd=cur_cost,
            estimated_monthly_savings_usd=min_savings,
            current_cpu_millicores=cur_cpu,
            recommended_cpu_millicores=cur_cpu,
            current_memory_mib=cur_mem,
            recommended_memory_mib=cur_mem,
            estimated_cpu_savings_pct=0.0,
            estimated_memory_savings_pct=0.0,
            summary=(
                f'[cloud_run/Workload Optimization] Service {snapshot.name} '
                f'holds min_instances={min_instances} at '
                f'{round(cpu_ratio * 100)}% CPU P95 (est. ${min_savings:.2f}/mo).'
            ),
            recommendation=(
                f'Reduce template.scaling.min_instance_count on '
                f'{snapshot.name} from {min_instances} to {target_min} to avoid '
                'paying for idle warm instances outside traffic bursts.'
            ),
            remediation_action='propose_gitops_pr',
            remediation_patch_yaml=(
                f'resource: google_cloud_run_v2_service.{snapshot.name}\n'
                'template:\n'
                '  scaling:\n'
                f'    min_instance_count: {target_min}'
            ),
            confidence=0.88,
        )
    )

  if cfg.get('cpu_always_allocated', '').lower() == 'true' and cpu_ratio < 0.35:
    throttle_savings = round(cur_cost * 0.35, 2)
    findings.append(
        models.FinOpsAssessment(
            rule_id='FINOPS-RUN-003',
            framework_domain=common.DOMAIN_OPTIMIZE,
            framework_capability=common.CAPABILITY_ARCHITECTING,
            project_id=snapshot.project_id,
            resource_type=snapshot.resource_type,
            location=snapshot.location,
            resource_name=snapshot.name,
            tier=snapshot.tier,
            severity='medium',
            current_monthly_est_usd=cur_cost,
            estimated_monthly_savings_usd=throttle_savings,
            current_cpu_millicores=cur_cpu,
            recommended_cpu_millicores=cur_cpu,
            current_memory_mib=cur_mem,
            recommended_memory_mib=cur_mem,
            estimated_cpu_savings_pct=0.0,
            estimated_memory_savings_pct=0.0,
            summary=(
                f'[cloud_run/Architecting] Switch {snapshot.name} from '
                'instance-based CPU billing to request-based CPU throttling '
                f'(est. ${throttle_savings:.2f}/mo).'
            ),
            recommendation=(
                f'{snapshot.name} uses cpu_always_allocated=true while P95 CPU '
                'is low. If no background threads run outside requests, enable '
                'cpu_idle=true so billing tracks active request execution.'
            ),
            remediation_action='propose_gitops_pr',
            remediation_patch_yaml=(
                f'resource: google_cloud_run_v2_service.{snapshot.name}\n'
                'template:\n'
                '  containers:\n'
                '    - resources:\n'
                '        cpu_idle: true'
            ),
            confidence=0.86,
        )
    )

  cud = common.build_cud_assessment(
      snapshot,
      rule_id='FINOPS-RUN-004',
      discount_pct=17.0,
      commitment_label='1-year Cloud Run Spend-Based CUD',
  )
  if cud is not None:
    findings.append(cud)

  alloc = common.build_allocation_assessment(snapshot, 'FINOPS-RUN-ALLOC')
  if alloc is not None:
    findings.append(alloc)

  return tuple(findings)
