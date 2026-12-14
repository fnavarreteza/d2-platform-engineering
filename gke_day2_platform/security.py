"""CVE analysis, deterministic posture checks, recommendations, and scanners."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, Protocol

from absl import logging
import immutabledict

from gke_day2_platform import models

_SEVERITY_DEFAULT_CVSS = immutabledict.immutabledict({
    'CRITICAL': 9.5,
    'HIGH': 7.8,
    'MEDIUM': 5.5,
    'LOW': 3.0,
})

_RESOURCE_BY_SCC_TYPE = immutabledict.immutabledict({
    'google.container.Cluster': models.ResourceType.GKE,
    'container.googleapis.com/Cluster': models.ResourceType.GKE,
    'google.run.Service': models.ResourceType.CLOUD_RUN,
    'google.run.Revision': models.ResourceType.CLOUD_RUN,
    'google.cloud.run.Service': models.ResourceType.CLOUD_RUN,
    'google.cloud.run.Revision': models.ResourceType.CLOUD_RUN,
    'run.googleapis.com/Service': models.ResourceType.CLOUD_RUN,
    'google.cloud.sql.Instance': models.ResourceType.CLOUD_SQL,
    'sqladmin.googleapis.com/Instance': models.ResourceType.CLOUD_SQL,
    'google.compute.Instance': models.ResourceType.GCE,
    'compute.googleapis.com/Instance': models.ResourceType.GCE,
    'google.cloud.dataproc.v1.Cluster': models.ResourceType.DATAPROC,
    'dataproc.googleapis.com/Cluster': models.ResourceType.DATAPROC,
    'google.cloud.aiplatform.v1.Endpoint': models.ResourceType.VERTEX_AI,
    'aiplatform.googleapis.com/Endpoint': models.ResourceType.VERTEX_AI,
})

_ACTIVE_EXPLOITATION_STATES = frozenset({'WIDE', 'CONFIRMED'})


def severity_from_cvss(cvss: float) -> str:
  """Maps a CVSS v3/v4 base score to a canonical severity bucket."""
  if cvss >= 9.0:
    return 'CRITICAL'
  if cvss >= 7.0:
    return 'HIGH'
  if cvss >= 4.0:
    return 'MEDIUM'
  return 'LOW'


def compute_priority_score(
    cvss: float,
    tier: models.ServiceTier,
    exposed: bool,
    fix_avail: bool,
    exploit_known: bool = False,
) -> float:
  """Composite security remediation priority score across all GCP services."""
  tier_bonus = 3.0 if tier == models.ServiceTier.TIER_0 else 1.5
  exposure_bonus = 2.5 if exposed else 0.0
  fix_bonus = 1.0 if fix_avail else 0.0
  exploit_bonus = 2.0 if exploit_known else 0.0
  return round(
      cvss + tier_bonus + exposure_bonus + fix_bonus + exploit_bonus, 2
  )


def build_recommendation(
    item: models.RawSecurityFinding,
) -> tuple[str, str, str]:
  """Returns (recommendation, policy_action_type, remediation_patch_yaml)."""
  existing_rec = str(item.get('recommendation') or '').strip()
  existing_action = str(item.get('remediation_action') or '').strip()
  existing_patch = str(item.get('remediation_patch_yaml') or '').strip()
  if existing_rec and existing_action and existing_patch:
    return existing_rec, existing_action, existing_patch

  project_id = str(item.get('project_id') or models.DEFAULT_PROJECT_ID)
  res_type = str(item.get('resource_type') or models.ResourceType.GKE.value)
  res_name = str(item.get('resource_name') or 'unknown')
  finding_id = str(item.get('finding_id') or 'SEC-UNKNOWN')
  finding_kind = str(item.get('finding_kind') or 'cve')
  fix_avail = bool(item.get('fix_available', False))
  pkg = str(item.get('package_name') or '').strip()
  installed = str(item.get('installed_version') or '').strip()
  fixed = str(item.get('fixed_version') or '').strip()

  if not fix_avail:
    target = f'package {pkg} ({installed})' if pkg else res_name
    rec = (
        existing_rec
        or f'No upstream fix is published yet for {finding_id} affecting '
        f'{target}. Apply compensating controls: restrict external ingress '
        'with firewall/Cloud Armor rules, enforce least-privilege IAM, '
        'isolate the workload, and monitor vendor advisories.'
    )
    patch = existing_patch or (
        f'project_id: {project_id}\n'
        f'resource_type: {res_type}\n'
        f'resource_name: {res_name}\n'
        f'finding_id: {finding_id}\n'
        'mitigation: restrict_ingress_and_monitor_advisory\n'
        'fix_available: false'
    )
    return rec, existing_action or 'publish_admin_report', patch

  if finding_kind == 'posture':
    rec = existing_rec or (
        f'Remediate posture finding {finding_id} on {res_type}/{res_name} via '
        'declarative IaC and verify with dry-run + OPA checks before merging.'
    )
    patch = existing_patch or (
        f'project_id: {project_id}\n'
        f'resource_type: {res_type}\n'
        f'resource_name: {res_name}\n'
        f'remediate_posture: {finding_id}'
    )
    return rec, existing_action or 'propose_gitops_pr', patch

  pkg_clause = (
      f'Upgrade {pkg} from {installed or "current"} to {fixed or "latest patched"}'
      if pkg
      else f'Apply the patched release for {finding_id}'
  )
  service_step = {
      'gke': 'rebuild the container image pinned by digest, and open a GitOps PR',
      'cloud_run': 'rebuild the Cloud Run container image pinned by @sha256 digest and deploy a new revision via IaC',
      'cloud_sql': 'schedule a maintenance version upgrade window via IaC',
      'gce': 'roll out an OS Patch job / refreshed golden VM image via canary wave',
      'dataproc': 'recreate the cluster on the patched Dataproc image sub-minor version',
      'vertex_ai': 'redeploy the endpoint model using the patched serving image digest',
  }.get(res_type, 'apply the security update via GitOps')
  rec = existing_rec or f'{pkg_clause}; {service_step} on {res_name}.'
  action = existing_action or (
      'canary_patch_deploy'
      if res_type in ('gce', 'dataproc')
      else 'propose_gitops_pr'
  )
  patch = existing_patch or (
      f'project_id: {project_id}\n'
      f'resource_type: {res_type}\n'
      f'resource_name: {res_name}\n'
      f'finding_id: {finding_id}\n'
      f'package: {pkg or "runtime"}\n'
      f'installed_version: {installed or "unknown"}\n'
      f'target_version: {fixed or "latest-patched"}\n'
      'rollout_strategy: canary_max_20pct'
  )
  return rec, action, patch


def evaluate_posture_baselines(
    snapshots: Sequence[models.CloudResourceSnapshot],
) -> tuple[models.RawSecurityFinding, ...]:
  """Runs deterministic security baseline checks on unified resource metadata."""
  findings: list[models.RawSecurityFinding] = []
  for snap in snapshots:
    cfg = dict(snap.config)
    rt = snap.resource_type
    base = {
        'project_id': snap.project_id,
        'resource_type': rt.value,
        'location': snap.location,
        'resource_name': snap.name,
        'finding_kind': 'posture',
        'tier': snap.tier.value,
        'fix_available': True,
        'exploit_known': False,
        'package_name': '',
        'installed_version': '',
        'fixed_version': '',
        'remediation_action': 'propose_gitops_pr',
        'source': 'posture_baseline',
    }
    if rt == models.ResourceType.CLOUD_SQL:
      if cfg.get('public_ip', '').lower() == 'true':
        findings.append({
            **base,
            'finding_id': 'POSTURE-SQL-001',
            'severity': 'HIGH',
            'cvss_score': 8.6,
            'internet_exposed': True,
            'summary': 'Cloud SQL instance enables public IPv4 connectivity.',
            'recommendation': (
                f'Disable public IPv4 on Cloud SQL instance {snap.name}, route '
                'clients over Private IP or Cloud SQL Auth Proxy, and enforce '
                'SSL.'
            ),
            'remediation_patch_yaml': (
                f'resource: google_sql_database_instance.{snap.name}\n'
                'settings:\n'
                '  ip_configuration:\n'
                '    ipv4_enabled: false'
            ),
        })
      if cfg.get('backup_enabled', '').lower() == 'false':
        findings.append({
            **base,
            'finding_id': 'POSTURE-SQL-002',
            'severity': 'MEDIUM',
            'cvss_score': 6.1,
            'internet_exposed': False,
            'summary': 'Automated backups are disabled on Cloud SQL instance.',
            'recommendation': (
                f'Enable daily automated backups and point-in-time recovery on '
                f'{snap.name}.'
            ),
            'remediation_patch_yaml': (
                f'resource: google_sql_database_instance.{snap.name}\n'
                'settings:\n'
                '  backup_configuration:\n'
                '    enabled: true\n'
                '    point_in_time_recovery_enabled: true'
            ),
        })
      if cfg.get('require_ssl', '').lower() == 'false':
        findings.append({
            **base,
            'finding_id': 'POSTURE-SQL-003',
            'severity': 'HIGH',
            'cvss_score': 7.5,
            'internet_exposed': cfg.get('public_ip', '').lower() == 'true',
            'summary': 'Cloud SQL instance does not enforce encrypted TLS connections.',
            'recommendation': (
                f'Set ssl_mode to ENCRYPTED_ONLY on Cloud SQL instance {snap.name}.'
            ),
            'remediation_patch_yaml': (
                f'resource: google_sql_database_instance.{snap.name}\n'
                'settings:\n'
                '  ip_configuration:\n'
                '    ssl_mode: ENCRYPTED_ONLY'
            ),
        })
    elif rt == models.ResourceType.GCE:
      if cfg.get('shielded_vm', '').lower() == 'false':
        findings.append({
            **base,
            'finding_id': 'POSTURE-GCE-001',
            'severity': 'MEDIUM',
            'cvss_score': 6.5,
            'internet_exposed': False,
            'summary': 'GCE VM does not have Shielded VM controls enabled.',
            'recommendation': (
                f'Enable Secure Boot, vTPM, and Integrity Monitoring on VM '
                f'{snap.name}.'
            ),
            'remediation_patch_yaml': (
                f'resource: google_compute_instance.{snap.name}\n'
                'shielded_instance_config:\n'
                '  enable_secure_boot: true\n'
                '  enable_vtpm: true\n'
                '  enable_integrity_monitoring: true'
            ),
        })
      if cfg.get('public_ip', '').lower() == 'true':
        findings.append({
            **base,
            'finding_id': 'POSTURE-GCE-002',
            'severity': 'HIGH',
            'cvss_score': 7.8,
            'internet_exposed': True,
            'summary': 'GCE VM has a public external IP attached.',
            'recommendation': (
                f'Remove the external access_config IP from {snap.name}; use '
                'Cloud NAT for egress and IAP TCP forwarding for admin access.'
            ),
            'remediation_patch_yaml': (
                f'resource: google_compute_instance.{snap.name}\n'
                'network_interface:\n'
                '  access_config: []'
            ),
        })
    elif rt == models.ResourceType.DATAPROC:
      if cfg.get('idle_delete_ttl', '').lower() in ('none', '0s'):
        findings.append({
            **base,
            'finding_id': 'POSTURE-DP-001',
            'severity': 'MEDIUM',
            'cvss_score': 5.8,
            'internet_exposed': False,
            'summary': 'Dataproc cluster has no idle auto-deletion TTL configured.',
            'recommendation': (
                f'Configure lifecycle_config.idle_delete_ttl (e.g. 1800s) on '
                f'Dataproc cluster {snap.name} to shrink exposure window and idle spend.'
            ),
            'remediation_patch_yaml': (
                f'resource: google_dataproc_cluster.{snap.name}\n'
                'cluster_config:\n'
                '  lifecycle_config:\n'
                '    idle_delete_ttl: 1800s'
            ),
        })
      if cfg.get('internal_ip_only', '').lower() == 'false':
        findings.append({
            **base,
            'finding_id': 'POSTURE-DP-002',
            'severity': 'HIGH',
            'cvss_score': 7.6,
            'internet_exposed': True,
            'summary': 'Dataproc cluster nodes allow external IP addresses.',
            'recommendation': (
                f'Recreate Dataproc cluster {snap.name} with internal_ip_only = true.'
            ),
            'remediation_patch_yaml': (
                f'resource: google_dataproc_cluster.{snap.name}\n'
                'cluster_config:\n'
                '  gce_cluster_config:\n'
                '    internal_ip_only: true'
            ),
        })
    elif rt == models.ResourceType.VERTEX_AI:
      if snap.version.endswith(':latest'):
        findings.append({
            **base,
            'finding_id': 'POSTURE-VAI-001',
            'severity': 'HIGH',
            'cvss_score': 7.4,
            'internet_exposed': True,
            'summary': 'Vertex AI endpoint uses mutable :latest serving container tag.',
            'recommendation': (
                f'Pin the serving container on Vertex AI endpoint {snap.name} '
                'to a verified immutable @sha256 digest.'
            ),
            'remediation_patch_yaml': (
                f'resource: vertex_ai_endpoint.{snap.name}\n'
                f'current_image: {snap.version}\n'
                'target_image_policy: pin_immutable_sha256_digest'
            ),
        })
    elif rt == models.ResourceType.CLOUD_RUN:
      if (
          cfg.get('allow_unauthenticated', '').lower() == 'true'
          and cfg.get('ingress', 'all').lower() == 'all'
      ):
        findings.append({
            **base,
            'finding_id': 'POSTURE-RUN-001',
            'severity': 'HIGH',
            'cvss_score': 8.1,
            'internet_exposed': True,
            'summary': (
                'Cloud Run service allows unauthenticated public internet '
                'invocations (ingress=all).'
            ),
            'recommendation': (
                f'Restrict ingress on Cloud Run service {snap.name} to '
                'INGRESS_TRAFFIC_INTERNAL_ONLY (or front with Cloud Armor/IAP) '
                'and remove allUsers roles/run.invoker if not intentionally public.'
            ),
            'remediation_patch_yaml': (
                f'resource: google_cloud_run_v2_service.{snap.name}\n'
                'ingress: INGRESS_TRAFFIC_INTERNAL_ONLY\n'
                'iam_remove_member: allUsers'
            ),
        })
      if snap.version.endswith(':latest'):
        findings.append({
            **base,
            'finding_id': 'POSTURE-RUN-002',
            'severity': 'HIGH',
            'cvss_score': 7.3,
            'internet_exposed': cfg.get('ingress', '').lower() == 'all',
            'summary': 'Cloud Run service uses mutable :latest container tag.',
            'recommendation': (
                f'Pin the container image on Cloud Run service {snap.name} to '
                'an immutable @sha256 digest.'
            ),
            'remediation_patch_yaml': (
                f'resource: google_cloud_run_v2_service.{snap.name}\n'
                f'current_image: {snap.version}\n'
                'target_image_policy: pin_immutable_sha256_digest'
            ),
        })
      if cfg.get('service_account', '').endswith(
          '-compute@developer.gserviceaccount.com'
      ):
        findings.append({
            **base,
            'finding_id': 'POSTURE-RUN-003',
            'severity': 'MEDIUM',
            'cvss_score': 6.4,
            'internet_exposed': False,
            'summary': (
                'Cloud Run service runs as the default Compute Engine service '
                'account.'
            ),
            'recommendation': (
                f'Assign a dedicated least-privilege service account to Cloud '
                f'Run service {snap.name} instead of the default Compute Engine SA.'
            ),
            'remediation_patch_yaml': (
                f'resource: google_cloud_run_v2_service.{snap.name}\n'
                'template:\n'
                f'  service_account: "{snap.name}-sa@{snap.project_id}.iam.gserviceaccount.com"'
            ),
        })
    elif rt == models.ResourceType.GKE:
      if snap.version.endswith(':latest'):
        findings.append({
            **base,
            'finding_id': 'POSTURE-GKE-001',
            'severity': 'HIGH',
            'cvss_score': 7.2,
            'internet_exposed': False,
            'summary': 'GKE Deployment uses mutable :latest container tag.',
            'recommendation': (
                f'Pin container image for Deployment {snap.name} to an '
                'immutable @sha256 digest.'
            ),
            'remediation_patch_yaml': (
                f'deployment: {snap.name}\n'
                f'current_image: {snap.version}\n'
                'target_image_policy: pin_immutable_sha256_digest'
            ),
        })
  return tuple(findings)


def prioritize_findings(
    raw_findings: Iterable[models.RawSecurityFinding],
) -> tuple[models.PrioritizedSecurityFinding, ...]:
  """Deduplicates, enriches recommendations, and sorts descending by risk."""
  deduped: dict[tuple[str, str, str, str], models.RawSecurityFinding] = {}
  for item in raw_findings:
    key = (
        str(item.get('project_id') or ''),
        str(item.get('resource_type') or ''),
        str(item.get('resource_name') or ''),
        str(item.get('finding_id') or ''),
    )
    if key not in deduped:
      deduped[key] = item

  prioritized: list[models.PrioritizedSecurityFinding] = []
  for item in deduped.values():
    tier = models.ServiceTier(str(item.get('tier') or 'tier-2'))
    sev_raw = str(item.get('severity') or '').upper()
    cvss = float(
        item.get('cvss_score')
        if item.get('cvss_score') is not None
        else _SEVERITY_DEFAULT_CVSS.get(sev_raw, 5.0)
    )
    severity = sev_raw if sev_raw in _SEVERITY_DEFAULT_CVSS else severity_from_cvss(cvss)
    exposed = bool(item.get('internet_exposed', False))
    fix_avail = bool(item.get('fix_available', False))
    exploit_known = bool(item.get('exploit_known', False))
    finding_kind = str(item.get('finding_kind') or 'cve')
    rec_text, rec_action, patch_yaml = build_recommendation(item)
    prioritized.append(
        models.PrioritizedSecurityFinding(
            project_id=str(item.get('project_id') or models.DEFAULT_PROJECT_ID),
            resource_type=models.ResourceType(
                str(item.get('resource_type') or models.ResourceType.GKE.value)
            ),
            location=str(item.get('location') or 'global'),
            resource_name=str(item.get('resource_name') or 'unknown'),
            finding_id=str(item.get('finding_id') or 'SEC-UNKNOWN'),
            finding_kind=finding_kind,
            severity=severity,
            tier=tier,
            cvss_score=round(cvss, 1),
            internet_exposed=exposed,
            fix_available=fix_avail,
            exploit_known=exploit_known,
            package_name=str(item.get('package_name') or ''),
            installed_version=str(item.get('installed_version') or ''),
            fixed_version=str(item.get('fixed_version') or ''),
            priority_score=compute_priority_score(
                cvss, tier, exposed, fix_avail, exploit_known
            ),
            summary=str(item.get('summary') or ''),
            recommendation=rec_text,
            remediation_action=rec_action,
            remediation_patch_yaml=patch_yaml,
            source=str(item.get('source') or 'fixture'),
        )
    )
  prioritized.sort(key=lambda f: f.priority_score, reverse=True)
  return tuple(prioritized)


def summarize_findings(
    findings: Sequence[models.PrioritizedSecurityFinding],
) -> tuple[dict[str, int], dict[str, int], int, int]:
  """Computes severity counts, kind counts, fixable count, and KEV count."""
  by_severity = {'CRITICAL': 0, 'HIGH': 0, 'MEDIUM': 0, 'LOW': 0}
  by_kind = {'cve': 0, 'posture': 0}
  fixable = 0
  exploited = 0
  for item in findings:
    by_severity[item.severity] = by_severity.get(item.severity, 0) + 1
    by_kind[item.finding_kind] = by_kind.get(item.finding_kind, 0) + 1
    if item.fix_available:
      fixable += 1
    if item.exploit_known:
      exploited += 1
  return by_severity, by_kind, fixable, exploited


class SecurityScanner(Protocol):
  """Interface returning active CVEs or posture findings for one GCP project."""

  def scan_project(
      self,
      project_id: str,
      resource_types: tuple[models.ResourceType, ...],
      snapshots: Sequence[models.CloudResourceSnapshot],
  ) -> tuple[models.RawSecurityFinding, ...]:
    """Scans or queries findings scoped to project_id and resource_types."""


class PostureBaselineScanner:
  """Evaluates built-in deterministic security baseline checks on snapshots."""

  def scan_project(
      self,
      project_id: str,
      resource_types: tuple[models.ResourceType, ...],
      snapshots: Sequence[models.CloudResourceSnapshot],
  ) -> tuple[models.RawSecurityFinding, ...]:
    wanted = set(resource_types)
    scoped = [
        s for s in snapshots if s.project_id == project_id and s.resource_type in wanted
    ]
    return evaluate_posture_baselines(scoped)


class GcpSecurityCommandCenterScanner:
  """Live read-only connector for Security Command Center v1 ACTIVE findings."""

  def __init__(self, client: Any | None = None) -> None:
    self._client = client

  def _ensure_client(self) -> Any:
    if self._client is None:
      from google.cloud import securitycenter_v1  # pylint: disable=g-import-not-at-top

      self._client = securitycenter_v1.SecurityCenterClient()
    return self._client

  def scan_project(
      self,
      project_id: str,
      resource_types: tuple[models.ResourceType, ...],
      snapshots: Sequence[models.CloudResourceSnapshot],
  ) -> tuple[models.RawSecurityFinding, ...]:
    from google.cloud import securitycenter_v1  # pylint: disable=g-import-not-at-top

    wanted = set(resource_types)
    tier_by_name = {s.name: s.tier.value for s in snapshots}
    request = securitycenter_v1.ListFindingsRequest(
        parent=f'projects/{project_id}/sources/-',
        filter='state="ACTIVE"',
    )
    logging.info('Listing active SCC v1 findings for project=%s', project_id)
    results: list[models.RawSecurityFinding] = []
    for entry in self._ensure_client().list_findings(request=request):
      finding = entry.finding
      resource = entry.resource
      res_type = _RESOURCE_BY_SCC_TYPE.get(getattr(resource, 'type_', ''))
      if res_type is None or res_type not in wanted:
        continue
      res_name = resource.display_name or resource.name.rsplit('/', 1)[-1]
      vuln = finding.vulnerability
      cve = vuln.cve if vuln and vuln.cve and vuln.cve.id else None
      sev_name = securitycenter_v1.Finding.Severity(finding.severity).name
      if cve is not None:
        cvss = float(cve.cvssv3.base_score) if cve.cvssv3 else _SEVERITY_DEFAULT_CVSS.get(sev_name, 5.0)
        activity = securitycenter_v1.Cve.ExploitationActivity(
            cve.exploitation_activity
        ).name
        exploit_known = bool(
            cve.observed_in_the_wild or activity in _ACTIVE_EXPLOITATION_STATES
        )
        offending = vuln.offending_package
        fixed = vuln.fixed_package
        fixed_ver = fixed.package_version if fixed else ''
        results.append({
            'project_id': project_id,
            'resource_type': res_type.value,
            'location': getattr(resource, 'location', '') or 'global',
            'resource_name': res_name,
            'finding_id': cve.id,
            'finding_kind': 'cve',
            'severity': sev_name if sev_name in _SEVERITY_DEFAULT_CVSS else severity_from_cvss(cvss),
            'tier': tier_by_name.get(res_name, models.ServiceTier.TIER_2.value),
            'cvss_score': cvss,
            'internet_exposed': bool(
                cve.cvssv3
                and securitycenter_v1.Cvssv3.AttackVector(
                    cve.cvssv3.attack_vector
                ).name
                == 'ATTACK_VECTOR_NETWORK'
            ),
            'fix_available': bool(cve.upstream_fix_available or fixed_ver),
            'exploit_known': exploit_known,
            'package_name': offending.package_name if offending else '',
            'installed_version': offending.package_version if offending else '',
            'fixed_version': fixed_ver,
            'summary': finding.category or cve.id,
            'recommendation': finding.next_steps or '',
            'source': 'security_command_center',
        })
      else:
        results.append({
            'project_id': project_id,
            'resource_type': res_type.value,
            'location': getattr(resource, 'location', '') or 'global',
            'resource_name': res_name,
            'finding_id': finding.category or finding.name.rsplit('/', 1)[-1],
            'finding_kind': 'posture',
            'severity': sev_name if sev_name in _SEVERITY_DEFAULT_CVSS else 'MEDIUM',
            'tier': tier_by_name.get(res_name, models.ServiceTier.TIER_2.value),
            'cvss_score': _SEVERITY_DEFAULT_CVSS.get(sev_name, 5.5),
            'internet_exposed': 'PUBLIC' in (finding.category or '').upper(),
            'fix_available': True,
            'exploit_known': False,
            'summary': finding.description or finding.category,
            'recommendation': finding.next_steps or '',
            'remediation_action': 'propose_gitops_pr',
            'source': 'security_command_center',
        })
    return tuple(results)


class GcpArtifactAnalysisScanner:
  """Live read-only connector for Artifact Analysis container image CVEs."""

  def __init__(self, grafeas_client: Any | None = None) -> None:
    self._grafeas_client = grafeas_client

  def _ensure_client(self) -> Any:
    if self._grafeas_client is None:
      from google.cloud.devtools import containeranalysis_v1  # pylint: disable=g-import-not-at-top

      self._grafeas_client = (
          containeranalysis_v1.ContainerAnalysisClient().get_grafeas_client()
      )
    return self._grafeas_client

  def scan_project(
      self,
      project_id: str,
      resource_types: tuple[models.ResourceType, ...],
      snapshots: Sequence[models.CloudResourceSnapshot],
  ) -> tuple[models.RawSecurityFinding, ...]:
    container_types = set(resource_types) & {
        models.ResourceType.GKE,
        models.ResourceType.CLOUD_RUN,
        models.ResourceType.VERTEX_AI,
    }
    if not container_types:
      return ()
    by_image = {
        s.version: s
        for s in snapshots
        if s.resource_type in container_types and s.version
    }
    logging.info(
        'Listing Artifact Analysis vulnerability occurrences project=%s',
        project_id,
    )
    results: list[models.RawSecurityFinding] = []
    pager = self._ensure_client().list_occurrences(
        parent=f'projects/{project_id}',
        filter='kind="VULNERABILITY"',
    )
    for occ in pager:
      vuln = occ.vulnerability
      resource_uri = occ.resource_uri or ''
      matched = next(
          (snap for img, snap in by_image.items() if img in resource_uri), None
      )
      if matched is None and by_image:
        continue
      res_type = (
          matched.resource_type
          if matched is not None
          else sorted(container_types, key=lambda r: r.value)[0]
      )
      res_name = (
          matched.name if matched is not None else resource_uri.rsplit('/', 1)[-1]
      )
      location = matched.location if matched is not None else 'global'
      tier = matched.tier.value if matched is not None else models.ServiceTier.TIER_2.value
      cve_id = occ.note_name.rsplit('/', 1)[-1]
      cvss = float(vuln.cvss_score or 0.0)
      issues = list(vuln.package_issue or ())
      first = issues[0] if issues else None
      pkg = first.affected_package if first else ''
      installed = (
          first.affected_version.full_name
          if first and first.affected_version
          else ''
      )
      fixed = (
          first.fixed_version.full_name if first and first.fixed_version else ''
      )
      fix_avail = bool(first.fix_available) if first else bool(vuln.fix_available)
      results.append({
          'project_id': project_id,
          'resource_type': res_type.value,
          'location': location,
          'resource_name': res_name,
          'finding_id': cve_id,
          'finding_kind': 'cve',
          'severity': severity_from_cvss(cvss),
          'tier': tier,
          'cvss_score': cvss,
          'internet_exposed': tier == models.ServiceTier.TIER_0.value,
          'fix_available': fix_avail,
          'exploit_known': False,
          'package_name': pkg,
          'installed_version': installed,
          'fixed_version': fixed,
          'summary': vuln.short_description or f'Container vulnerability {cve_id}.',
          'source': 'artifact_analysis',
      })
    return tuple(results)


class CompositeSecurityScanner:
  """Combines multiple SecurityScanner providers for a single project scan."""

  def __init__(self, scanners: Sequence[SecurityScanner]) -> None:
    self._scanners = tuple(scanners)

  def scan_project(
      self,
      project_id: str,
      resource_types: tuple[models.ResourceType, ...],
      snapshots: Sequence[models.CloudResourceSnapshot],
  ) -> tuple[models.RawSecurityFinding, ...]:
    collected: list[models.RawSecurityFinding] = []
    for scanner in self._scanners:
      collected.extend(
          scanner.scan_project(project_id, resource_types, snapshots)
      )
    return tuple(collected)
