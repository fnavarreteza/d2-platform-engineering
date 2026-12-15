"""Unit tests for GKE tools, Essential Contacts, ADK graph, and web API."""

from __future__ import annotations

import json

from absl.testing import absltest
from fastapi import testclient
from google.adk import agents as adk_agents

from gke_day2_platform import agents as day2_agents
from gke_day2_platform import cloud_resources
from gke_day2_platform import contacts
from gke_day2_platform import finops
from gke_day2_platform import gke_tools
from gke_day2_platform import guardrails
from gke_day2_platform import models
from gke_day2_platform import security
from gke_day2_platform import server
from gke_day2_platform import smoke_detector

_ADMIN_HEADERS = {
    'X-Goog-Authenticated-User-Email': 'accounts.google.com:admin@example.com'
}
_OPERATOR_HEADERS = {
    'X-Goog-Authenticated-User-Email': (
        'accounts.google.com:operator@example.com'
    )
}
_VIEWER_HEADERS = {
    'X-Goog-Authenticated-User-Email': 'accounts.google.com:viewer@example.com'
}


class GkeDay2PlatformTest(absltest.TestCase):

  def setUp(self):
    super().setUp()
    self.data_source = gke_tools.InMemoryClusterDataSource()
    self.notifier = gke_tools.InMemoryAdminNotifier()
    self.resolver = contacts.InMemoryEssentialContactsResolver()
    self.l0_gate = guardrails.PolicyGate(
        configured_level=models.AutonomyLevel.L0_OBSERVER,
        execution_mode=models.ExecutionMode.NOTIFICATION_ONLY,
    )
    self.l1_auto_gate = guardrails.PolicyGate(
        configured_level=models.AutonomyLevel.L1_PR_COPILOT,
        execution_mode=models.ExecutionMode.AUTOMATIC,
    )
    self.l0_tools = gke_tools.GkeDay2Toolset(
        self.data_source,
        self.l0_gate,
        admin_notifier=self.notifier,
        contacts_resolver=self.resolver,
    )
    self.l1_auto_tools = gke_tools.GkeDay2Toolset(
        self.data_source,
        self.l1_auto_gate,
        admin_notifier=self.notifier,
        contacts_resolver=self.resolver,
    )

  def test_essential_contacts_filter_by_project_category_and_validity(self):
    pilot_sec = self.resolver.resolve_contacts(
        'example-platform-pilot', ('SECURITY',)
    )
    self.assertCountEqual(
        [c.email for c in pilot_sec],
        ['secops-pilot@example.com', 'platform-lead@example.com'],
    )
    pilot_tech = self.resolver.resolve_contacts(
        'example-platform-pilot', ('TECHNICAL',)
    )
    self.assertNotIn(
        'unreachable-alias@example.com', [c.email for c in pilot_tech]
    )
    payments_billing = self.resolver.resolve_contacts(
        'example-payments-prod', ('BILLING',)
    )
    self.assertEqual([c.email for c in payments_billing], ['payments-finops@example.com'])

  def test_dispatch_recommendation_across_three_modes(self):
    # 1. dry_run simulates without executing or calling AdminNotifier.
    dry = self.l1_auto_tools.dispatch_recommendation(
        recommendation_id='rec-dry-01',
        action_type='propose_gitops_pr',
        service_tier='tier-2',
        target_ratio=0.10,
        dry_run_passed=True,
        confidence=0.95,
        summary='Dry-run rightsize',
        project_id='example-platform-pilot',
        categories_csv='BILLING',
        requested_mode='dry_run',
    )
    self.assertEqual(dry['disposition'], 'dry_run')
    self.assertFalse(dry['executed'])
    self.assertFalse(dry['notified'])
    self.assertEqual(dry['admin_report']['delivery_status'], 'simulated_dry_run')
    self.assertEmpty(self.notifier.reports)

    # 2. notification_only resolves project Essential Contacts and sends report.
    notify = self.l0_tools.dispatch_recommendation(
        recommendation_id='rec-notify-01',
        action_type='propose_gitops_pr',
        service_tier='tier-2',
        target_ratio=0.10,
        dry_run_passed=True,
        confidence=0.95,
        summary='Notify FinOps contacts',
        project_id='example-payments-prod',
        categories_csv='BILLING',
    )
    self.assertEqual(notify['disposition'], 'notification_only')
    self.assertFalse(notify['executed'])
    self.assertTrue(notify['notified'])
    self.assertEqual(
        notify['admin_report']['recipients'], ('payments-finops@example.com',)
    )
    self.assertLen(self.notifier.reports, 1)

    # 3. automatic executes validated L1 GitOps PR for tier-2 high confidence.
    auto = self.l1_auto_tools.dispatch_recommendation(
        recommendation_id='rec-auto-01',
        action_type='propose_gitops_pr',
        service_tier='tier-2',
        target_ratio=0.10,
        dry_run_passed=True,
        confidence=0.95,
        summary='Auto rightsize',
        project_id='example-platform-pilot',
    )
    self.assertEqual(auto['disposition'], 'execute')
    self.assertTrue(auto['executed'])
    self.assertFalse(auto['notified'])
    self.assertLen(self.l1_auto_tools.proposed_prs, 1)

  def test_detect_drift_finops_and_cves(self):
    desired = json.dumps([
        {
            'name': 'checkout-api',
            'replicas': 8,
            'image': 'us-central1-docker.pkg.dev/example-org/apps/checkout:v2.4.0',
        }
    ])
    drift = self.l0_tools.detect_gke_manifest_drift(
        'prod-gke-cluster-1', 'ecommerce-checkout', desired
    )
    self.assertEqual(drift['drift_count'], 2)

    finops = self.l0_tools.analyze_finops_rightsizing('prod-gke-cluster-1')
    self.assertEqual(finops['recommendation_count'], 1)

    cves = self.l0_tools.prioritize_reachable_cves('prod-gke-cluster-1')
    self.assertEqual(cves['cves'][0]['cve_id'], 'CVE-2026-2041')

  def test_adk_multi_agent_hierarchy_wiring(self):
    orchestrator = day2_agents.build_day2_platform_agent(
        toolset=self.l0_tools, policy_gate=self.l0_gate
    )
    self.assertIsInstance(orchestrator, adk_agents.LlmAgent)
    sub_by_name = {a.name: a for a in orchestrator.sub_agents}
    self.assertCountEqual(
        sub_by_name.keys(),
        [
            'sre_triage_pipeline',
            'smoke_detector_agent',
            'drift_iac_loop',
            'finops_pipeline',
            'secops_cve_agent',
        ],
    )
    self.assertIsInstance(sub_by_name['drift_iac_loop'], adk_agents.LoopAgent)
    self.assertEqual(sub_by_name['drift_iac_loop'].max_iterations, 3)

  def test_web_api_rbac_settings_processes_reports_remediations_and_users(self):
    api = server.build_fastapi_app(
        autonomy_level=models.AutonomyLevel.L0_OBSERVER,
        cluster_mode='memory',
        execution_mode=models.ExecutionMode.DRY_RUN,
        contacts_mode='memory',
    )
    client = testclient.TestClient(api)

    self.assertEqual(client.get('/healthz').status_code, 200)
    self.assertEqual(client.get('/').status_code, 200)
    self.assertEqual(client.get('/v1/settings').status_code, 401)
    self.assertEqual(
        client.patch(
            '/v1/settings',
            headers=_VIEWER_HEADERS,
            json={'execution_mode': 'notification_only'},
        ).status_code,
        403,
    )

    # Admin switches to L1 + notification_only.
    updated = client.patch(
        '/v1/settings',
        headers=_ADMIN_HEADERS,
        json={'autonomy_level': 'L1', 'execution_mode': 'notification_only'},
    )
    self.assertEqual(updated.status_code, 200)
    self.assertEqual(updated.json()['execution_mode'], 'notification_only')

    # Viewer cannot read unassigned project contacts.
    self.assertEqual(
        client.get(
            '/v1/projects/example-payments-prod/contacts',
            headers=_VIEWER_HEADERS,
        ).status_code,
        403,
    )

    # Admin adds project-local contact override.
    override_resp = client.post(
        '/v1/projects/example-platform-pilot/contacts',
        headers=_ADMIN_HEADERS,
        json={'email': 'vp-eng@example.com', 'categories': ['BILLING']},
    )
    self.assertEqual(override_resp.status_code, 201)

    # Operator runs FinOps process for a single project (GKE) -> finding + report.
    proc_resp = client.post(
        '/v1/processes',
        headers=_OPERATOR_HEADERS,
        json={
            'scope_type': 'single_project',
            'project_ids': ['example-platform-pilot'],
            'resource_types': ['gke'],
            'cluster_name': 'prod-gke-cluster-1',
            'workflow': 'finops',
        },
    )
    self.assertEqual(proc_resp.status_code, 201)
    run = proc_resp.json()
    self.assertEqual(run['status'], 'completed')
    self.assertGreaterEqual(len(run['report_ids']), 1)

    report_id = run['report_ids'][0]
    report = client.get(
        f'/v1/reports/{report_id}', headers=_VIEWER_HEADERS
    ).json()
    self.assertIn('finops-pilot@example.com', report['recipients'])
    self.assertIn('vp-eng@example.com', report['recipients'])
    md = client.get(
        f'/v1/reports/{report_id}/export?format=md', headers=_VIEWER_HEADERS
    )
    self.assertEqual(md.status_code, 200)
    self.assertIn(report_id, md.text)

    # Manual approve + execute remediation.
    rems = client.get(
        '/v1/remediations', headers=_OPERATOR_HEADERS
    ).json()['remediations']
    rem_id = next(
        r['remediation_id']
        for r in rems
        if r['action_type'] == 'propose_gitops_pr' and r['confidence'] >= 0.85
    )
    self.assertEqual(
        client.post(
            f'/v1/remediations/{rem_id}/approve', headers=_OPERATOR_HEADERS
        ).status_code,
        200,
    )
    exec_resp = client.post(
        f'/v1/remediations/{rem_id}/execute',
        headers=_OPERATOR_HEADERS,
        json={'dry_run': False},
    )
    self.assertEqual(exec_resp.status_code, 200)
    self.assertEqual(exec_resp.json()['remediation']['status'], 'executed')

    # Admin creates and deletes a managed user.
    created_user = client.post(
        '/v1/users',
        headers=_ADMIN_HEADERS,
        json={
            'email': 'new-sre@example.com',
            'display_name': 'New SRE',
            'role': 'operator',
            'assigned_projects': ['example-platform-pilot'],
        },
    )
    self.assertEqual(created_user.status_code, 201)
    user_id = created_user.json()['user_id']
    self.assertEqual(
        client.delete(
            f'/v1/users/{user_id}', headers=_ADMIN_HEADERS
        ).status_code,
        200,
    )

  def test_scope_resolution_and_multi_service_evaluations(self):
    single = self.l0_tools.resolve_scope_projects(
        scope_type='single_project', project_ids_csv='example-platform-pilot'
    )
    self.assertEqual(single['project_ids'], ('example-platform-pilot',))

    multi = self.l0_tools.resolve_scope_projects(
        scope_type='multi_project',
        project_ids_csv='example-platform-pilot,example-payments-prod',
    )
    self.assertEqual(
        multi['project_ids'],
        ('example-platform-pilot', 'example-payments-prod'),
    )

    org = self.l0_tools.resolve_scope_projects(
        scope_type='organization',
        organization_id=f'organizations/{models.DEFAULT_ORGANIZATION_ID}',
    )
    self.assertCountEqual(
        org['project_ids'],
        [
            'example-platform-pilot',
            'example-payments-prod',
            'example-analytics-prod',
        ],
    )

    finops = self.l0_tools.evaluate_scope_finops(
        scope_type='organization',
        organization_id=models.DEFAULT_ORGANIZATION_ID,
    )
    self.assertCountEqual(
        {r['resource_type'] for r in finops['recommendations']},
        ['gke', 'cloud_run', 'cloud_sql', 'gce', 'dataproc', 'vertex_ai'],
    )

    security = self.l0_tools.evaluate_scope_security(
        scope_type='organization',
        organization_id=models.DEFAULT_ORGANIZATION_ID,
    )
    self.assertCountEqual(
        {f['resource_type'] for f in security['findings']},
        ['gke', 'cloud_run', 'cloud_sql', 'gce', 'dataproc', 'vertex_ai'],
    )

    sql_drift = self.l0_tools.detect_resource_drift(
        project_id='example-platform-pilot',
        resource_type='cloud_sql',
        desired_specs_json=json.dumps([
            {
                'name': 'orders-pg-primary',
                'version': 'POSTGRES_16',
                'config': {'public_ip': 'false'},
            }
        ]),
    )
    self.assertEqual(sql_drift['drift_count'], 2)
    self.assertCountEqual(
        [f['field'] for f in sql_drift['findings']],
        ['version', 'config.public_ip'],
    )

  def test_org_wide_process_routes_reports_to_each_projects_contacts(self):
    api = server.build_fastapi_app(
        autonomy_level=models.AutonomyLevel.L0_OBSERVER,
        execution_mode=models.ExecutionMode.NOTIFICATION_ONLY,
    )
    client = testclient.TestClient(api)

    preview = client.get(
        '/v1/scope/preview',
        headers=_ADMIN_HEADERS,
        params={
            'scope_type': 'organization',
            'organization_id': models.DEFAULT_ORGANIZATION_ID,
        },
    )
    self.assertEqual(preview.status_code, 200)
    self.assertEqual(preview.json()['project_count'], 3)

    run_resp = client.post(
        '/v1/processes',
        headers=_ADMIN_HEADERS,
        json={
            'scope_type': 'organization',
            'organization_id': models.DEFAULT_ORGANIZATION_ID,
            'resource_types': [
                'gke',
                'cloud_sql',
                'gce',
                'dataproc',
                'vertex_ai',
            ],
            'workflow': 'full_audit',
        },
    )
    self.assertEqual(run_resp.status_code, 201)

    analytics_reports = client.get(
        '/v1/reports',
        headers=_ADMIN_HEADERS,
        params={
            'project_id': 'example-analytics-prod',
            'resource_type': 'dataproc',
        },
    ).json()['reports']
    self.assertNotEmpty(analytics_reports)
    analytics_recipients = {
        email
        for report in analytics_reports
        for email in report['recipients']
    }
    self.assertIn('analytics-finops@example.com', analytics_recipients)
    self.assertIn('ml-security@example.com', analytics_recipients)
    self.assertNotIn('payments-finops@example.com', analytics_recipients)

    vertex_results = client.get(
        '/v1/results',
        headers=_ADMIN_HEADERS,
        params={'resource_type': 'vertex_ai'},
    ).json()['results']
    self.assertNotEmpty(vertex_results)

  def test_security_analysis_posture_baselines_and_summary(self):
    report = self.l0_tools.evaluate_scope_security(
        scope_type='organization',
        organization_id=models.DEFAULT_ORGANIZATION_ID,
    )
    self.assertEqual(report['security_mode'], 'memory')
    self.assertGreaterEqual(report['by_severity']['CRITICAL'], 1)
    self.assertGreaterEqual(report['by_kind']['posture'], 3)
    self.assertGreaterEqual(report['exploited_count'], 1)
    self.assertLess(report['fixable_count'], report['finding_count'])

    by_id = {f['finding_id']: f for f in report['findings']}
    self.assertContainsSubset(
        {'POSTURE-SQL-001', 'POSTURE-DP-001', 'POSTURE-VAI-001'},
        by_id.keys(),
    )
    kernel_cve = by_id['CVE-2026-4305']
    self.assertEqual(kernel_cve['severity'], 'CRITICAL')
    self.assertTrue(kernel_cve['exploit_known'])
    self.assertEqual(kernel_cve['package_name'], 'linux-kernel')
    self.assertEqual(kernel_cve['fixed_version'], '6.1.112')
    self.assertEqual(kernel_cve['remediation_action'], 'canary_patch_deploy')
    self.assertEqual(kernel_cve['priority_score'], 15.1)
    self.assertNotEmpty(kernel_cve['recommendation'])
    self.assertNotEmpty(kernel_cve['remediation_patch_yaml'])

    unfixable = by_id['CVE-2026-4507']
    self.assertFalse(unfixable['fix_available'])
    self.assertEqual(unfixable['remediation_action'], 'publish_admin_report')
    self.assertIn('compensating controls', unfixable['recommendation'].lower())

  def test_security_remediation_routing_across_modes(self):
    l3_gate = guardrails.PolicyGate(
        configured_level=models.AutonomyLevel.L3_BOUNDED,
        execution_mode=models.ExecutionMode.AUTOMATIC,
    )
    l3_auto_tools = gke_tools.GkeDay2Toolset(
        self.data_source,
        l3_gate,
        admin_notifier=self.notifier,
        contacts_resolver=self.resolver,
    )

    dry = l3_auto_tools.dispatch_recommendation(
        recommendation_id='CVE-2026-4102',
        action_type='canary_patch_deploy',
        service_tier='tier-2',
        target_ratio=0.10,
        dry_run_passed=True,
        confidence=0.90,
        summary='Dry-run OpenSSH patch',
        project_id='example-platform-pilot',
        resource_type='gce',
        resource_name='legacy-batch-vm-01',
        categories_csv='SECURITY,TECHNICAL',
        recommendation='Upgrade openssh-server.',
        requested_mode='dry_run',
    )
    self.assertFalse(dry['executed'])
    self.assertFalse(dry['notified'])
    self.assertEqual(dry['admin_report']['delivery_status'], 'simulated_dry_run')

    notify = l3_auto_tools.dispatch_recommendation(
        recommendation_id='CVE-2026-4102',
        action_type='canary_patch_deploy',
        service_tier='tier-2',
        target_ratio=0.10,
        dry_run_passed=True,
        confidence=0.90,
        summary='Report OpenSSH patch',
        project_id='example-platform-pilot',
        resource_type='gce',
        resource_name='legacy-batch-vm-01',
        categories_csv='SECURITY,TECHNICAL',
        recommendation='Upgrade openssh-server.',
        requested_mode='notification_only',
    )
    self.assertFalse(notify['executed'])
    self.assertTrue(notify['notified'])
    self.assertEqual(
        notify['admin_report']['recommendation'], 'Upgrade openssh-server.'
    )
    self.assertIn(
        'secops-pilot@example.com', notify['admin_report']['recipients']
    )

    approved_tier0_pr = self.l1_auto_tools.dispatch_recommendation(
        recommendation_id='POSTURE-SQL-001',
        action_type='propose_gitops_pr',
        service_tier='tier-0',
        target_ratio=0.10,
        dry_run_passed=True,
        confidence=0.90,
        summary='Disable public IPv4 on orders-pg-primary',
        project_id='example-platform-pilot',
        resource_type='cloud_sql',
        resource_name='orders-pg-primary',
        categories_csv='SECURITY,TECHNICAL',
        human_approved=True,
    )
    self.assertTrue(approved_tier0_pr['executed'])
    self.assertEqual(
        approved_tier0_pr['execution_result']['status'], 'pr_proposed'
    )

    downgraded_canary = self.l1_auto_tools.dispatch_recommendation(
        recommendation_id='CVE-2026-4102',
        action_type='canary_patch_deploy',
        service_tier='tier-2',
        target_ratio=0.10,
        dry_run_passed=True,
        confidence=0.90,
        summary='Patch OpenSSH at L1 downgrades',
        project_id='example-platform-pilot',
        resource_type='gce',
        resource_name='legacy-batch-vm-01',
        categories_csv='SECURITY,TECHNICAL',
    )
    self.assertEqual(downgraded_canary['disposition'], 'notification_only')
    self.assertFalse(downgraded_canary['executed'])
    self.assertTrue(downgraded_canary['notified'])

    l3_canary = l3_auto_tools.dispatch_recommendation(
        recommendation_id='CVE-2026-4102',
        action_type='canary_patch_deploy',
        service_tier='tier-2',
        target_ratio=0.10,
        dry_run_passed=True,
        confidence=0.90,
        summary='Patch OpenSSH via L3 canary plan',
        project_id='example-platform-pilot',
        resource_type='gce',
        resource_name='legacy-batch-vm-01',
        categories_csv='SECURITY,TECHNICAL',
    )
    self.assertTrue(l3_canary['executed'])
    self.assertEqual(
        l3_canary['execution_result']['status'], 'canary_plan_recorded'
    )
    self.assertLen(l3_auto_tools.scheduled_patches, 1)

    unfixable = l3_auto_tools.dispatch_recommendation(
        recommendation_id='CVE-2026-4507',
        action_type='publish_admin_report',
        service_tier='tier-1',
        target_ratio=0.10,
        dry_run_passed=True,
        confidence=0.95,
        summary='Unfixable Vertex AI serving CVE',
        project_id='example-analytics-prod',
        resource_type='vertex_ai',
        resource_name='fraud-scoring-endpoint',
        categories_csv='SECURITY,TECHNICAL',
        recommendation='Apply compensating controls and monitor advisories.',
    )
    self.assertEqual(unfixable['disposition'], 'notification_only')
    self.assertFalse(unfixable['executed'])
    self.assertTrue(unfixable['notified'])
    self.assertIn(
        'ml-security@example.com', unfixable['admin_report']['recipients']
    )
    self.assertLen(l3_auto_tools.scheduled_patches, 1)

  def test_security_summary_and_secops_process_api(self):
    api = server.build_fastapi_app(
        autonomy_level=models.AutonomyLevel.L1_PR_COPILOT,
        execution_mode=models.ExecutionMode.NOTIFICATION_ONLY,
        security_mode='memory',
    )
    client = testclient.TestClient(api)

    health = client.get('/healthz').json()
    self.assertEqual(health['security_mode'], 'memory')

    summary_resp = client.get(
        '/v1/security/summary',
        headers=_ADMIN_HEADERS,
        params={
            'scope_type': 'organization',
            'organization_id': models.DEFAULT_ORGANIZATION_ID,
        },
    )
    self.assertEqual(summary_resp.status_code, 200)
    payload = summary_resp.json()
    self.assertEqual(payload['security_mode'], 'memory')
    self.assertGreaterEqual(payload['by_severity']['CRITICAL'], 1)
    self.assertGreaterEqual(payload['by_kind']['posture'], 3)
    self.assertGreaterEqual(payload['exploited_count'], 1)

    proc_resp = client.post(
        '/v1/processes',
        headers=_OPERATOR_HEADERS,
        json={
            'scope_type': 'single_project',
            'project_ids': ['example-platform-pilot'],
            'resource_types': ['gke', 'cloud_sql', 'gce'],
            'workflow': 'secops',
        },
    )
    self.assertEqual(proc_resp.status_code, 201)
    run = proc_resp.json()
    self.assertNotEmpty(run['report_ids'])

    results = client.get(
        '/v1/results',
        headers=_OPERATOR_HEADERS,
        params={'run_id': run['run_id']},
    ).json()['results']
    self.assertContainsSubset(
        {'cve', 'posture'}, {r['category'] for r in results}
    )

    report = client.get(
        f"/v1/reports/{run['report_ids'][0]}", headers=_OPERATOR_HEADERS
    ).json()
    self.assertNotEmpty(report['recommendation'])

  def test_finops_per_service_modules_and_framework_summary(self):
    self.assertCountEqual(
        finops.EVALUATORS_BY_RESOURCE.keys(), models.ALL_RESOURCE_TYPES
    )
    report = self.l0_tools.evaluate_scope_finops(
        scope_type='organization',
        organization_id=models.DEFAULT_ORGANIZATION_ID,
    )
    self.assertEqual(report['pricing_basis'], 'reference_list_estimate_usd')
    self.assertGreater(report['total_estimated_monthly_cost_usd'], 0.0)
    self.assertGreater(report['total_estimated_monthly_savings_usd'], 0.0)
    self.assertLessEqual(
        report['total_estimated_monthly_savings_usd'],
        report['total_estimated_monthly_cost_usd'],
    )
    self.assertCountEqual(
        report['by_service'].keys(),
        ['gke', 'cloud_run', 'cloud_sql', 'gce', 'dataproc', 'vertex_ai'],
    )
    self.assertContainsSubset(
        {
            'Allocation',
            'Workload Optimization',
            'Rate Optimization',
            'Architecting & Workload Placement',
        },
        report['by_capability'].keys(),
    )

    idle_vm = models.CloudResourceSnapshot(
        project_id='example-platform-pilot',
        resource_type=models.ResourceType.GCE,
        location='us-central1-a',
        name='zombie-vm-01',
        tier=models.ServiceTier.NON_PROD,
        state='RUNNING',
        version='debian-12',
        capacity_units=1,
        ready_units=1,
        cpu_provisioned_millicores=4000,
        cpu_p95_millicores=120,
        memory_provisioned_mib=16384,
        memory_p95_mib=1024,
        config=(('machine_type', 'n1-standard-4'),),
        labels=(('cost-center', 'eng'), ('owner', 'sre'), ('env', 'dev')),
    )
    vm_rules = {a.rule_id for a in finops.gce.evaluate(idle_vm)}
    self.assertContainsSubset({'FINOPS-GCE-001', 'FINOPS-GCE-003'}, vm_rules)
    self.assertNotIn('FINOPS-GCE-ALLOC', vm_rules)

    gpu_endpoint = models.CloudResourceSnapshot(
        project_id='example-analytics-prod',
        resource_type=models.ResourceType.VERTEX_AI,
        location='us-central1',
        name='vision-gpu-endpoint',
        tier=models.ServiceTier.TIER_1,
        state='RUNNING',
        version='us-docker.pkg.dev/example/model@sha256:abc',
        capacity_units=2,
        ready_units=2,
        cpu_provisioned_millicores=8000,
        cpu_p95_millicores=6000,
        memory_provisioned_mib=32768,
        memory_p95_mib=24000,
        config=(('machine_type', 'g2-standard-8'), ('accelerator', 'NVIDIA_L4')),
        labels=(('cost-center', 'ml'), ('owner', 'mlops'), ('env', 'prod')),
    )
    gpu_rules = {
        a.rule_id
        for a in finops.vertex_ai.evaluate(
            gpu_endpoint, {'accelerator_duty_cycle_pct': 14.5}
        )
    }
    self.assertIn('FINOPS-VAI-003', gpu_rules)

  def test_smoke_detector_trend_spike_and_healthy_filtering(self):
    report = self.l0_tools.run_smoke_detector(
        scope_type='organization',
        organization_id=models.DEFAULT_ORGANIZATION_ID,
        horizon_hours=24.0,
    )
    self.assertEqual(report['telemetry_mode'], 'memory')
    self.assertEqual(report['monitored_series_count'], 7)
    self.assertEqual(report['imminent_count'], 2)
    self.assertEqual(report['warning_count'], 4)
    by_resource = {f['resource_name']: f for f in report['forecasts']}
    self.assertNotIn('legacy-batch-vm-01', by_resource)
    self.assertEqual(by_resource['checkout-api']['status'], 'critical_imminent')
    self.assertLess(by_resource['checkout-api']['time_to_breach_hours'], 4.0)
    self.assertEqual(
        by_resource['orders-pg-primary']['status'], 'warning_trending'
    )
    self.assertEqual(
        by_resource['billing-webhook-svc']['status'], 'warning_trending'
    )
    self.assertEqual(
        by_resource['fraud-scoring-endpoint']['status'], 'critical_imminent'
    )
    self.assertGreaterEqual(
        by_resource['fraud-scoring-endpoint']['z_score'], 3.5
    )

    with_healthy = self.l0_tools.run_smoke_detector(
        scope_type='organization',
        organization_id=models.DEFAULT_ORGANIZATION_ID,
        include_healthy=True,
    )
    self.assertEqual(with_healthy['forecast_count'], 7)

    flat = models.MetricSeries(
        project_id='example-platform-pilot',
        resource_type=models.ResourceType.GCE,
        location='us-central1-a',
        resource_name='flat-vm',
        tier=models.ServiceTier.TIER_2,
        metric_name='cpu_utilization_pct',
        unit='%',
        offset_hours=(-3.0, -2.0, -1.0, 0.0),
        values=(20.0, 20.0, 20.0, 20.0),
    )
    flat_fc = smoke_detector.forecast_series(flat)
    self.assertEqual(flat_fc.status, 'healthy')
    self.assertIsNone(flat_fc.time_to_breach_hours)

  def test_finops_and_smoke_detector_api_and_workflow(self):
    api = server.build_fastapi_app(
        autonomy_level=models.AutonomyLevel.L1_PR_COPILOT,
        execution_mode=models.ExecutionMode.NOTIFICATION_ONLY,
        telemetry_mode='memory',
    )
    client = testclient.TestClient(api)
    self.assertEqual(client.get('/healthz').json()['telemetry_mode'], 'memory')

    fin_resp = client.get(
        '/v1/finops/summary',
        headers=_ADMIN_HEADERS,
        params={
            'scope_type': 'organization',
            'organization_id': models.DEFAULT_ORGANIZATION_ID,
        },
    )
    self.assertEqual(fin_resp.status_code, 200)
    self.assertGreater(fin_resp.json()['assessment_count'], 5)

    smk_resp = client.get(
        '/v1/smoke-detector/forecast',
        headers=_ADMIN_HEADERS,
        params={
            'scope_type': 'organization',
            'organization_id': models.DEFAULT_ORGANIZATION_ID,
            'horizon_hours': 24,
        },
    )
    self.assertEqual(smk_resp.status_code, 200)
    self.assertEqual(smk_resp.json()['imminent_count'], 2)

    dry_run = client.post(
        '/v1/processes',
        headers=_OPERATOR_HEADERS,
        json={
            'scope_type': 'single_project',
            'project_ids': ['example-platform-pilot'],
            'resource_types': ['gke', 'cloud_sql', 'gce'],
            'workflow': 'smoke_detector',
            'execution_mode': 'dry_run',
            'horizon_hours': 24,
        },
    )
    self.assertEqual(dry_run.status_code, 201)
    dry_report = client.get(
        f"/v1/reports/{dry_run.json()['report_ids'][0]}",
        headers=_OPERATOR_HEADERS,
    ).json()
    self.assertEqual(dry_report['delivery_status'], 'simulated_dry_run')

    notify_run = client.post(
        '/v1/processes',
        headers=_OPERATOR_HEADERS,
        json={
            'scope_type': 'single_project',
            'project_ids': ['example-platform-pilot'],
            'resource_types': ['gke', 'cloud_sql'],
            'workflow': 'smoke_detector',
        },
    )
    self.assertEqual(notify_run.status_code, 201)
    self.assertLen(notify_run.json()['report_ids'], 2)
    results = client.get(
        '/v1/results',
        headers=_OPERATOR_HEADERS,
        params={'run_id': notify_run.json()['run_id'], 'category': 'smoke_detector'},
    ).json()['results']
    self.assertLen(results, 2)

  def test_folder_scope_cloud_run_and_cai_gke_discovery_without_cluster_config(
      self,
  ):
    folder = self.l0_tools.resolve_scope_projects(
        scope_type='folder',
        folder_id=f'folders/{models.DEFAULT_FOLDER_ID}',
    )
    self.assertEqual(folder['folder_id'], models.DEFAULT_FOLDER_ID)
    self.assertEqual(
        folder['project_ids'],
        ('example-platform-pilot', 'example-payments-prod'),
    )

    run_snaps = self.l0_tools.get_unified_resources(
        project_id='example-platform-pilot',
        resource_types=(models.ResourceType.CLOUD_RUN,),
    )
    self.assertLen(run_snaps, 1)
    finops_rules = {a.rule_id for a in finops.cloud_run.evaluate(run_snaps[0])}
    self.assertContainsSubset(
        {'FINOPS-RUN-001', 'FINOPS-RUN-002', 'FINOPS-RUN-003', 'FINOPS-RUN-ALLOC'},
        finops_rules,
    )
    posture_ids = {
        f['finding_id'] for f in security.evaluate_posture_baselines(run_snaps)
    }
    self.assertContainsSubset(
        {'POSTURE-RUN-001', 'POSTURE-RUN-002', 'POSTURE-RUN-003'},
        posture_ids,
    )

    # Verify GKE clusters are discovered automatically from Cloud Asset
    # Inventory without needing any pre-configured GKE cluster or kubeconfig.
    class _FakeCaiGkeSource(cloud_resources.GcpCloudAssetDataSource):

      def get_resources(
          self,
          project_id: str,
          resource_types: tuple[models.ResourceType, ...] = (
              models.ALL_RESOURCE_TYPES
          ),
          location: str = '',
      ) -> tuple[models.CloudResourceSnapshot, ...]:
        del location
        if models.ResourceType.GKE not in resource_types:
          return ()
        return (
            models.CloudResourceSnapshot(
                project_id=project_id,
                resource_type=models.ResourceType.GKE,
                location='us-central1',
                name='discovered-gke-cluster',
                tier=models.ServiceTier.TIER_1,
                state='RUNNING',
                version='1.30.4-gke.1000',
                capacity_units=1,
                ready_units=1,
                cpu_provisioned_millicores=0,
                cpu_p95_millicores=0,
                memory_provisioned_mib=0,
                memory_p95_mib=0,
            ),
        )

    cai_toolset = gke_tools.GkeDay2Toolset(
        data_source=self.data_source,
        policy_gate=self.l0_gate,
        resource_data_source=_FakeCaiGkeSource(),
    )
    discovered = cai_toolset.get_unified_resources(
        project_id='example-platform-pilot',
        resource_types=(models.ResourceType.GKE,),
    )
    self.assertEqual([s.name for s in discovered], ['discovered-gke-cluster'])

    api = server.build_fastapi_app(
        autonomy_level=models.AutonomyLevel.L0_OBSERVER,
        execution_mode=models.ExecutionMode.NOTIFICATION_ONLY,
    )
    client = testclient.TestClient(api)
    preview = client.get(
        '/v1/scope/preview',
        headers=_ADMIN_HEADERS,
        params={
            'scope_type': 'folder',
            'folder_id': models.DEFAULT_FOLDER_ID,
        },
    )
    self.assertEqual(preview.status_code, 200)
    self.assertEqual(preview.json()['project_count'], 2)

    proc = client.post(
        '/v1/processes',
        headers=_ADMIN_HEADERS,
        json={
            'scope_type': 'folder',
            'folder_id': models.DEFAULT_FOLDER_ID,
            'resource_types': ['cloud_run'],
            'workflow': 'full_audit',
        },
    )
    self.assertEqual(proc.status_code, 201)
    self.assertEqual(proc.json()['folder_id'], models.DEFAULT_FOLDER_ID)
    self.assertNotEmpty(proc.json()['report_ids'])

  def test_org_project_discovery_and_checkbox_selection(self):
    api = server.build_fastapi_app(
        autonomy_level=models.AutonomyLevel.L0_OBSERVER,
        execution_mode=models.ExecutionMode.DRY_RUN,
    )
    client = testclient.TestClient(api)

    resp = client.get(
        '/v1/projects',
        headers=_ADMIN_HEADERS,
        params={'organization_id': models.DEFAULT_ORGANIZATION_ID},
    )
    self.assertEqual(resp.status_code, 200)
    body = resp.json()
    self.assertEqual(body['organization_id'], models.DEFAULT_ORGANIZATION_ID)
    org_ids = [p['project_id'] for p in body['projects']]
    self.assertEqual(
        org_ids,
        [
            'example-analytics-prod',
            'example-payments-prod',
            'example-platform-pilot',
        ],
    )
    self.assertEqual(body['selected_project_ids'], ['example-platform-pilot'])

    unknown = client.get(
        '/v1/projects',
        headers=_ADMIN_HEADERS,
        params={'organization_id': '999999999999'},
    )
    self.assertEqual(unknown.status_code, 422)

    # Non-admin operator sees only their assigned projects from the org list.
    op_resp = client.get(
        '/v1/projects',
        headers=_OPERATOR_HEADERS,
        params={'organization_id': models.DEFAULT_ORGANIZATION_ID},
    )
    self.assertEqual(op_resp.status_code, 200)
    self.assertEqual(
        [p['project_id'] for p in op_resp.json()['projects']],
        ['example-platform-pilot'],
    )

    # Admin checks a subset of organization projects to include in the solution.
    patch = client.patch(
        '/v1/settings',
        headers=_ADMIN_HEADERS,
        json={
            'scope_type': 'multi_project',
            'organization_id': models.DEFAULT_ORGANIZATION_ID,
            'target_project_ids': [
                'example-platform-pilot',
                'example-analytics-prod',
            ],
        },
    )
    self.assertEqual(patch.status_code, 200)
    self.assertEqual(patch.json()['scope_type'], 'multi_project')
    self.assertEqual(
        patch.json()['organization_id'], models.DEFAULT_ORGANIZATION_ID
    )

    after = client.get(
        '/v1/projects',
        headers=_ADMIN_HEADERS,
        params={'organization_id': models.DEFAULT_ORGANIZATION_ID},
    )
    self.assertEqual(after.status_code, 200)
    by_id = {p['project_id']: p['selected'] for p in after.json()['projects']}
    self.assertTrue(by_id['example-platform-pilot'])
    self.assertTrue(by_id['example-analytics-prod'])
    self.assertFalse(by_id['example-payments-prod'])


if __name__ == '__main__':
  absltest.main()
