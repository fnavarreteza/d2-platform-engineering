"""FinOps Foundation evaluator for Cloud Dataproc clusters."""

from __future__ import annotations

from collections.abc import Mapping

from gke_day2_platform import models
from gke_day2_platform.finops import common


def evaluate(
    snapshot: models.CloudResourceSnapshot,
    metrics: Mapping[str, object] | None = None,
) -> tuple[models.FinOpsAssessment, ...]:
  """Evaluates a Dataproc cluster snapshot against FinOps Foundation guidance."""
  del metrics
  cfg = dict(snapshot.config)
  findings: list[models.FinOpsAssessment] = []

  rightsize = common.build_rightsizing_assessment(
      snapshot,
      rule_id='FINOPS-DP-001',
      recommendation=(
          f'Rightsize Dataproc worker nodes on {snapshot.name} using 1.25x P95 '
          'CPU/memory consumption or run smaller job-scoped profiles.'
      ),
      extra_patch_lines=(
          f'current_worker_machine_type: {cfg.get("worker_machine_type", "unknown")}',
      ),
  )
  if rightsize is not None:
    findings.append(rightsize)

  cur_cpu = snapshot.cpu_provisioned_millicores * max(0, snapshot.capacity_units)
  cur_mem = snapshot.memory_provisioned_mib * max(0, snapshot.capacity_units)
  cur_cost = common.snapshot_monthly_cost_usd(snapshot)

  if cfg.get('idle_delete_ttl', 'none').lower() in ('', 'none', '0s'):
    idle_savings = round(cur_cost * 0.45, 2)
    findings.append(
        models.FinOpsAssessment(
            rule_id='FINOPS-DP-002',
            framework_domain=common.DOMAIN_OPTIMIZE,
            framework_capability=common.CAPABILITY_ARCHITECTING,
            project_id=snapshot.project_id,
            resource_type=snapshot.resource_type,
            location=snapshot.location,
            resource_name=snapshot.name,
            tier=snapshot.tier,
            severity='high',
            current_monthly_est_usd=cur_cost,
            estimated_monthly_savings_usd=idle_savings,
            current_cpu_millicores=cur_cpu,
            recommended_cpu_millicores=cur_cpu,
            current_memory_mib=cur_mem,
            recommended_memory_mib=cur_mem,
            estimated_cpu_savings_pct=0.0,
            estimated_memory_savings_pct=0.0,
            summary=(
                f'[dataproc/Architecting] Cluster {snapshot.name} is '
                'long-lived with no idle_delete_ttl '
                f'(est. ${idle_savings:.2f}/mo if ephemeral).'
            ),
            recommendation=(
                f'Set lifecycle_config.idle_delete_ttl to 1800s on '
                f'{snapshot.name} and decouple storage to Cloud Storage '
                '(or migrate batch Spark jobs to Dataproc Serverless).'
            ),
            remediation_action='propose_gitops_pr',
            remediation_patch_yaml=(
                f'resource: google_dataproc_cluster.{snapshot.name}\n'
                'cluster_config:\n'
                '  lifecycle_config:\n'
                '    idle_delete_ttl: 1800s'
            ),
            confidence=0.90,
        )
    )

  if snapshot.capacity_units >= 4 and not cfg.get('autoscaling_policy'):
    autoscale_savings = round(cur_cost * 0.25, 2)
    findings.append(
        models.FinOpsAssessment(
            rule_id='FINOPS-DP-003',
            framework_domain=common.DOMAIN_OPTIMIZE,
            framework_capability=common.CAPABILITY_WORKLOAD_OPT,
            project_id=snapshot.project_id,
            resource_type=snapshot.resource_type,
            location=snapshot.location,
            resource_name=snapshot.name,
            tier=snapshot.tier,
            severity='medium',
            current_monthly_est_usd=cur_cost,
            estimated_monthly_savings_usd=autoscale_savings,
            current_cpu_millicores=cur_cpu,
            recommended_cpu_millicores=cur_cpu,
            current_memory_mib=cur_mem,
            recommended_memory_mib=cur_mem,
            estimated_cpu_savings_pct=0.0,
            estimated_memory_savings_pct=0.0,
            summary=(
                f'[dataproc/Workload Optimization] Attach a Dataproc '
                f'autoscaling policy to {snapshot.name} '
                f'({snapshot.capacity_units} workers fixed).'
            ),
            recommendation=(
                f'Configure YARN-based autoscaling on {snapshot.name} with '
                'graceful decommission timeout so workers expand only during '
                'shuffle/stage peaks.'
            ),
            remediation_action='propose_gitops_pr',
            remediation_patch_yaml=(
                f'resource: google_dataproc_cluster.{snapshot.name}\n'
                'cluster_config:\n'
                '  autoscaling_config:\n'
                f'    policy_uri: "projects/{snapshot.project_id}/regions/{snapshot.location}/autoscalingPolicies/standard-yarn"'
            ),
            confidence=0.86,
        )
    )

  spot = common.build_spot_assessment(
      snapshot,
      rule_id='FINOPS-DP-004',
      discount_pct=40.0,
      recommendation=(
          f'Move elastic compute workers on {snapshot.name} to Spot secondary '
          'workers (Enhanced Flexibility Mode) while retaining primary workers '
          'for HDFS stability.'
      ),
      patch_yaml=(
          f'resource: google_dataproc_cluster.{snapshot.name}\n'
          'cluster_config:\n'
          '  preemptible_worker_config:\n'
          '    preemptibility: SPOT'
      ),
  )
  if spot is not None:
    findings.append(spot)

  alloc = common.build_allocation_assessment(snapshot, 'FINOPS-DP-ALLOC')
  if alloc is not None:
    findings.append(alloc)

  return tuple(findings)
