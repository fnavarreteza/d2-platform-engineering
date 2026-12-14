"""Multi-agent Gemini + Google ADK architecture for GKE Day-2 operations."""

from __future__ import annotations

from google.adk import agents
from google.adk.tools import exit_loop_tool

from gke_day2_platform import gke_tools
from gke_day2_platform import guardrails

FLASH_MODEL = 'gemini-2.5-flash'
PRO_MODEL = 'gemini-2.5-pro'


def build_day2_platform_agent(
    toolset: gke_tools.GkeDay2Toolset,
    policy_gate: guardrails.PolicyGate,
    flash_model: str = FLASH_MODEL,
    pro_model: str = PRO_MODEL,
) -> agents.LlmAgent:
  """Builds the hierarchical ADK multi-agent control plane for GKE Day-2."""
  callback = policy_gate.before_tool_callback

  metrics_reader = agents.LlmAgent(
      name='sre_metrics_reader',
      model=flash_model,
      description='Queries GKE Deployment latency, 5xx rate, and CPU throttling.',
      instruction=(
          'Call query_gke_metrics for the target GKE deployment and summarize '
          'SLO anomalies concisely.'
      ),
      tools=[toolset.query_gke_metrics, toolset.query_resource_metrics],
      output_key='sre_metrics_summary',
      before_tool_callback=callback,
  )

  logs_reader = agents.LlmAgent(
      name='sre_logs_reader',
      model=flash_model,
      description='Reads recent warning and error Kubernetes events and logs.',
      instruction=(
          'Call query_gke_logs for the target GKE deployment and highlight '
          'timeouts, OOMKilled signals, or readiness failures.'
      ),
      tools=[toolset.query_gke_logs, toolset.query_resource_logs],
      output_key='sre_logs_summary',
      before_tool_callback=callback,
  )

  rollouts_reader = agents.LlmAgent(
      name='sre_rollouts_reader',
      model=flash_model,
      description='Inspects recent Kubernetes ReplicaSet rollouts and Git SHAs.',
      instruction=(
          'Call get_recent_rollouts for the namespace and correlate recent '
          'revisions with the incident timeline.'
      ),
      tools=[toolset.get_recent_rollouts],
      output_key='sre_rollouts_summary',
      before_tool_callback=callback,
  )

  sre_parallel_collector = agents.ParallelAgent(
      name='sre_parallel_collector',
      description='Collects metrics, logs, and rollout history in parallel.',
      sub_agents=[metrics_reader, logs_reader, rollouts_reader],
  )

  sre_synthesizer = agents.LlmAgent(
      name='sre_root_cause_synthesizer',
      model=pro_model,
      description='Synthesizes parallel SRE signals into a root-cause report.',
      instruction=(
          'Synthesize {sre_metrics_summary?}, {sre_logs_summary?}, and '
          '{sre_rollouts_summary?} into a structured root-cause hypothesis, '
          'blast-radius assessment, and safe next action.'
      ),
      tools=[toolset.list_gke_deployments, toolset.list_cloud_resources],
      before_tool_callback=callback,
  )

  sre_triage_pipeline = agents.SequentialAgent(
      name='sre_triage_pipeline',
      description='End-to-end parallel SRE triage and root-cause synthesis.',
      sub_agents=[sre_parallel_collector, sre_synthesizer],
  )

  drift_generator = agents.LlmAgent(
      name='drift_patch_generator',
      model=pro_model,
      description='Detects GKE manifest drift and drafts GitOps patches.',
      instruction=(
          'Use list_gke_deployments, list_cloud_resources, '
          'detect_gke_manifest_drift, and detect_resource_drift to identify '
          'configuration drift across GKE, Cloud Run, Cloud SQL, GCE, '
          'Dataproc, and Vertex AI, then draft a minimal YAML/JSON '
          'reconciliation patch obeying blast-radius limits.'
      ),
      tools=[
          toolset.list_gke_deployments,
          toolset.list_cloud_resources,
          toolset.detect_gke_manifest_drift,
          toolset.detect_resource_drift,
      ],
      output_key='draft_drift_patch',
      before_tool_callback=callback,
  )

  drift_validator = agents.LlmAgent(
      name='drift_policy_validator',
      model=flash_model,
      description='Validates drift patches across dry_run, notify, or auto.',
      instruction=(
          'Evaluate {draft_drift_patch?} via dispatch_recommendation with the '
          'workload project_id, resource_type, and resource_name. Under '
          'automatic mode, dispatch_recommendation proposes the GitOps PR when '
          'PolicyGate and confidence permit; under notification_only (or '
          'policy downgrade) it delivers a report to the project Essential '
          'Contacts; under dry_run it records a simulated preview without '
          'mutating or notifying. Call exit_loop once dispatched, or return '
          'violated_rules if refining within max iterations.'
      ),
      tools=[
          toolset.validate_change_against_policy,
          toolset.dispatch_recommendation,
          toolset.publish_admin_report,
          toolset.propose_gitops_pull_request,
          exit_loop_tool.exit_loop,
      ],
      before_tool_callback=callback,
  )

  drift_iac_loop = agents.LoopAgent(
      name='drift_iac_loop',
      description='Generator-validator loop for safe GKE GitOps drift repair.',
      sub_agents=[drift_generator, drift_validator],
      max_iterations=3,
  )

  finops_analyzer = agents.LlmAgent(
      name='finops_analyzer',
      model=flash_model,
      description='Runs per-service FinOps Foundation usage and rate reviews.',
      instruction=(
          'Call evaluate_scope_finops (or analyze_finops_rightsizing for a '
          'single GKE cluster) across single_project, multi_project, folder, '
          'or organization scope covering GKE, Cloud Run, Cloud SQL, GCE, '
          'Dataproc, and Vertex AI. Report estimated savings (noting '
          'reference list-price '
          'basis), Allocation label compliance, Workload Optimization, Rate '
          'Optimization, Architecting & Workload Placement, and Sustainability '
          'assessments from each service evaluator.'
      ),
      tools=[
          toolset.evaluate_scope_finops,
          toolset.analyze_finops_rightsizing,
      ],
      output_key='finops_recommendations',
      before_tool_callback=callback,
  )

  finops_pr_proposer = agents.LlmAgent(
      name='finops_pr_proposer',
      model=flash_model,
      description='Routes FinOps rightsizing per mode and Essential Contacts.',
      instruction=(
          'Review {finops_recommendations?}. Pass project_id and category '
          'BILLING,TECHNICAL to dispatch_recommendation so it simulates '
          '(dry_run), emails/reports project Essential Contacts '
          '(notification_only or downgrade), or proposes a GitOps PR '
          '(automatic at L1+).'
      ),
      tools=[
          toolset.validate_change_against_policy,
          toolset.dispatch_recommendation,
          toolset.publish_admin_report,
          toolset.propose_gitops_pull_request,
      ],
      before_tool_callback=callback,
  )

  finops_pipeline = agents.SequentialAgent(
      name='finops_pipeline',
      description='Sequential GKE FinOps rightsizing analysis and PR workflow.',
      sub_agents=[finops_analyzer, finops_pr_proposer],
  )

  secops_agent = agents.LlmAgent(
      name='secops_cve_agent',
      model=pro_model,
      description='Prioritizes reachable CVEs and routes fixes or reports.',
      instruction=(
          'Call evaluate_scope_security (or prioritize_reachable_cves for a '
          'single GKE cluster) and list_cloud_resources across GKE, Cloud Run, '
          'Cloud SQL, GCE, Dataproc, and Vertex AI to analyze CVEs (CVSS, '
          'known '
          'exploitation, package/fixed versions) and security posture '
          'baselines. Pass project_id, resource_type, resource_name, '
          'recommendation, recommended_patch_yaml, and category '
          'SECURITY,TECHNICAL to dispatch_recommendation using each finding\'s '
          'remediation_action so dry_run simulates, notification_only reports '
          'to per-project Essential Contacts, and automatic executes bounded '
          'fixable GitOps PRs (L1+) or canary patch plans (L3), always routing '
          'unfixable CVEs to compensating-control reports.'
      ),
      tools=[
          toolset.evaluate_scope_security,
          toolset.prioritize_reachable_cves,
          toolset.list_cloud_resources,
          toolset.list_gke_deployments,
          toolset.validate_change_against_policy,
          toolset.dispatch_recommendation,
          toolset.propose_canary_patch_plan,
          toolset.publish_admin_report,
      ],
      before_tool_callback=callback,
  )

  smoke_detector_agent = agents.LlmAgent(
      name='smoke_detector_agent',
      model=pro_model,
      description='Forecasts emerging service and infrastructure failures.',
      instruction=(
          'Call run_smoke_detector across single_project, multi_project, '
          'folder, or organization scope for GKE, Cloud Run, Cloud SQL, GCE, '
          'Dataproc, and Vertex AI to detect rising utilization trends '
          '(time-to-breach), EWMA z-score '
          'spikes, and accelerating saturation before outages occur. For '
          'critical_imminent and warning_trending forecasts, pass project_id, '
          'resource_type, resource_name, recommendation, recommended_patch_yaml, '
          'and category TECHNICAL_INCIDENTS,TECHNICAL to dispatch_recommendation.'
      ),
      tools=[
          toolset.run_smoke_detector,
          toolset.query_gke_metrics,
          toolset.query_resource_metrics,
          toolset.validate_change_against_policy,
          toolset.dispatch_recommendation,
          toolset.publish_admin_report,
      ],
      before_tool_callback=callback,
  )

  return agents.LlmAgent(
      name='day2_orchestrator',
      model=flash_model,
      description=(
          'Primary Day-2 control-plane router across GKE, Cloud Run, Cloud SQL, '
          'GCE, Dataproc, and Vertex AI for project, folder, or org scopes.'
      ),
      instruction=(
          'You are the Day-2 Engineering Control Plane Orchestrator for GCP '
          'workloads (GKE, Cloud Run, Cloud SQL, GCE, Dataproc, and Vertex AI). '
          'Use resolve_scope_projects to expand single_project, multi_project, '
          'folder, or organization targets, delegate to sre_triage_pipeline, '
          'smoke_detector_agent, drift_iac_loop, finops_pipeline, or '
          'secops_cve_agent, use list_project_essential_contacts when asked '
          'who receives a project report, and deliver reports per project '
          'under the active execution mode (dry_run, notification_only, or '
          'automatic).'
      ),
      tools=[
          toolset.resolve_scope_projects,
          toolset.list_cloud_resources,
          toolset.list_project_essential_contacts,
          toolset.publish_admin_report,
      ],
      sub_agents=[
          sre_triage_pipeline,
          smoke_detector_agent,
          drift_iac_loop,
          finops_pipeline,
          secops_agent,
      ],
      before_tool_callback=callback,
  )
