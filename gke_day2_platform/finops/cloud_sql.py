"""FinOps Foundation evaluator for Cloud SQL database instances."""

from __future__ import annotations

from collections.abc import Mapping

from gke_day2_platform import models
from gke_day2_platform.finops import common

_PUBLIC_IPV4_MONTHLY_EST_USD = 7.30


def evaluate(
    snapshot: models.CloudResourceSnapshot,
    metrics: Mapping[str, object] | None = None,
) -> tuple[models.FinOpsAssessment, ...]:
  """Evaluates a Cloud SQL instance against FinOps Foundation guidance."""
  del metrics
  cfg = dict(snapshot.config)
  findings: list[models.FinOpsAssessment] = []

  rightsize = common.build_rightsizing_assessment(
      snapshot,
      rule_id='FINOPS-SQL-001',
      recommendation=(
          f'Downsize Cloud SQL machine tier for {snapshot.name} during a '
          'planned maintenance window based on 1.25x P95 CPU and memory '
          'utilization, and validate read-replica sizing separately.'
      ),
      extra_patch_lines=(
          f'current_machine_tier: {cfg.get("machine_tier", "custom")}',
          'change_window: maintenance_window',
      ),
  )
  if rightsize is not None:
    findings.append(rightsize)

  cud = common.build_cud_assessment(
      snapshot,
      rule_id='FINOPS-SQL-002',
      discount_pct=25.0,
      commitment_label='1-year Cloud SQL CUD (or 52% for 3-year)',
  )
  if cud is not None:
    findings.append(cud)

  cur_cpu = snapshot.cpu_provisioned_millicores * max(0, snapshot.capacity_units)
  cur_mem = snapshot.memory_provisioned_mib * max(0, snapshot.capacity_units)
  cur_cost = common.snapshot_monthly_cost_usd(snapshot)

  if snapshot.tier == models.ServiceTier.NON_PROD:
    savings = round(cur_cost * 0.55, 2)
    findings.append(
        models.FinOpsAssessment(
            rule_id='FINOPS-SQL-003',
            framework_domain=common.DOMAIN_OPTIMIZE,
            framework_capability=common.CAPABILITY_WORKLOAD_OPT,
            project_id=snapshot.project_id,
            resource_type=snapshot.resource_type,
            location=snapshot.location,
            resource_name=snapshot.name,
            tier=snapshot.tier,
            severity='medium',
            current_monthly_est_usd=cur_cost,
            estimated_monthly_savings_usd=savings,
            current_cpu_millicores=cur_cpu,
            recommended_cpu_millicores=cur_cpu,
            current_memory_mib=cur_mem,
            recommended_memory_mib=cur_mem,
            estimated_cpu_savings_pct=0.0,
            estimated_memory_savings_pct=0.0,
            summary=(
                f'[cloud_sql/Workload Optimization] Schedule off-hours stop for '
                f'non-prod instance {snapshot.name} (est. ${savings:.2f}/mo).'
            ),
            recommendation=(
                f'Stop non-prod Cloud SQL instance {snapshot.name} outside '
                'business hours (activation_policy: NEVER) and use ZONAL '
                'availability unless failover testing requires REGIONAL HA.'
            ),
            remediation_action='propose_gitops_pr',
            remediation_patch_yaml=(
                f'resource: google_sql_database_instance.{snapshot.name}\n'
                'settings:\n'
                '  availability_type: ZONAL\n'
                '  off_hours_schedule: "stop_weekdays_20_to_07_utc"'
            ),
            confidence=0.88,
        )
    )

  if cfg.get('public_ip', '').lower() == 'true':
    findings.append(
        models.FinOpsAssessment(
            rule_id='FINOPS-SQL-004',
            framework_domain=common.DOMAIN_OPTIMIZE,
            framework_capability=common.CAPABILITY_ARCHITECTING,
            project_id=snapshot.project_id,
            resource_type=snapshot.resource_type,
            location=snapshot.location,
            resource_name=snapshot.name,
            tier=snapshot.tier,
            severity='low',
            current_monthly_est_usd=cur_cost,
            estimated_monthly_savings_usd=_PUBLIC_IPV4_MONTHLY_EST_USD,
            current_cpu_millicores=cur_cpu,
            recommended_cpu_millicores=cur_cpu,
            current_memory_mib=cur_mem,
            recommended_memory_mib=cur_mem,
            estimated_cpu_savings_pct=0.0,
            estimated_memory_savings_pct=0.0,
            summary=(
                f'[cloud_sql/Architecting] Remove public IPv4 assignment on '
                f'{snapshot.name} (est. ${_PUBLIC_IPV4_MONTHLY_EST_USD:.2f}/mo '
                'plus reduced exposure).'
            ),
            recommendation=(
                f'Migrate clients of {snapshot.name} to Private IP / PSC and '
                'disable ipv4_enabled to avoid external IPv4 address charges '
                'and satisfy security baseline POSTURE-SQL-001.'
            ),
            remediation_action='propose_gitops_pr',
            remediation_patch_yaml=(
                f'resource: google_sql_database_instance.{snapshot.name}\n'
                'settings:\n'
                '  ip_configuration:\n'
                '    ipv4_enabled: false'
            ),
            confidence=0.85,
        )
    )

  alloc = common.build_allocation_assessment(snapshot, 'FINOPS-SQL-ALLOC')
  if alloc is not None:
    findings.append(alloc)

  return tuple(findings)
