"""Unit tests for GKE tools, Essential Contacts, ADK graph, and web API."""

from __future__ import annotations

import json

from absl.testing import absltest
from fastapi import testclient
from google.adk import agents as adk_agents

from gke_day2_platform import agents as day2_agents
from gke_day2_platform import contacts
from gke_day2_platform import gke_tools
from gke_day2_platform import guardrails
from gke_day2_platform import models
from gke_day2_platform import server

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
    self.assertLen(run['report_ids'], 1)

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
    rem_id = rems[0]['remediation_id']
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
        ['gke', 'cloud_sql', 'gce', 'dataproc', 'vertex_ai'],
    )

    security = self.l0_tools.evaluate_scope_security(
        scope_type='organization',
        organization_id=models.DEFAULT_ORGANIZATION_ID,
    )
    self.assertCountEqual(
        {f['resource_type'] for f in security['findings']},
        ['gke', 'cloud_sql', 'gce', 'dataproc', 'vertex_ai'],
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


if __name__ == '__main__':
  absltest.main()
