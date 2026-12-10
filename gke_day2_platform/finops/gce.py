"""FinOps Foundation evaluator for Compute Engine (GCE) VM instances."""

from __future__ import annotations

from collections.abc import Mapping

from gke_day2_platform import models
from gke_day2_platform.finops import common


def evaluate(
    snapshot: models.CloudResourceSnapshot,
    metrics: Mapping[str, object] | None = None,
) -> tuple[models.FinOpsAssessment, ...]:
  """Evaluates a GCE VM snapshot against FinOps Foundation guidance."""
  del metrics
  cfg = dict(snapshot.config)
  findings: list[models.FinOpsAssessment] = []
  cpu_ratio, mem_ratio = common.utilization_ratios(snapshot)
  cur_cpu = snapshot.cpu_provisioned_millicores * max(0, snapshot.capacity_units)
  cur_mem = snapshot.memory_provisioned_mib * max(0, snapshot.capacity_units)
  cur_cost = common.snapshot_monthly_cost_usd(snapshot)

  if (
      snapshot.cpu_provisioned_millicores > 0
      and cpu_ratio < 0.10
      and mem_ratio < 0.15
      and snapshot.tier != models.ServiceTier.TIER_0
  ):
    findings.append(
        models.FinOpsAssessment(
            rule_id='FINOPS-GCE-001',
            framework_domain=common.DOMAIN_OPTIMIZE,
            framework_capability=common.CAPABILITY_SUSTAINABILITY,
            project_id=snapshot.project_id,
            resource_type=snapshot.resource_type,
            location=snapshot.location,
            resource_name=snapshot.name,
            tier=snapshot.tier,
            severity='high',
            current_monthly_est_usd=cur_cost,
            estimated_monthly_savings_usd=cur_cost,
            current_cpu_millicores=cur_cpu,
            recommended_cpu_millicores=0,
            current_memory_mib=cur_mem,
            recommended_memory_mib=0,
            estimated_cpu_savings_pct=100.0,
            estimated_memory_savings_pct=100.0,
            summary=(
                f'[gce/Sustainability] VM {snapshot.name} appears idle '
                f'({round(cpu_ratio * 100)}% CPU, {round(mem_ratio * 100)}% '
                f'RAM P95); snapshot and stop/reclaim (est. ${cur_cost:.2f}/mo).'
            ),
            recommendation=(
                f'Verify with the project owner, take a boot-disk snapshot of '
                f'{snapshot.name}, and stop or terminate the idle instance to '
                'eliminate compute waste and unnecessary carbon footprint.'
            ),
            remediation_action='cleanup_unattached_resource',
            remediation_patch_yaml=(
                f'project_id: {snapshot.project_id}\n'
                f'resource: google_compute_instance.{snapshot.name}\n'
                'action: snapshot_and_stop_idle_vm'
            ),
            confidence=0.82,
        )
    )
  else:
    rightsize = common.build_rightsizing_assessment(
        snapshot,
        rule_id='FINOPS-GCE-002',
        recommendation=(
            f'Resize GCE VM {snapshot.name} to match 1.25x P95 CPU and memory '
            'utilization using a current-generation E2/N2D/C3 machine shape.'
        ),
        extra_patch_lines=(
            f'current_machine_type: {cfg.get("machine_type", "unknown")}',
        ),
    )
    if rightsize is not None:
      findings.append(rightsize)

  machine_type = cfg.get('machine_type', '')
  if common.is_legacy_machine_type(machine_type):
    modernize_savings = round(cur_cost * 0.18, 2)
    findings.append(
        models.FinOpsAssessment(
            rule_id='FINOPS-GCE-003',
            framework_domain=common.DOMAIN_OPTIMIZE,
            framework_capability=common.CAPABILITY_ARCHITECTING,
            project_id=snapshot.project_id,
            resource_type=snapshot.resource_type,
            location=snapshot.location,
            resource_name=snapshot.name,
            tier=snapshot.tier,
            severity='medium',
            current_monthly_est_usd=cur_cost,
            estimated_monthly_savings_usd=modernize_savings,
            current_cpu_millicores=cur_cpu,
            recommended_cpu_millicores=cur_cpu,
            current_memory_mib=cur_mem,
            recommended_memory_mib=cur_mem,
            estimated_cpu_savings_pct=0.0,
            estimated_memory_savings_pct=0.0,
            summary=(
                f'[gce/Architecting] Modernize previous-generation '
                f'{machine_type} on {snapshot.name} (est. '
                f'${modernize_savings:.2f}/mo).'
            ),
            recommendation=(
                f'Migrate {snapshot.name} off legacy machine family '
                f'{machine_type} to E2, N2D, or C3 for better price/performance '
                'and hardware efficiency.'
            ),
            remediation_action='propose_gitops_pr',
            remediation_patch_yaml=(
                f'resource: google_compute_instance.{snapshot.name}\n'
                f'current_machine_type: {machine_type}\n'
                'recommended_family: e2_or_n2d'
            ),
            confidence=0.84,
        )
    )

  cud = common.build_cud_assessment(
      snapshot,
      rule_id='FINOPS-GCE-004',
      discount_pct=28.0,
      commitment_label='1-year Compute Engine Flexible/Resource CUD',
  )
  if cud is not None:
    findings.append(cud)

  spot = common.build_spot_assessment(
      snapshot,
      rule_id='FINOPS-GCE-005',
      discount_pct=60.0,
      recommendation=(
          f'Convert fault-tolerant {snapshot.tier.value} batch VM '
          f'{snapshot.name} to a Spot VM (provisioning_model: SPOT) with '
          'checkpointing or managed instance group recovery.'
      ),
      patch_yaml=(
          f'resource: google_compute_instance.{snapshot.name}\n'
          'scheduling:\n'
          '  provisioning_model: SPOT\n'
          '  automatic_restart: false'
      ),
  )
  if spot is not None:
    findings.append(spot)

  alloc = common.build_allocation_assessment(snapshot, 'FINOPS-GCE-ALLOC')
  if alloc is not None:
    findings.append(alloc)

  return tuple(findings)
