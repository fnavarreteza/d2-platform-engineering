"""FinOps Foundation evaluator for Vertex AI prediction endpoints."""

from __future__ import annotations

from collections.abc import Mapping

from gke_day2_platform import models
from gke_day2_platform.finops import common


def evaluate(
    snapshot: models.CloudResourceSnapshot,
    metrics: Mapping[str, object] | None = None,
) -> tuple[models.FinOpsAssessment, ...]:
  """Evaluates a Vertex AI endpoint against FinOps Foundation guidance."""
  cfg = dict(snapshot.config)
  findings: list[models.FinOpsAssessment] = []

  rightsize = common.build_rightsizing_assessment(
      snapshot,
      rule_id='FINOPS-VAI-001',
      recommendation=(
          f'Downsize the dedicatedResources machineSpec on Vertex AI endpoint '
          f'{snapshot.name} to match 1.25x P95 CPU/memory demand and load-test '
          'tail latency before shifting 100% traffic.'
      ),
      extra_patch_lines=(
          f'current_machine_type: {cfg.get("machine_type", "unknown")}',
      ),
  )
  if rightsize is not None:
    findings.append(rightsize)

  cpu_ratio, _ = common.utilization_ratios(snapshot)
  cur_cpu = snapshot.cpu_provisioned_millicores * max(0, snapshot.capacity_units)
  cur_mem = snapshot.memory_provisioned_mib * max(0, snapshot.capacity_units)
  cur_cost = common.snapshot_monthly_cost_usd(snapshot)

  if snapshot.capacity_units >= 2 and 0.0 < cpu_ratio < 0.35:
    target_min = max(1, snapshot.capacity_units // 2)
    scale_savings = round(cur_cost * 0.35, 2)
    findings.append(
        models.FinOpsAssessment(
            rule_id='FINOPS-VAI-002',
            framework_domain=common.DOMAIN_OPTIMIZE,
            framework_capability=common.CAPABILITY_WORKLOAD_OPT,
            project_id=snapshot.project_id,
            resource_type=snapshot.resource_type,
            location=snapshot.location,
            resource_name=snapshot.name,
            tier=snapshot.tier,
            severity='medium',
            current_monthly_est_usd=cur_cost,
            estimated_monthly_savings_usd=scale_savings,
            current_cpu_millicores=cur_cpu,
            recommended_cpu_millicores=cur_cpu,
            current_memory_mib=cur_mem,
            recommended_memory_mib=cur_mem,
            estimated_cpu_savings_pct=0.0,
            estimated_memory_savings_pct=0.0,
            summary=(
                f'[vertex_ai/Workload Optimization] Endpoint {snapshot.name} '
                f'pins {snapshot.capacity_units} replicas at '
                f'{round(cpu_ratio * 100)}% CPU P95 (est. ${scale_savings:.2f}/mo).'
            ),
            recommendation=(
                f'Lower minReplicaCount on {snapshot.name} to {target_min} '
                'with autoscalingMetricSpecs targeting 70% CPU utilization, or '
                'move asynchronous inference workloads to Vertex AI Batch Prediction.'
            ),
            remediation_action='propose_gitops_pr',
            remediation_patch_yaml=(
                f'resource: vertex_ai_endpoint.{snapshot.name}\n'
                'dedicatedResources:\n'
                f'  minReplicaCount: {target_min}\n'
                f'  maxReplicaCount: {snapshot.capacity_units}\n'
                '  autoscalingMetricSpecs:\n'
                '    - metricName: aiplatform.googleapis.com/prediction/online/cpu/utilization\n'
                '      target: 70'
            ),
            confidence=0.87,
        )
    )

  accelerator = cfg.get('accelerator', 'none').strip()
  duty = common.metric_float(metrics, 'accelerator_duty_cycle_pct')
  if accelerator.lower() not in ('', 'none') and duty is not None and duty < 30.0:
    gpu_savings = round(cur_cost * 0.40, 2)
    findings.append(
        models.FinOpsAssessment(
            rule_id='FINOPS-VAI-003',
            framework_domain=common.DOMAIN_OPTIMIZE,
            framework_capability=common.CAPABILITY_WORKLOAD_OPT,
            project_id=snapshot.project_id,
            resource_type=snapshot.resource_type,
            location=snapshot.location,
            resource_name=snapshot.name,
            tier=snapshot.tier,
            severity='high',
            current_monthly_est_usd=cur_cost,
            estimated_monthly_savings_usd=gpu_savings,
            current_cpu_millicores=cur_cpu,
            recommended_cpu_millicores=cur_cpu,
            current_memory_mib=cur_mem,
            recommended_memory_mib=cur_mem,
            estimated_cpu_savings_pct=0.0,
            estimated_memory_savings_pct=0.0,
            summary=(
                f'[vertex_ai/Workload Optimization] Accelerator {accelerator} '
                f'on {snapshot.name} averages {duty:.1f}% duty cycle.'
            ),
            recommendation=(
                f'Consolidate model serving with dynamic batching, step down '
                f'from {accelerator} to a smaller GPU (e.g., L4) or CPU-only '
                'shape if latency SLO allows.'
            ),
            remediation_action='propose_gitops_pr',
            remediation_patch_yaml=(
                f'resource: vertex_ai_endpoint.{snapshot.name}\n'
                f'current_accelerator: {accelerator}\n'
                'optimization: enable_dynamic_batching_or_smaller_gpu'
            ),
            confidence=0.84,
        )
    )

  machine_type = cfg.get('machine_type', '')
  if accelerator.lower() in ('', 'none') and common.is_legacy_machine_type(
      machine_type
  ):
    mod_savings = round(cur_cost * 0.18, 2)
    findings.append(
        models.FinOpsAssessment(
            rule_id='FINOPS-VAI-004',
            framework_domain=common.DOMAIN_OPTIMIZE,
            framework_capability=common.CAPABILITY_ARCHITECTING,
            project_id=snapshot.project_id,
            resource_type=snapshot.resource_type,
            location=snapshot.location,
            resource_name=snapshot.name,
            tier=snapshot.tier,
            severity='medium',
            current_monthly_est_usd=cur_cost,
            estimated_monthly_savings_usd=mod_savings,
            current_cpu_millicores=cur_cpu,
            recommended_cpu_millicores=cur_cpu,
            current_memory_mib=cur_mem,
            recommended_memory_mib=cur_mem,
            estimated_cpu_savings_pct=0.0,
            estimated_memory_savings_pct=0.0,
            summary=(
                f'[vertex_ai/Architecting] Replace legacy CPU serving shape '
                f'{machine_type} on {snapshot.name} (est. ${mod_savings:.2f}/mo).'
            ),
            recommendation=(
                f'Re-benchmark {snapshot.name} on N2/N2D or C3 CPU serving '
                f'instances instead of previous-generation {machine_type}.'
            ),
            remediation_action='propose_gitops_pr',
            remediation_patch_yaml=(
                f'resource: vertex_ai_endpoint.{snapshot.name}\n'
                f'current_machine_type: {machine_type}\n'
                'recommended_family: n2_or_c3'
            ),
            confidence=0.83,
        )
    )

  cud = common.build_cud_assessment(
      snapshot,
      rule_id='FINOPS-VAI-005',
      discount_pct=20.0,
      commitment_label='1-year Compute/Vertex AI baseline commitment review',
  )
  if cud is not None:
    findings.append(cud)

  alloc = common.build_allocation_assessment(snapshot, 'FINOPS-VAI-ALLOC')
  if alloc is not None:
    findings.append(alloc)

  return tuple(findings)
