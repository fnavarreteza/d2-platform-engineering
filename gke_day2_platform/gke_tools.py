"""GKE Day-2 tools and cluster adapters for Gemini + ADK agents."""

from __future__ import annotations

import dataclasses
import datetime
import json
from typing import Protocol
import uuid

from absl import logging
from kubernetes import client as k8s_client
from kubernetes import config as k8s_config

from gke_day2_platform import cloud_resources
from gke_day2_platform import contacts
from gke_day2_platform import finops
from gke_day2_platform import guardrails
from gke_day2_platform import models
from gke_day2_platform import security
from gke_day2_platform import smoke_detector

JsonScalar = str | int | float | bool | None
JsonDict = dict[str, JsonScalar]


class AdminNotifier(Protocol):
  """Sink interface for fan-out report delivery to project Essential Contacts."""

  def notify(self, report: models.AdminReportDict) -> None:
    """Delivers a structured recommendation report to resolved recipients."""


class InMemoryAdminNotifier:
  """In-memory report sink for local runs and unit testing."""

  def __init__(self) -> None:
    self.reports: list[models.AdminReportDict] = []

  def notify(self, report: models.AdminReportDict) -> None:
    self.reports.append(report)
    logging.info(
        'EssentialContactsReportPublished id=%s project=%s rec=%s '
        'disposition=%s categories=%s recipients=%s',
        report['report_id'],
        report['project_id'],
        report['recommendation_id'],
        report['disposition'],
        ','.join(report['contact_categories']),
        ','.join(report['recipients']),
    )


class ClusterDataSource(Protocol):
  """Interface for reading GKE deployments, telemetry, and vulnerabilities."""

  def get_deployments(
      self, cluster: str, namespace: str
  ) -> tuple[models.GkeDeploymentSnapshot, ...]:
    """Returns GKE Deployment snapshots for the given cluster and namespace."""

  def get_metrics(
      self, cluster: str, namespace: str, deployment: str
  ) -> JsonDict:
    """Returns latency, error rate, and saturation metrics."""

  def get_recent_logs(
      self, cluster: str, namespace: str, deployment: str
  ) -> tuple[str, ...]:
    """Returns recent warning/error log lines for the deployment."""

  def get_recent_rollouts(
      self, cluster: str, namespace: str
  ) -> tuple[JsonDict, ...]:
    """Returns recent deployment revisions and Git commit metadata."""

  def get_cves(
      self, cluster: str, namespace: str
  ) -> tuple[models.RawCveInput, ...]:
    """Returns container vulnerability records for workloads in namespace."""


class InMemoryClusterDataSource:
  """Deterministic multi-project cluster data source for testing and demos."""

  def __init__(
      self,
      deployments: tuple[models.GkeDeploymentSnapshot, ...] = (),
      cves: tuple[models.RawCveInput, ...] = (),
  ) -> None:
    self.deployments = deployments or _default_sample_deployments()
    self.cves = cves or _default_sample_cves()
    self.created_prs: list[models.PrProposalDict] = []

  def list_project_clusters(self) -> dict[str, tuple[str, ...]]:
    """Returns known cluster names grouped by GCP project ID."""
    grouped: dict[str, set[str]] = {}
    for dep in self.deployments:
      grouped.setdefault(dep.project_id, set()).add(dep.cluster)
    return {proj: tuple(sorted(clusters)) for proj, clusters in grouped.items()}

  def get_deployments(
      self, cluster: str, namespace: str
  ) -> tuple[models.GkeDeploymentSnapshot, ...]:
    return tuple(
        d
        for d in self.deployments
        if d.cluster == cluster and (not namespace or d.namespace == namespace)
    )

  def get_metrics(
      self, cluster: str, namespace: str, deployment: str
  ) -> JsonDict:
    return {
        'cluster': cluster,
        'namespace': namespace,
        'deployment': deployment,
        'p99_latency_ms': 420.0 if deployment == 'checkout-api' else 85.0,
        'http_5xx_rate': 0.032 if deployment == 'checkout-api' else 0.001,
        'cpu_throttling_pct': 18.5 if deployment == 'checkout-api' else 1.2,
    }

  def get_recent_logs(
      self, cluster: str, namespace: str, deployment: str
  ) -> tuple[str, ...]:
    del cluster, namespace
    if deployment == 'checkout-api':
      return (
          'ERROR upstream payment-gw timeout after 300ms',
          'WARN OOMKilled risk: container memory at 89% of limit',
      )
    return ('INFO healthcheck ok',)

  def get_recent_rollouts(
      self, cluster: str, namespace: str
  ) -> tuple[JsonDict, ...]:
    return (
        {
            'cluster': cluster,
            'namespace': namespace,
            'deployment': 'checkout-api',
            'revision': '42',
            'git_sha': 'a1b2c3d',
            'author': 'ci-bot',
        },
    )

  def get_cves(
      self, cluster: str, namespace: str
  ) -> tuple[models.RawCveInput, ...]:
    return tuple(
        c
        for c in self.cves
        if c['cluster'] == cluster
        and (not namespace or c['namespace'] == namespace)
    )


class KubernetesClusterDataSource:
  """Live read-only GKE adapter backed by the official Kubernetes client."""

  def __init__(
      self,
      use_in_cluster: bool = False,
      default_project_id: str = models.DEFAULT_PROJECT_ID,
  ) -> None:
    self.use_in_cluster = use_in_cluster
    self.default_project_id = default_project_id
    self._apps_v1: k8s_client.AppsV1Api | None = None
    self._core_v1: k8s_client.CoreV1Api | None = None

  def _ensure_clients(
      self,
  ) -> tuple[k8s_client.AppsV1Api, k8s_client.CoreV1Api]:
    if self._apps_v1 is None or self._core_v1 is None:
      if self.use_in_cluster:
        k8s_config.load_incluster_config()
      else:
        k8s_config.load_kube_config()
      self._apps_v1 = k8s_client.AppsV1Api()
      self._core_v1 = k8s_client.CoreV1Api()
    return self._apps_v1, self._core_v1

  def get_deployments(
      self, cluster: str, namespace: str
  ) -> tuple[models.GkeDeploymentSnapshot, ...]:
    apps_v1, _ = self._ensure_clients()
    resp = (
        apps_v1.list_namespaced_deployment(namespace=namespace)
        if namespace
        else apps_v1.list_deployment_for_all_namespaces()
    )
    snapshots: list[models.GkeDeploymentSnapshot] = []
    for item in resp.items:
      labels = item.metadata.labels or {}
      tier_raw = labels.get(
          'platform.example.com/tier', models.ServiceTier.TIER_2.value
      )
      try:
        tier = models.ServiceTier(tier_raw)
      except ValueError:
        tier = models.ServiceTier.TIER_2
      containers = item.spec.template.spec.containers or []
      first_image = containers[0].image if containers else 'unknown'
      requests = (
          containers[0].resources.requests
          if containers and containers[0].resources
          else {}
      ) or {}
      cpu_req = _parse_cpu_millicores(str(requests.get('cpu', '250m')))
      mem_req = _parse_memory_mib(str(requests.get('memory', '256Mi')))
      snapshots.append(
          models.GkeDeploymentSnapshot(
              project_id=labels.get(
                  'platform.example.com/project-id', self.default_project_id
              ),
              cluster=cluster,
              namespace=item.metadata.namespace or namespace,
              name=item.metadata.name or 'unknown',
              tier=tier,
              replicas_desired=int(item.spec.replicas or 0),
              replicas_ready=int(item.status.ready_replicas or 0),
              image=first_image,
              cpu_request_millicores=cpu_req,
              cpu_p95_millicores=cpu_req,
              memory_request_mib=mem_req,
              memory_p95_mib=mem_req,
              labels=tuple(sorted(labels.items())),
          )
      )
    return tuple(snapshots)

  def get_metrics(
      self, cluster: str, namespace: str, deployment: str
  ) -> JsonDict:
    logging.info(
        'Fetching live Cloud Monitoring summary for %s/%s/%s',
        cluster,
        namespace,
        deployment,
    )
    return {
        'cluster': cluster,
        'namespace': namespace,
        'deployment': deployment,
        'source': 'cloud_monitoring_stub',
    }

  def get_recent_logs(
      self, cluster: str, namespace: str, deployment: str
  ) -> tuple[str, ...]:
    del cluster
    _, core_v1 = self._ensure_clients()
    events = core_v1.list_namespaced_event(namespace=namespace)
    lines = [
        f'{ev.type} {ev.reason}: {ev.message}'
        for ev in events.items
        if ev.involved_object and deployment in (ev.involved_object.name or '')
    ]
    return tuple(lines[:20])

  def get_recent_rollouts(
      self, cluster: str, namespace: str
  ) -> tuple[JsonDict, ...]:
    apps_v1, _ = self._ensure_clients()
    rs_list = apps_v1.list_namespaced_replica_set(namespace=namespace)
    rollouts: list[JsonDict] = []
    for rs in rs_list.items[:10]:
      annotations = rs.metadata.annotations or {}
      rollouts.append({
          'cluster': cluster,
          'namespace': namespace,
          'replicaset': rs.metadata.name or '',
          'revision': annotations.get('deployment.kubernetes.io/revision', ''),
      })
    return tuple(rollouts)

  def get_cves(
      self, cluster: str, namespace: str
  ) -> tuple[models.RawCveInput, ...]:
    del cluster, namespace
    return ()


class GkeDay2Toolset:
  """Typed Day-2 operations exposed as ADK tools for GKE Deployments."""

  def __init__(
      self,
      data_source: ClusterDataSource,
      policy_gate: guardrails.PolicyGate,
      admin_notifier: AdminNotifier | None = None,
      contacts_resolver: contacts.EssentialContactsResolver | None = None,
      default_project_id: str = models.DEFAULT_PROJECT_ID,
      resource_data_source: (
          cloud_resources.CloudResourceDataSource | None
      ) = None,
      scope_resolver: cloud_resources.ProjectScopeResolver | None = None,
      security_scanner: security.SecurityScanner | None = None,
      security_mode: str = 'memory',
      metric_series_provider: (
          smoke_detector.MetricSeriesProvider | None
      ) = None,
      telemetry_mode: str = 'memory',
  ) -> None:
    self.data_source = data_source
    self.policy_gate = policy_gate
    self.admin_notifier: AdminNotifier = (
        admin_notifier or InMemoryAdminNotifier()
    )
    self.contacts_resolver: contacts.EssentialContactsResolver = (
        contacts_resolver or contacts.InMemoryEssentialContactsResolver()
    )
    self.resource_data_source: cloud_resources.CloudResourceDataSource = (
        resource_data_source
        or cloud_resources.InMemoryCloudResourceDataSource()
    )
    self.scope_resolver: cloud_resources.ProjectScopeResolver = (
        scope_resolver or cloud_resources.InMemoryProjectScopeResolver()
    )
    self.security_scanner: security.SecurityScanner = (
        security_scanner or security.PostureBaselineScanner()
    )
    self.security_mode = security_mode
    self.metric_series_provider: smoke_detector.MetricSeriesProvider = (
        metric_series_provider or smoke_detector.InMemoryMetricSeriesProvider()
    )
    self.telemetry_mode = telemetry_mode
    self.default_project_id = default_project_id
    self.proposed_prs: list[models.PrProposalDict] = []
    self.scheduled_patches: list[models.PatchPlanDict] = []
    self.admin_reports: list[models.AdminReportDict] = []

  def _gke_snapshots_as_resources(
      self, project_id: str, cluster_name: str = '', namespace: str = ''
  ) -> tuple[models.CloudResourceSnapshot, ...]:
    clusters: tuple[str, ...]
    if cluster_name:
      clusters = (cluster_name,)
    elif isinstance(self.data_source, InMemoryClusterDataSource):
      clusters = self.data_source.list_project_clusters().get(project_id, ())
    else:
      return ()
    results: list[models.CloudResourceSnapshot] = []
    for cluster in clusters:
      for dep in self.data_source.get_deployments(cluster, namespace):
        if dep.project_id != project_id:
          continue
        results.append(
            models.CloudResourceSnapshot(
                project_id=dep.project_id,
                resource_type=models.ResourceType.GKE,
                location=f'{dep.cluster}/{dep.namespace}',
                name=dep.name,
                tier=dep.tier,
                state=(
                    'RUNNING'
                    if dep.replicas_ready >= dep.replicas_desired
                    else 'DEGRADED'
                ),
                version=dep.image,
                capacity_units=dep.replicas_desired,
                ready_units=dep.replicas_ready,
                cpu_provisioned_millicores=dep.cpu_request_millicores,
                cpu_p95_millicores=dep.cpu_p95_millicores,
                memory_provisioned_mib=dep.memory_request_mib,
                memory_p95_mib=dep.memory_p95_mib,
                config=(('cluster', dep.cluster), ('namespace', dep.namespace)),
                labels=dep.labels,
            )
        )
    return tuple(results)

  def _gke_cves_as_findings(
      self, project_id: str, cluster_name: str = '', namespace: str = ''
  ) -> tuple[models.RawSecurityFinding, ...]:
    clusters: tuple[str, ...]
    if cluster_name:
      clusters = (cluster_name,)
    elif isinstance(self.data_source, InMemoryClusterDataSource):
      clusters = self.data_source.list_project_clusters().get(project_id, ())
    else:
      return ()
    findings: list[models.RawSecurityFinding] = []
    for cluster in clusters:
      for item in self.data_source.get_cves(cluster, namespace):
        if item['project_id'] != project_id:
          continue
        findings.append({
            'project_id': item['project_id'],
            'resource_type': models.ResourceType.GKE.value,
            'location': f"{item['cluster']}/{item['namespace']}",
            'resource_name': item['deployment'],
            'finding_id': item['cve_id'],
            'tier': item['tier'],
            'cvss_score': item['cvss_score'],
            'internet_exposed': item['internet_exposed'],
            'fix_available': item['fix_available'],
            'summary': (
                f"Container vulnerability {item['cve_id']} on "
                f"{item['deployment']}."
            ),
        })
    return tuple(findings)

  def get_unified_resources(
      self,
      project_id: str,
      resource_types: tuple[models.ResourceType, ...] = (
          models.ALL_RESOURCE_TYPES
      ),
      location: str = '',
      cluster_name: str = '',
      namespace: str = '',
  ) -> tuple[models.CloudResourceSnapshot, ...]:
    """Returns unified snapshots across all supported GCP services."""
    items: list[models.CloudResourceSnapshot] = []
    if models.ResourceType.GKE in resource_types:
      if isinstance(
          self.resource_data_source, cloud_resources.GcpCloudAssetDataSource
      ):
        cai_gke = self.resource_data_source.get_resources(
            project_id=project_id,
            resource_types=(models.ResourceType.GKE,),
            location=location,
        )
        if cluster_name:
          cai_gke = tuple(s for s in cai_gke if s.name == cluster_name)
        items.extend(cai_gke)
      else:
        gke_items = self._gke_snapshots_as_resources(
            project_id, cluster_name, namespace
        )
        if not gke_items:
          gke_items = self.resource_data_source.get_resources(
              project_id=project_id,
              resource_types=(models.ResourceType.GKE,),
              location=location,
          )
        items.extend(gke_items)
    non_gke = tuple(rt for rt in resource_types if rt != models.ResourceType.GKE)
    if non_gke:
      items.extend(
          self.resource_data_source.get_resources(
              project_id=project_id, resource_types=non_gke, location=location
          )
      )
    return tuple(items)

  def resolve_scope_projects(
      self,
      scope_type: str = 'single_project',
      project_ids_csv: str = '',
      folder_id: str = '',
      organization_id: str = '',
  ) -> models.ScopeResolutionReport:
    """Expands projects, folder, or organization scope to active project IDs."""
    parsed_type = models.ScopeType(scope_type)
    raw_ids = tuple(p.strip() for p in project_ids_csv.split(',') if p.strip())
    if parsed_type == models.ScopeType.SINGLE_PROJECT and not raw_ids:
      raw_ids = (self.default_project_id,)
    scope = models.EvaluationScope(
        scope_type=parsed_type,
        project_ids=raw_ids,
        folder_id=folder_id,
        organization_id=organization_id,
    )
    resolved = self.scope_resolver.resolve_projects(scope)
    return {
        'scope_type': parsed_type.value,
        'folder_id': cloud_resources.normalize_folder_id(folder_id),
        'organization_id': cloud_resources.normalize_organization_id(
            organization_id
        ),
        'project_count': len(resolved),
        'project_ids': resolved,
    }

  def list_cloud_resources(
      self,
      project_id: str = '',
      resource_types_csv: str = '',
      location: str = '',
  ) -> models.CloudResourceListReport:
    """Lists GKE, Cloud SQL, GCE, Dataproc, and Vertex AI resources."""
    resolved_project = project_id.strip() or self.default_project_id
    res_types = cloud_resources.parse_resource_types(
        resource_types_csv.split(',') if resource_types_csv.strip() else None
    )
    snapshots = self.get_unified_resources(
        project_id=resolved_project,
        resource_types=res_types,
        location=location,
    )
    return {
        'project_id': resolved_project,
        'resource_types': tuple(rt.value for rt in res_types),
        'count': len(snapshots),
        'resources': [_snapshot_to_dict(s) for s in snapshots],
    }

  def detect_resource_drift(
      self,
      project_id: str,
      resource_type: str,
      desired_specs_json: str,
      location: str = '',
  ) -> models.ResourceDriftReport:
    """Compares desired JSON specs against live GCP resource snapshots."""
    res_type = models.ResourceType(resource_type)
    desired_items = json.loads(desired_specs_json)
    live_by_name = {
        r.name: r
        for r in self.get_unified_resources(
            project_id=project_id,
            resource_types=(res_type,),
            location=location,
        )
    }
    findings: list[models.ResourceDriftFinding] = []
    for item in desired_items:
      name = str(item['name'])
      live = live_by_name.get(name)
      if live is None:
        findings.append(
            models.ResourceDriftFinding(
                project_id=project_id,
                resource_type=res_type,
                location=location or 'any',
                resource_name=name,
                field='resource',
                desired_value='present',
                live_value='missing',
                severity='high',
            )
        )
        continue
      if 'version' in item and str(item['version']) != live.version:
        findings.append(
            models.ResourceDriftFinding(
                project_id=project_id,
                resource_type=res_type,
                location=live.location,
                resource_name=name,
                field='version',
                desired_value=str(item['version']),
                live_value=live.version,
                severity='high',
            )
        )
      if (
          'capacity_units' in item
          and int(item['capacity_units']) != live.capacity_units
      ):
        findings.append(
            models.ResourceDriftFinding(
                project_id=project_id,
                resource_type=res_type,
                location=live.location,
                resource_name=name,
                field='capacity_units',
                desired_value=str(item['capacity_units']),
                live_value=str(live.capacity_units),
                severity='medium',
            )
        )
      live_cfg = dict(live.config)
      for key, desired_val in dict(item.get('config') or {}).items():
        live_val = live_cfg.get(str(key), 'unset')
        if str(desired_val) != str(live_val):
          findings.append(
              models.ResourceDriftFinding(
                  project_id=project_id,
                  resource_type=res_type,
                  location=live.location,
                  resource_name=name,
                  field=f'config.{key}',
                  desired_value=str(desired_val),
                  live_value=str(live_val),
                  severity='high' if key == 'public_ip' else 'medium',
              )
          )
    return {
        'project_id': project_id,
        'resource_type': res_type.value,
        'location': location or 'all',
        'drift_count': len(findings),
        'findings': [_resource_finding_to_dict(f) for f in findings],
    }

  def query_resource_metrics(
      self,
      project_id: str,
      resource_type: str,
      location: str,
      resource_name: str,
  ) -> JsonDict:
    """Queries latency, error rate, and saturation for any supported service."""
    res_type = models.ResourceType(resource_type)
    if res_type == models.ResourceType.GKE and '/' in location:
      cluster, namespace = location.split('/', 1)
      metrics = self.data_source.get_metrics(cluster, namespace, resource_name)
      return {
          **metrics,
          'project_id': project_id,
          'resource_type': res_type.value,
          'error_rate': metrics.get('http_5xx_rate', 0.0),
      }
    return self.resource_data_source.get_resource_metrics(
        project_id, res_type, location, resource_name
    )

  def query_resource_logs(
      self,
      project_id: str,
      resource_type: str,
      location: str,
      resource_name: str,
  ) -> dict[str, object]:
    """Fetches warning/error log snippets for any supported GCP service."""
    res_type = models.ResourceType(resource_type)
    if res_type == models.ResourceType.GKE and '/' in location:
      cluster, namespace = location.split('/', 1)
      lines = self.data_source.get_recent_logs(
          cluster, namespace, resource_name
      )
    else:
      lines = self.resource_data_source.get_resource_logs(
          project_id, res_type, location, resource_name
      )
    return {
        'project_id': project_id,
        'resource_type': res_type.value,
        'location': location,
        'resource_name': resource_name,
        'log_lines': list(lines),
    }

  def evaluate_scope_finops(
      self,
      scope_type: str = 'single_project',
      project_ids_csv: str = '',
      folder_id: str = '',
      organization_id: str = '',
      resource_types_csv: str = '',
  ) -> models.ScopeFinOpsReport:
    """Runs per-service FinOps Foundation evaluations across scoped assets."""
    scope_report = self.resolve_scope_projects(
        scope_type=scope_type,
        project_ids_csv=project_ids_csv,
        folder_id=folder_id,
        organization_id=organization_id,
    )
    res_types = cloud_resources.parse_resource_types(
        resource_types_csv.split(',') if resource_types_csv.strip() else None
    )
    all_snapshots: list[models.CloudResourceSnapshot] = []
    metrics_by_key: dict[tuple[str, str, str], JsonDict] = {}
    recs: list[models.ResourceFinOpsRecommendation] = []
    for project_id in scope_report['project_ids']:
      for snap in self.get_unified_resources(project_id, res_types):
        all_snapshots.append(snap)
        metrics_by_key[(snap.project_id, snap.resource_type.value, snap.name)] = (
            self.query_resource_metrics(
                snap.project_id,
                snap.resource_type.value,
                snap.location,
                snap.name,
            )
        )
        computed = _compute_rightsizing_totals(
            units=snap.capacity_units,
            cpu_req=snap.cpu_provisioned_millicores,
            cpu_p95=snap.cpu_p95_millicores,
            mem_req=snap.memory_provisioned_mib,
            mem_p95=snap.memory_p95_mib,
        )
        if computed is None:
          continue
        cur_cpu, rec_cpu, cur_mem, rec_mem, cpu_pct, mem_pct = computed
        recs.append(
            models.ResourceFinOpsRecommendation(
                project_id=snap.project_id,
                resource_type=snap.resource_type,
                location=snap.location,
                resource_name=snap.name,
                tier=snap.tier,
                current_cpu_millicores=cur_cpu,
                recommended_cpu_millicores=rec_cpu,
                current_memory_mib=cur_mem,
                recommended_memory_mib=rec_mem,
                estimated_cpu_savings_pct=cpu_pct,
                estimated_memory_savings_pct=mem_pct,
            )
        )
    assessments = finops.evaluate_snapshots(all_snapshots, metrics_by_key)
    (
        total_cost,
        total_savings,
        compliance_pct,
        by_service,
        by_domain,
        by_capability,
    ) = finops.summarize_assessments(all_snapshots, assessments)
    return {
        'project_ids': scope_report['project_ids'],
        'resource_types': tuple(rt.value for rt in res_types),
        'pricing_basis': finops.PRICING_BASIS,
        'recommendation_count': len(recs),
        'recommendations': [_resource_finding_to_dict(r) for r in recs],
        'assessment_count': len(assessments),
        'assessments': [_resource_finding_to_dict(a) for a in assessments],
        'total_estimated_monthly_cost_usd': total_cost,
        'total_estimated_monthly_savings_usd': total_savings,
        'allocation_compliance_pct': compliance_pct,
        'by_service': by_service,
        'by_domain': by_domain,
        'by_capability': by_capability,
    }

  def run_smoke_detector(
      self,
      scope_type: str = 'single_project',
      project_ids_csv: str = '',
      folder_id: str = '',
      organization_id: str = '',
      resource_types_csv: str = '',
      horizon_hours: float = smoke_detector.DEFAULT_HORIZON_HOURS,
      include_healthy: bool = False,
  ) -> models.ScopeForecastReport:
    """Forecasts emerging SLO/infrastructure risks from recent metric series."""
    if horizon_hours <= 0.0:
      raise ValueError('horizon_hours must be > 0.')
    scope_report = self.resolve_scope_projects(
        scope_type=scope_type,
        project_ids_csv=project_ids_csv,
        folder_id=folder_id,
        organization_id=organization_id,
    )
    res_types = cloud_resources.parse_resource_types(
        resource_types_csv.split(',') if resource_types_csv.strip() else None
    )
    series_list: list[models.MetricSeries] = []
    for project_id in scope_report['project_ids']:
      snapshots = self.get_unified_resources(project_id, res_types)
      series_list.extend(
          self.metric_series_provider.list_series(
              project_id=project_id,
              resource_types=res_types,
              snapshots=snapshots,
          )
      )
    forecasts, monitored_count, by_status, by_service = (
        smoke_detector.evaluate_series(
            series_list,
            horizon_hours=horizon_hours,
            include_healthy=include_healthy,
        )
    )
    return {
        'project_ids': scope_report['project_ids'],
        'resource_types': tuple(rt.value for rt in res_types),
        'telemetry_mode': self.telemetry_mode,
        'horizon_hours': horizon_hours,
        'monitored_series_count': monitored_count,
        'forecast_count': len(forecasts),
        'imminent_count': by_status['critical_imminent'],
        'warning_count': by_status['warning_trending'],
        'watch_count': by_status['watch'],
        'by_status': by_status,
        'by_service': by_service,
        'forecasts': [_resource_finding_to_dict(f) for f in forecasts],
    }

  def evaluate_scope_security(
      self,
      scope_type: str = 'single_project',
      project_ids_csv: str = '',
      folder_id: str = '',
      organization_id: str = '',
      resource_types_csv: str = '',
  ) -> models.ScopeSecurityReport:
    """Runs CVE analysis, posture checks, and recommendation ranking."""
    scope_report = self.resolve_scope_projects(
        scope_type=scope_type,
        project_ids_csv=project_ids_csv,
        folder_id=folder_id,
        organization_id=organization_id,
    )
    res_types = cloud_resources.parse_resource_types(
        resource_types_csv.split(',') if resource_types_csv.strip() else None
    )
    raw_items: list[models.RawSecurityFinding] = []
    for project_id in scope_report['project_ids']:
      snapshots = self.get_unified_resources(project_id, res_types)
      raw_items.extend(
          self.security_scanner.scan_project(project_id, res_types, snapshots)
      )
      if self.security_mode == 'memory':
        if models.ResourceType.GKE in res_types:
          raw_items.extend(self._gke_cves_as_findings(project_id))
        non_gke = tuple(
            rt for rt in res_types if rt != models.ResourceType.GKE
        )
        if non_gke:
          raw_items.extend(
              self.resource_data_source.get_security_findings(
                  project_id, non_gke
              )
          )
    prioritized = security.prioritize_findings(raw_items)
    by_severity, by_kind, fixable_count, exploited_count = (
        security.summarize_findings(prioritized)
    )
    return {
        'project_ids': scope_report['project_ids'],
        'resource_types': tuple(rt.value for rt in res_types),
        'security_mode': self.security_mode,
        'finding_count': len(prioritized),
        'fixable_count': fixable_count,
        'exploited_count': exploited_count,
        'by_severity': by_severity,
        'by_kind': by_kind,
        'findings': [_resource_finding_to_dict(f) for f in prioritized],
    }

  def list_gke_deployments(
      self, cluster_name: str, namespace: str = ''
  ) -> models.DeploymentListReport:
    """Lists live GKE Deployments and readiness status for a cluster."""
    snapshots = self.data_source.get_deployments(cluster_name, namespace)
    return {
        'cluster': cluster_name,
        'namespace': namespace or 'all',
        'count': len(snapshots),
        'deployments': [dataclasses.asdict(s) for s in snapshots],
    }

  def list_project_essential_contacts(
      self,
      project_id: str = '',
      categories_csv: str = '',
      include_invalid: bool = False,
  ) -> models.ProjectContactsReport:
    """Resolves GCP Essential Contacts subscribed to categories for a project."""
    resolved_project = project_id.strip() or self.default_project_id
    categories = (
        contacts.normalize_categories(categories_csv.split(','))
        if categories_csv.strip()
        else ('ALL',)
    )
    resolved = self.contacts_resolver.resolve_contacts(
        project_id=resolved_project,
        categories=categories,
        include_invalid=include_invalid,
    )
    return {
        'project_id': resolved_project,
        'categories': categories,
        'count': len(resolved),
        'contacts': [dataclasses.asdict(c) for c in resolved],
    }

  def detect_gke_manifest_drift(
      self,
      cluster_name: str,
      namespace: str,
      desired_manifests_json: str,
  ) -> models.DriftReport:
    """Compares desired GitOps JSON specs against live GKE Deployments."""
    desired_items = json.loads(desired_manifests_json)
    live_by_name = {
        d.name: d
        for d in self.data_source.get_deployments(cluster_name, namespace)
    }
    findings: list[models.DriftFinding] = []
    for item in desired_items:
      name = str(item['name'])
      live = live_by_name.get(name)
      if live is None:
        findings.append(
            models.DriftFinding(
                cluster=cluster_name,
                namespace=namespace,
                deployment=name,
                field='deployment',
                desired_value='present',
                live_value='missing',
                severity='high',
            )
        )
        continue
      desired_replicas = int(item.get('replicas', live.replicas_desired))
      if desired_replicas != live.replicas_desired:
        findings.append(
            models.DriftFinding(
                cluster=cluster_name,
                namespace=namespace,
                deployment=name,
                field='spec.replicas',
                desired_value=str(desired_replicas),
                live_value=str(live.replicas_desired),
                severity='medium',
            )
        )
      desired_image = str(item.get('image', live.image))
      if desired_image != live.image:
        findings.append(
            models.DriftFinding(
                cluster=cluster_name,
                namespace=namespace,
                deployment=name,
                field='container.image',
                desired_value=desired_image,
                live_value=live.image,
                severity='high',
            )
        )
    return {
        'cluster': cluster_name,
        'namespace': namespace,
        'drift_count': len(findings),
        'findings': [dataclasses.asdict(f) for f in findings],
    }

  def query_gke_metrics(
      self, cluster_name: str, namespace: str, deployment_name: str
  ) -> JsonDict:
    """Queries latency, 5xx rate, and CPU throttling for a GKE Deployment."""
    return self.data_source.get_metrics(
        cluster_name, namespace, deployment_name
    )

  def query_gke_logs(
      self, cluster_name: str, namespace: str, deployment_name: str
  ) -> dict[str, object]:
    """Fetches recent warning and error logs/events for a GKE Deployment."""
    lines = self.data_source.get_recent_logs(
        cluster_name, namespace, deployment_name
    )
    return {
        'cluster': cluster_name,
        'namespace': namespace,
        'deployment': deployment_name,
        'log_lines': list(lines),
    }

  def get_recent_rollouts(
      self, cluster_name: str, namespace: str
  ) -> dict[str, object]:
    """Returns recent Kubernetes ReplicaSet rollouts and Git commit SHAs."""
    rollouts = self.data_source.get_recent_rollouts(cluster_name, namespace)
    return {
        'cluster': cluster_name,
        'namespace': namespace,
        'rollouts': list(rollouts),
    }

  def analyze_finops_rightsizing(
      self, cluster_name: str, namespace: str = ''
  ) -> models.FinOpsReport:
    """Identifies over-provisioned GKE Deployments using P95 utilization."""
    snapshots = self.data_source.get_deployments(cluster_name, namespace)
    recommendations: list[models.FinOpsRecommendation] = []
    for s in snapshots:
      computed = _compute_rightsizing_totals(
          units=s.replicas_desired,
          cpu_req=s.cpu_request_millicores,
          cpu_p95=s.cpu_p95_millicores,
          mem_req=s.memory_request_mib,
          mem_p95=s.memory_p95_mib,
      )
      if computed is None:
        continue
      cur_cpu, rec_cpu, cur_mem, rec_mem, cpu_pct, mem_pct = computed
      recommendations.append(
          models.FinOpsRecommendation(
              cluster=s.cluster,
              namespace=s.namespace,
              deployment=s.name,
              current_cpu_millicores=cur_cpu,
              recommended_cpu_millicores=rec_cpu,
              current_memory_mib=cur_mem,
              recommended_memory_mib=rec_mem,
              estimated_cpu_savings_pct=cpu_pct,
              estimated_memory_savings_pct=mem_pct,
          )
      )
    return {
        'cluster': cluster_name,
        'namespace': namespace or 'all',
        'recommendation_count': len(recommendations),
        'recommendations': [dataclasses.asdict(r) for r in recommendations],
    }

  def prioritize_reachable_cves(
      self, cluster_name: str, namespace: str = ''
  ) -> models.CveReport:
    """Prioritizes container CVEs by CVSS, internet exposure, and tier."""
    raw_cves = self.data_source.get_cves(cluster_name, namespace)
    prioritized: list[models.CveFinding] = []
    for item in raw_cves:
      tier = models.ServiceTier(item['tier'])
      cvss = float(item['cvss_score'])
      exposed = bool(item['internet_exposed'])
      fix_avail = bool(item['fix_available'])
      score = _compute_security_priority(cvss, tier, exposed, fix_avail)
      prioritized.append(
          models.CveFinding(
              cve_id=item['cve_id'],
              deployment=item['deployment'],
              namespace=item['namespace'],
              tier=tier,
              cvss_score=cvss,
              internet_exposed=exposed,
              fix_available=fix_avail,
              priority_score=score,
          )
      )
    prioritized.sort(key=lambda c: c.priority_score, reverse=True)
    return {
        'cluster': cluster_name,
        'namespace': namespace or 'all',
        'cve_count': len(prioritized),
        'cves': [dataclasses.asdict(c) for c in prioritized],
    }

  def validate_change_against_policy(
      self,
      action_type: str,
      service_tier: str,
      target_ratio: float,
      dry_run_passed: bool,
      human_approved: bool = False,
  ) -> models.PolicyDecisionDict:
    """Validates a proposed Day-2 change against bounded autonomy guardrails."""
    tier_enum = models.ServiceTier(service_tier)
    decision = self.policy_gate.evaluate_action(
        action_type=action_type,
        service_tier=tier_enum,
        target_ratio=target_ratio,
        dry_run_passed=dry_run_passed,
        human_approved=human_approved,
    )
    return {
        'allowed': decision.allowed,
        'requires_human_approval': decision.requires_human_approval,
        'reason': decision.reason,
        'violated_rules': decision.violated_rules,
    }

  def propose_gitops_pull_request(
      self,
      repo: str,
      branch: str,
      manifest_patch_yaml: str,
      summary: str,
      service_tier: str = 'tier-2',
      target_ratio: float = 0.10,
      dry_run_passed: bool = True,
      human_approved: bool = False,
  ) -> models.PrProposalDict:
    """Proposes a validated GitOps Pull Request (blocked in L0 read-only)."""
    tier_enum = models.ServiceTier(service_tier)
    decision = self.policy_gate.evaluate_action(
        action_type='propose_gitops_pr',
        service_tier=tier_enum,
        target_ratio=target_ratio,
        dry_run_passed=dry_run_passed,
        human_approved=human_approved,
    )
    if not decision.allowed:
      return {
          'status': 'rejected',
          'reason': decision.reason,
          'violated_rules': list(decision.violated_rules),
      }
    pr_record: models.PrProposalDict = {
        'status': 'pr_proposed',
        'repo': repo,
        'branch': branch,
        'summary': summary,
        'requires_human_approval': decision.requires_human_approval,
        'patch_bytes': len(manifest_patch_yaml.encode('utf-8')),
    }
    self.proposed_prs.append(pr_record)
    return pr_record

  def propose_canary_patch_plan(
      self,
      project_id: str,
      resource_type: str,
      resource_name: str,
      finding_id: str,
      patch_yaml: str,
      summary: str,
      service_tier: str = 'tier-2',
      target_ratio: float = 0.10,
      dry_run_passed: bool = True,
      human_approved: bool = False,
  ) -> models.PatchPlanDict:
    """Records a bounded L3 canary patch plan (requires L3 + PolicyGate)."""
    tier_enum = models.ServiceTier(service_tier)
    decision = self.policy_gate.evaluate_action(
        action_type='canary_patch_deploy',
        service_tier=tier_enum,
        target_ratio=target_ratio,
        dry_run_passed=dry_run_passed,
        human_approved=human_approved,
    )
    if not decision.allowed:
      return {
          'status': 'rejected',
          'reason': decision.reason,
          'violated_rules': list(decision.violated_rules),
      }
    plan: models.PatchPlanDict = {
        'status': 'canary_plan_recorded',
        'project_id': project_id,
        'resource_type': models.ResourceType(resource_type).value,
        'resource_name': resource_name,
        'finding_id': finding_id,
        'target_ratio': target_ratio,
        'summary': summary,
        'requires_human_approval': decision.requires_human_approval,
        'patch_bytes': len(patch_yaml.encode('utf-8')),
    }
    self.scheduled_patches.append(plan)
    return plan

  def publish_admin_report(
      self,
      recommendation_id: str,
      action_type: str,
      service_tier: str,
      reason: str,
      summary: str,
      project_id: str = '',
      resource_type: str = 'gke',
      resource_name: str = '',
      categories_csv: str = '',
      recommendation: str = '',
      recommended_patch_yaml: str = '',
      recipients_csv: str = '',
      requires_human_approval: bool = True,
      violated_rules_csv: str = '',
      simulate_only: bool = False,
  ) -> models.AdminReportDict:
    """Publishes (or simulates in dry_run) a report to Essential Contacts."""
    resolved_project = project_id.strip() or self.default_project_id
    categories = (
        contacts.normalize_categories(categories_csv.split(','))
        if categories_csv.strip()
        else contacts.categories_for_action(action_type)
    )
    resolved_contacts = self.contacts_resolver.resolve_contacts(
        project_id=resolved_project,
        categories=categories,
    )
    extras = (
        tuple(r.strip() for r in recipients_csv.split(',') if r.strip())
        if recipients_csv
        else ()
    )
    deduped: dict[str, str] = {}
    for email in (*(c.email for c in resolved_contacts), *extras):
      deduped.setdefault(email.lower(), email)
    recipients = tuple(deduped.values())

    violated_rules = (
        tuple(v.strip() for v in violated_rules_csv.split(',') if v.strip())
        if violated_rules_csv
        else ()
    )
    is_dry_run = (
        simulate_only
        or self.policy_gate.effective_execution_mode
        == models.ExecutionMode.DRY_RUN
    )
    if is_dry_run:
      disposition = models.RecommendationDisposition.DRY_RUN.value
      delivery_status = 'simulated_dry_run'
    elif recipients:
      disposition = models.RecommendationDisposition.NOTIFICATION_ONLY.value
      delivery_status = 'sent'
    else:
      disposition = models.RecommendationDisposition.NOTIFICATION_ONLY.value
      delivery_status = 'no_contacts_found'

    report: models.AdminReportDict = {
        'report_id': f'rep-{uuid.uuid4().hex[:10]}',
        'timestamp_utc': datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat(),
        'project_id': resolved_project,
        'resource_type': models.ResourceType(resource_type).value,
        'resource_name': resource_name,
        'recommendation_id': recommendation_id,
        'action_type': action_type,
        'service_tier': service_tier,
        'disposition': disposition,
        'delivery_status': delivery_status,
        'reason': reason,
        'summary': summary,
        'recommendation': recommendation,
        'recommended_patch_yaml': recommended_patch_yaml,
        'contact_categories': categories,
        'recipients': recipients,
        'requires_human_approval': requires_human_approval,
        'violated_rules': violated_rules,
    }
    self.admin_reports.append(report)
    if delivery_status == 'sent':
      self.admin_notifier.notify(report)
    elif delivery_status == 'simulated_dry_run':
      logging.info(
          'Day2DryRunReport id=%s project=%s rec=%s planned_recipients=%s',
          report['report_id'],
          resolved_project,
          recommendation_id,
          ','.join(recipients),
      )
    else:
      logging.warning(
          'No valid Essential Contacts found for project=%s categories=%s',
          resolved_project,
          ','.join(categories),
      )
    return report

  def dispatch_recommendation(
      self,
      recommendation_id: str,
      action_type: str,
      service_tier: str,
      target_ratio: float,
      dry_run_passed: bool,
      confidence: float,
      summary: str,
      project_id: str = '',
      resource_type: str = 'gke',
      resource_name: str = '',
      categories_csv: str = '',
      recommendation: str = '',
      repo: str = 'example-org/gitops-gke',
      branch: str = 'day2/automated-remediation',
      recommended_patch_yaml: str = '',
      human_approved: bool = False,
      requested_mode: str = '',
      recipients_csv: str = '',
  ) -> models.RecommendationDispatchDict:
    """Routes a recommendation across dry_run, notification_only, or execute."""
    resolved_project = project_id.strip() or self.default_project_id
    tier_enum = models.ServiceTier(service_tier)
    mode_enum = models.ExecutionMode(requested_mode) if requested_mode else None
    decision = self.policy_gate.decide_disposition(
        action_type=action_type,
        service_tier=tier_enum,
        target_ratio=target_ratio,
        dry_run_passed=dry_run_passed,
        confidence=confidence,
        human_approved=human_approved,
        requested_mode=mode_enum,
    )

    if decision.disposition == models.RecommendationDisposition.DRY_RUN:
      report = self.publish_admin_report(
          recommendation_id=recommendation_id,
          action_type=action_type,
          service_tier=service_tier,
          reason=decision.reason,
          summary=summary,
          project_id=resolved_project,
          resource_type=resource_type,
          resource_name=resource_name,
          categories_csv=categories_csv,
          recommendation=recommendation,
          recommended_patch_yaml=recommended_patch_yaml,
          recipients_csv=recipients_csv,
          requires_human_approval=(
              decision.policy_decision.requires_human_approval
          ),
          violated_rules_csv=','.join(decision.policy_decision.violated_rules),
          simulate_only=True,
      )
      return {
          'recommendation_id': recommendation_id,
          'project_id': resolved_project,
          'resource_type': models.ResourceType(resource_type).value,
          'resource_name': resource_name,
          'disposition': decision.disposition.value,
          'executed': False,
          'notified': False,
          'reason': decision.reason,
          'requires_human_approval': (
              decision.policy_decision.requires_human_approval
          ),
          'admin_report': report,
      }

    if (
        decision.disposition == models.RecommendationDisposition.EXECUTE
        and action_type == 'propose_gitops_pr'
    ):
      pr_result = self.propose_gitops_pull_request(
          repo=repo,
          branch=branch,
          manifest_patch_yaml=recommended_patch_yaml,
          summary=summary,
          service_tier=service_tier,
          target_ratio=target_ratio,
          dry_run_passed=dry_run_passed,
          human_approved=human_approved,
      )
      return {
          'recommendation_id': recommendation_id,
          'project_id': resolved_project,
          'resource_type': models.ResourceType(resource_type).value,
          'resource_name': resource_name,
          'disposition': decision.disposition.value,
          'executed': pr_result.get('status') == 'pr_proposed',
          'notified': False,
          'reason': decision.reason,
          'requires_human_approval': (
              decision.policy_decision.requires_human_approval
          ),
          'execution_result': pr_result,
      }

    if (
        decision.disposition == models.RecommendationDisposition.EXECUTE
        and action_type == 'canary_patch_deploy'
    ):
      patch_result = self.propose_canary_patch_plan(
          project_id=resolved_project,
          resource_type=resource_type,
          resource_name=resource_name,
          finding_id=recommendation_id,
          patch_yaml=recommended_patch_yaml,
          summary=summary,
          service_tier=service_tier,
          target_ratio=target_ratio,
          dry_run_passed=dry_run_passed,
          human_approved=human_approved,
      )
      return {
          'recommendation_id': recommendation_id,
          'project_id': resolved_project,
          'resource_type': models.ResourceType(resource_type).value,
          'resource_name': resource_name,
          'disposition': decision.disposition.value,
          'executed': patch_result.get('status') == 'canary_plan_recorded',
          'notified': False,
          'reason': decision.reason,
          'requires_human_approval': (
              decision.policy_decision.requires_human_approval
          ),
          'execution_result': patch_result,
      }

    reason = decision.reason
    if (
        decision.disposition == models.RecommendationDisposition.EXECUTE
        and action_type == 'publish_admin_report'
    ):
      reason = (
          'No automated fix available; delivering security recommendation and '
          'compensating controls to project Essential Contacts.'
      )
    elif (
        decision.disposition == models.RecommendationDisposition.EXECUTE
        and action_type not in ('propose_gitops_pr', 'canary_patch_deploy')
    ):
      reason = (
          f'Automated executor for {action_type!r} is not wired in MVP; '
          'downgrading to project Essential Contacts report.'
      )

    report = self.publish_admin_report(
        recommendation_id=recommendation_id,
        action_type=action_type,
        service_tier=service_tier,
        reason=reason,
        summary=summary,
        project_id=resolved_project,
        resource_type=resource_type,
        resource_name=resource_name,
        categories_csv=categories_csv,
        recommendation=recommendation,
        recommended_patch_yaml=recommended_patch_yaml,
        recipients_csv=recipients_csv,
        requires_human_approval=(
            decision.policy_decision.requires_human_approval
        ),
        violated_rules_csv=','.join(decision.policy_decision.violated_rules),
    )
    return {
        'recommendation_id': recommendation_id,
        'project_id': resolved_project,
        'resource_type': models.ResourceType(resource_type).value,
        'resource_name': resource_name,
        'disposition': models.RecommendationDisposition.NOTIFICATION_ONLY.value,
        'executed': False,
        'notified': report['delivery_status'] == 'sent',
        'reason': reason,
        'requires_human_approval': (
            decision.policy_decision.requires_human_approval
        ),
        'admin_report': report,
    }


def _compute_rightsizing_totals(
    *,
    units: int,
    cpu_req: int,
    cpu_p95: int,
    mem_req: int,
    mem_p95: int,
) -> tuple[int, int, int, int, float, float] | None:
  """Delegates to the canonical FinOps Foundation rightsizing helper."""
  return finops.compute_rightsizing_totals(
      units=units,
      cpu_req=cpu_req,
      cpu_p95=cpu_p95,
      mem_req=mem_req,
      mem_p95=mem_p95,
  )


def _compute_security_priority(
    cvss: float, tier: models.ServiceTier, exposed: bool, fix_avail: bool
) -> float:
  """Delegates to the canonical security priority score helper."""
  return security.compute_priority_score(cvss, tier, exposed, fix_avail)


def _snapshot_to_dict(snap: models.CloudResourceSnapshot) -> dict[str, object]:
  raw = dataclasses.asdict(snap)
  raw['resource_type'] = snap.resource_type.value
  raw['tier'] = snap.tier.value
  return raw


def _resource_finding_to_dict(record: object) -> dict[str, object]:
  raw = dataclasses.asdict(record)  # type: ignore[arg-type]
  for key in ('resource_type', 'tier'):
    if key in raw and hasattr(raw[key], 'value'):
      raw[key] = raw[key].value
  return raw


def _parse_cpu_millicores(raw: str) -> int:
  if raw.endswith('m'):
    return int(raw[:-1])
  return int(float(raw) * 1000)


def _parse_memory_mib(raw: str) -> int:
  if raw.endswith('Gi'):
    return int(float(raw[:-2]) * 1024)
  if raw.endswith('Mi'):
    return int(float(raw[:-2]))
  return int(raw)


def _default_sample_deployments() -> tuple[models.GkeDeploymentSnapshot, ...]:
  return (
      models.GkeDeploymentSnapshot(
          project_id='example-platform-pilot',
          cluster='prod-gke-cluster-1',
          namespace='ecommerce-checkout',
          name='checkout-api',
          tier=models.ServiceTier.TIER_0,
          replicas_desired=6,
          replicas_ready=5,
          image='us-central1-docker.pkg.dev/example-org/apps/checkout:v2.4.1',
          cpu_request_millicores=1000,
          cpu_p95_millicores=820,
          memory_request_mib=2048,
          memory_p95_mib=1790,
          labels=(
              ('app', 'checkout-api'),
              ('platform.example.com/tier', 'tier-0'),
          ),
      ),
      models.GkeDeploymentSnapshot(
          project_id='example-platform-pilot',
          cluster='prod-gke-cluster-1',
          namespace='catalog-search',
          name='catalog-indexer',
          tier=models.ServiceTier.TIER_2,
          replicas_desired=8,
          replicas_ready=8,
          image='us-central1-docker.pkg.dev/example-org/apps/indexer:v1.9.0',
          cpu_request_millicores=2000,
          cpu_p95_millicores=520,
          memory_request_mib=4096,
          memory_p95_mib=1100,
          labels=(
              ('app', 'catalog-indexer'),
              ('platform.example.com/tier', 'tier-2'),
          ),
      ),
      models.GkeDeploymentSnapshot(
          project_id='example-payments-prod',
          cluster='payments-gke-cluster-1',
          namespace='ledger',
          name='settlement-worker',
          tier=models.ServiceTier.TIER_1,
          replicas_desired=4,
          replicas_ready=4,
          image='us-central1-docker.pkg.dev/example-org/apps/settlement:v3.1.0',
          cpu_request_millicores=1600,
          cpu_p95_millicores=480,
          memory_request_mib=3072,
          memory_p95_mib=960,
          labels=(
              ('app', 'settlement-worker'),
              ('platform.example.com/tier', 'tier-1'),
          ),
      ),
  )


def _default_sample_cves() -> tuple[models.RawCveInput, ...]:
  return (
      {
          'project_id': 'example-platform-pilot',
          'cve_id': 'CVE-2026-2041',
          'cluster': 'prod-gke-cluster-1',
          'namespace': 'ecommerce-checkout',
          'deployment': 'checkout-api',
          'tier': 'tier-0',
          'cvss_score': 8.8,
          'internet_exposed': True,
          'fix_available': True,
      },
      {
          'project_id': 'example-platform-pilot',
          'cve_id': 'CVE-2026-1190',
          'cluster': 'prod-gke-cluster-1',
          'namespace': 'catalog-search',
          'deployment': 'catalog-indexer',
          'tier': 'tier-2',
          'cvss_score': 7.5,
          'internet_exposed': False,
          'fix_available': True,
      },
      {
          'project_id': 'example-payments-prod',
          'cve_id': 'CVE-2026-3088',
          'cluster': 'payments-gke-cluster-1',
          'namespace': 'ledger',
          'deployment': 'settlement-worker',
          'tier': 'tier-1',
          'cvss_score': 8.1,
          'internet_exposed': False,
          'fix_available': True,
      },
  )
