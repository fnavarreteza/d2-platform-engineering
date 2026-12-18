"""State store protocol and in-memory implementation for the management UI."""

from __future__ import annotations

from collections.abc import Iterable
import dataclasses
import datetime
import logging
from typing import Any, Protocol
import uuid

from gke_day2_platform import models


class PlatformStateStore(Protocol):
  """Storage interface for console users, runs, findings, reports, and fixes."""

  def list_users(self) -> tuple[models.ConsoleUser, ...]:
    ...

  def get_user(self, user_id: str) -> models.ConsoleUser | None:
    ...

  def find_user_by_email(self, email: str) -> models.ConsoleUser | None:
    ...

  def save_user(self, user: models.ConsoleUser) -> models.ConsoleUser:
    ...

  def delete_user(self, user_id: str) -> bool:
    ...

  def list_processes(
      self, project_id: str = ''
  ) -> tuple[models.ProcessRun, ...]:
    ...

  def get_process(self, run_id: str) -> models.ProcessRun | None:
    ...

  def save_process(self, run: models.ProcessRun) -> models.ProcessRun:
    ...

  def add_findings(self, findings: Iterable[models.FindingRecord]) -> None:
    ...

  def list_findings(
      self,
      project_id: str = '',
      category: str = '',
      run_id: str = '',
      resource_type: str = '',
  ) -> tuple[models.FindingRecord, ...]:
    ...

  def save_report(self, report: models.AdminReportDict) -> None:
    ...

  def get_report(self, report_id: str) -> models.AdminReportDict | None:
    ...

  def list_reports(
      self,
      project_id: str = '',
      disposition: str = '',
      query: str = '',
      resource_type: str = '',
  ) -> tuple[models.AdminReportDict, ...]:
    ...

  def save_remediation(
      self, remediation: models.RemediationRecord
  ) -> models.RemediationRecord:
    ...

  def get_remediation(
      self, remediation_id: str
  ) -> models.RemediationRecord | None:
    ...

  def list_remediations(
      self,
      project_id: str = '',
      status: str = '',
      resource_type: str = '',
  ) -> tuple[models.RemediationRecord, ...]:
    ...


class InMemoryStateStore:
  """In-memory MVP state store replaceable by Cloud SQL or Firestore."""

  def __init__(
      self,
      users: tuple[models.ConsoleUser, ...] = (),
      *,
      seed_defaults: bool = True,
  ) -> None:
    seeded = users if users else (_default_users() if seed_defaults else ())
    self._users: dict[str, models.ConsoleUser] = {u.user_id: u for u in seeded}
    self._processes: dict[str, models.ProcessRun] = {}
    self._findings: list[models.FindingRecord] = []
    self._reports: dict[str, models.AdminReportDict] = {}
    self._remediations: dict[str, models.RemediationRecord] = {}

  def list_users(self) -> tuple[models.ConsoleUser, ...]:
    return tuple(self._users.values())

  def get_user(self, user_id: str) -> models.ConsoleUser | None:
    return self._users.get(user_id)

  def find_user_by_email(self, email: str) -> models.ConsoleUser | None:
    target = email.strip().lower()
    for user in self._users.values():
      if user.email.lower() == target:
        return user
    return None

  def save_user(self, user: models.ConsoleUser) -> models.ConsoleUser:
    self._users[user.user_id] = user
    return user

  def delete_user(self, user_id: str) -> bool:
    return self._users.pop(user_id, None) is not None

  def list_processes(
      self, project_id: str = ''
  ) -> tuple[models.ProcessRun, ...]:
    items = [
        run
        for run in self._processes.values()
        if not project_id or project_id in run.target_project_ids
    ]
    return tuple(reversed(items))

  def get_process(self, run_id: str) -> models.ProcessRun | None:
    return self._processes.get(run_id)

  def save_process(self, run: models.ProcessRun) -> models.ProcessRun:
    self._processes[run.run_id] = run
    return run

  def add_findings(self, findings: Iterable[models.FindingRecord]) -> None:
    self._findings.extend(findings)

  def list_findings(
      self,
      project_id: str = '',
      category: str = '',
      run_id: str = '',
      resource_type: str = '',
  ) -> tuple[models.FindingRecord, ...]:
    items = [
        f
        for f in self._findings
        if (not project_id or f.project_id == project_id)
        and (not category or f.category == category)
        and (not run_id or f.run_id == run_id)
        and (not resource_type or f.resource_type.value == resource_type)
    ]
    return tuple(reversed(items))

  def save_report(self, report: models.AdminReportDict) -> None:
    self._reports[report['report_id']] = report

  def get_report(self, report_id: str) -> models.AdminReportDict | None:
    return self._reports.get(report_id)

  def list_reports(
      self,
      project_id: str = '',
      disposition: str = '',
      query: str = '',
      resource_type: str = '',
  ) -> tuple[models.AdminReportDict, ...]:
    needle = query.strip().lower()
    items = []
    for report in self._reports.values():
      if project_id and report['project_id'] != project_id:
        continue
      if disposition and report['disposition'] != disposition:
        continue
      if resource_type and report.get('resource_type', 'gke') != resource_type:
        continue
      if needle and needle not in (
          f"{report['summary']} {report['recommendation_id']} "
          f"{report['project_id']} {report.get('resource_type', '')} "
          f"{report.get('resource_name', '')} "
          f"{' '.join(report['recipients'])}".lower()
      ):
        continue
      items.append(report)
    return tuple(reversed(items))

  def save_remediation(
      self, remediation: models.RemediationRecord
  ) -> models.RemediationRecord:
    self._remediations[remediation.remediation_id] = remediation
    return remediation

  def get_remediation(
      self, remediation_id: str
  ) -> models.RemediationRecord | None:
    return self._remediations.get(remediation_id)

  def list_remediations(
      self,
      project_id: str = '',
      status: str = '',
      resource_type: str = '',
  ) -> tuple[models.RemediationRecord, ...]:
    items = [
        rem
        for rem in self._remediations.values()
        if (not project_id or rem.project_id == project_id)
        and (not status or rem.status.value == status)
        and (not resource_type or rem.resource_type.value == resource_type)
    ]
    return tuple(reversed(items))


class FirestoreStateStore:
  """Persistent NoSQL state store backed by Google Cloud Firestore (Native Mode).

  Stores console users, workflow process runs, findings, Essential Contacts
  reports, and manual remediations across Cloud Run restarts and instances.
  Designed to stay well within Cloud Firestore's Always Free tier.
  """

  _COL_USERS = 'day2_users'
  _COL_PROCESSES = 'day2_processes'
  _COL_FINDINGS = 'day2_findings'
  _COL_REPORTS = 'day2_reports'
  _COL_REMEDIATIONS = 'day2_remediations'

  def __init__(
      self,
      project_id: str = '',
      database: str = '(default)',
      client: Any | None = None,
      *,
      seed_defaults: bool = False,
  ) -> None:
    self._project_id = project_id.strip()
    self._database = database.strip() or '(default)'
    self._client = client
    if seed_defaults and not self.list_users():
      for user in _default_users():
        self.save_user(user)

  def _db(self) -> Any:
    if self._client is None:
      from google.cloud import firestore  # pylint: disable=g-import-not-at-top

      kwargs: dict[str, str] = {'database': self._database}
      if self._project_id:
        kwargs['project'] = self._project_id
      self._client = firestore.Client(**kwargs)
    return self._client

  # --- Users ---
  def list_users(self) -> tuple[models.ConsoleUser, ...]:
    out: list[models.ConsoleUser] = []
    for snap in self._db().collection(self._COL_USERS).stream():
      data = snap.to_dict() or {}
      user = _deserialize_user(data)
      if user is not None:
        out.append(user)
    return tuple(out)

  def get_user(self, user_id: str) -> models.ConsoleUser | None:
    snap = self._db().collection(self._COL_USERS).document(user_id).get()
    if not snap.exists:
      return None
    return _deserialize_user(snap.to_dict() or {})

  def find_user_by_email(self, email: str) -> models.ConsoleUser | None:
    target = email.strip().lower()
    for user in self.list_users():
      if user.email.lower() == target:
        return user
    return None

  def save_user(self, user: models.ConsoleUser) -> models.ConsoleUser:
    payload = serialize_dataclass(user)
    self._db().collection(self._COL_USERS).document(user.user_id).set(payload)
    return user

  def delete_user(self, user_id: str) -> bool:
    ref = self._db().collection(self._COL_USERS).document(user_id)
    if not ref.get().exists:
      return False
    ref.delete()
    return True

  # --- Process Runs ---
  def list_processes(
      self, project_id: str = ''
  ) -> tuple[models.ProcessRun, ...]:
    out: list[models.ProcessRun] = []
    for snap in self._db().collection(self._COL_PROCESSES).stream():
      run = _deserialize_process(snap.to_dict() or {})
      if run is None:
        continue
      if project_id and project_id not in run.target_project_ids:
        continue
      out.append(run)
    out.sort(key=lambda r: r.started_at_utc, reverse=True)
    return tuple(out)

  def get_process(self, run_id: str) -> models.ProcessRun | None:
    snap = self._db().collection(self._COL_PROCESSES).document(run_id).get()
    if not snap.exists:
      return None
    return _deserialize_process(snap.to_dict() or {})

  def save_process(self, run: models.ProcessRun) -> models.ProcessRun:
    payload = serialize_dataclass(run)
    self._db().collection(self._COL_PROCESSES).document(run.run_id).set(payload)
    return run

  # --- Findings ---
  def add_findings(self, findings: Iterable[models.FindingRecord]) -> None:
    items = list(findings)
    if not items:
      return
    db = self._db()
    col = db.collection(self._COL_FINDINGS)
    # Chunk atomic batch writes to stay under Firestore's 500-op batch limit.
    chunk_size = 400
    for start in range(0, len(items), chunk_size):
      batch = db.batch()
      for item in items[start : start + chunk_size]:
        payload = serialize_dataclass(item)
        payload['_created_at_utc'] = utc_now_iso()
        batch.set(col.document(item.finding_id), payload)
      batch.commit()

  def list_findings(
      self,
      project_id: str = '',
      category: str = '',
      run_id: str = '',
      resource_type: str = '',
  ) -> tuple[models.FindingRecord, ...]:
    query = self._db().collection(self._COL_FINDINGS)
    if run_id:
      query = query.where('run_id', '==', run_id)
    rows: list[tuple[str, models.FindingRecord]] = []
    for snap in query.stream():
      raw = snap.to_dict() or {}
      rec = _deserialize_finding(raw)
      if rec is None:
        continue
      if project_id and rec.project_id != project_id:
        continue
      if category and rec.category != category:
        continue
      if resource_type and rec.resource_type.value != resource_type:
        continue
      rows.append((str(raw.get('_created_at_utc', '')), rec))
    rows.sort(key=lambda pair: pair[0], reverse=True)
    return tuple(rec for _, rec in rows)

  # --- Reports ---
  def save_report(self, report: models.AdminReportDict) -> None:
    payload = _normalize_value(dict(report))
    if isinstance(payload, dict) and '_saved_at_utc' not in payload:
      payload['_saved_at_utc'] = utc_now_iso()
    self._db().collection(self._COL_REPORTS).document(
        report['report_id']
    ).set(payload)

  def get_report(self, report_id: str) -> models.AdminReportDict | None:
    snap = self._db().collection(self._COL_REPORTS).document(report_id).get()
    if not snap.exists:
      return None
    raw = dict(snap.to_dict() or {})
    raw.pop('_saved_at_utc', None)
    return raw  # type: ignore[return-value]

  def list_reports(
      self,
      project_id: str = '',
      disposition: str = '',
      query: str = '',
      resource_type: str = '',
  ) -> tuple[models.AdminReportDict, ...]:
    needle = query.strip().lower()
    rows: list[tuple[str, models.AdminReportDict]] = []
    for snap in self._db().collection(self._COL_REPORTS).stream():
      raw = dict(snap.to_dict() or {})
      saved_at = str(raw.pop('_saved_at_utc', '') or raw.get('created_at_utc', ''))
      if project_id and raw.get('project_id') != project_id:
        continue
      if disposition and raw.get('disposition') != disposition:
        continue
      if resource_type and raw.get('resource_type', 'gke') != resource_type:
        continue
      if needle and needle not in (
          f"{raw.get('summary', '')} {raw.get('recommendation_id', '')} "
          f"{raw.get('project_id', '')} {raw.get('resource_type', '')} "
          f"{raw.get('resource_name', '')} "
          f"{' '.join(raw.get('recipients', ()))}".lower()
      ):
        continue
      rows.append((saved_at, raw))  # type: ignore[arg-type]
    rows.sort(key=lambda pair: pair[0], reverse=True)
    return tuple(rep for _, rep in rows)

  # --- Remediations ---
  def save_remediation(
      self, remediation: models.RemediationRecord
  ) -> models.RemediationRecord:
    payload = serialize_dataclass(remediation)
    payload['_saved_at_utc'] = utc_now_iso()
    self._db().collection(self._COL_REMEDIATIONS).document(
        remediation.remediation_id
    ).set(payload)
    return remediation

  def get_remediation(
      self, remediation_id: str
  ) -> models.RemediationRecord | None:
    snap = (
        self._db()
        .collection(self._COL_REMEDIATIONS)
        .document(remediation_id)
        .get()
    )
    if not snap.exists:
      return None
    return _deserialize_remediation(snap.to_dict() or {})

  def list_remediations(
      self,
      project_id: str = '',
      status: str = '',
      resource_type: str = '',
  ) -> tuple[models.RemediationRecord, ...]:
    rows: list[tuple[str, models.RemediationRecord]] = []
    for snap in self._db().collection(self._COL_REMEDIATIONS).stream():
      raw = snap.to_dict() or {}
      rem = _deserialize_remediation(raw)
      if rem is None:
        continue
      if project_id and rem.project_id != project_id:
        continue
      if status and rem.status.value != status:
        continue
      if resource_type and rem.resource_type.value != resource_type:
        continue
      rows.append((str(raw.get('_saved_at_utc', '')), rem))
    rows.sort(key=lambda pair: pair[0], reverse=True)
    return tuple(rem for _, rem in rows)


def _deserialize_user(raw: dict[str, Any]) -> models.ConsoleUser | None:
  try:
    return models.ConsoleUser(
        user_id=str(raw['user_id']),
        email=str(raw['email']),
        display_name=str(raw.get('display_name', '')),
        role=models.UserRole(str(raw['role'])),
        assigned_projects=tuple(str(p) for p in raw.get('assigned_projects', ())),
        active=bool(raw.get('active', True)),
    )
  except Exception as exc:  # pylint: disable=broad-exception-caught
    logging.warning('Skipping malformed Firestore user record: %s', exc)
    return None


def _deserialize_process(raw: dict[str, Any]) -> models.ProcessRun | None:
  try:
    return models.ProcessRun(
        run_id=str(raw['run_id']),
        scope_type=models.ScopeType(str(raw['scope_type'])),
        target_project_ids=tuple(
            str(p) for p in raw.get('target_project_ids', ())
        ),
        folder_id=str(raw.get('folder_id', '')),
        organization_id=str(raw.get('organization_id', '')),
        resource_types=tuple(
            models.ResourceType(str(rt)) for rt in raw.get('resource_types', ())
        ),
        cluster_name=str(raw.get('cluster_name', '')),
        workflow=str(raw['workflow']),
        execution_mode=models.ExecutionMode(str(raw['execution_mode'])),
        status=models.ProcessStatus(str(raw['status'])),
        initiated_by=str(raw.get('initiated_by', '')),
        started_at_utc=str(raw.get('started_at_utc', '')),
        finished_at_utc=str(raw.get('finished_at_utc', '')),
        summary=str(raw.get('summary', '')),
        finding_count=int(raw.get('finding_count', 0)),
        report_ids=tuple(str(r) for r in raw.get('report_ids', ())),
    )
  except Exception as exc:  # pylint: disable=broad-exception-caught
    logging.warning('Skipping malformed Firestore process record: %s', exc)
    return None


def _deserialize_finding(raw: dict[str, Any]) -> models.FindingRecord | None:
  try:
    return models.FindingRecord(
        finding_id=str(raw['finding_id']),
        run_id=str(raw['run_id']),
        project_id=str(raw['project_id']),
        resource_type=models.ResourceType(str(raw['resource_type'])),
        location=str(raw.get('location', '')),
        resource_name=str(raw.get('resource_name', '')),
        category=str(raw.get('category', '')),
        severity=str(raw.get('severity', 'medium')),
        summary=str(raw.get('summary', '')),
        details=dict(raw.get('details') or {}),
    )
  except Exception as exc:  # pylint: disable=broad-exception-caught
    logging.warning('Skipping malformed Firestore finding record: %s', exc)
    return None


def _deserialize_remediation(
    raw: dict[str, Any],
) -> models.RemediationRecord | None:
  try:
    return models.RemediationRecord(
        remediation_id=str(raw['remediation_id']),
        run_id=str(raw['run_id']),
        project_id=str(raw['project_id']),
        resource_type=models.ResourceType(str(raw['resource_type'])),
        location=str(raw.get('location', '')),
        resource_name=str(raw.get('resource_name', '')),
        action_type=str(raw['action_type']),
        service_tier=models.ServiceTier(str(raw['service_tier'])),
        target_ratio=float(raw.get('target_ratio', 0.0)),
        confidence=float(raw.get('confidence', 0.0)),
        dry_run_passed=bool(raw.get('dry_run_passed', False)),
        summary=str(raw.get('summary', '')),
        repo=str(raw.get('repo', '')),
        branch=str(raw.get('branch', '')),
        recommended_patch_yaml=str(raw.get('recommended_patch_yaml', '')),
        status=models.RemediationStatus(str(raw['status'])),
        recommendation=str(raw.get('recommendation', '')),
        fix_available=bool(raw.get('fix_available', True)),
        human_approved=bool(raw.get('human_approved', False)),
        approved_by=str(raw.get('approved_by', '')),
        approved_at_utc=str(raw.get('approved_at_utc', '')),
        rejected_by=str(raw.get('rejected_by', '')),
        rejection_reason=str(raw.get('rejection_reason', '')),
        report_id=str(raw.get('report_id', '')),
        execution_status=str(raw.get('execution_status', '')),
    )
  except Exception as exc:  # pylint: disable=broad-exception-caught
    logging.warning('Skipping malformed Firestore remediation record: %s', exc)
    return None


def new_id(prefix: str) -> str:
  """Generates a concise prefixed opaque identifier."""
  return f'{prefix}-{uuid.uuid4().hex[:10]}'


def utc_now_iso() -> str:
  """Returns the current UTC timestamp encoded as ISO-8601."""
  return datetime.datetime.now(datetime.timezone.utc).isoformat()


def serialize_dataclass(record: object) -> dict[str, object]:
  """Converts a frozen dataclass with nested enums to plain JSON types."""
  raw = dataclasses.asdict(record)  # type: ignore[arg-type]
  return _normalize_value(raw)  # type: ignore[return-value]


def _normalize_value(value: object) -> object:
  if isinstance(value, models.AutonomyLevel):
    return value.name.split('_', 1)[0]
  if hasattr(value, 'value') and not isinstance(value, (dict, list, tuple)):
    return value.value
  if isinstance(value, dict):
    return {str(k): _normalize_value(v) for k, v in value.items()}
  if isinstance(value, (list, tuple)):
    return [_normalize_value(v) for v in value]
  return value


def _default_users() -> tuple[models.ConsoleUser, ...]:
  all_projects = (
      'example-platform-pilot',
      'example-payments-prod',
      'example-analytics-prod',
  )
  return (
      models.ConsoleUser(
          user_id='usr-admin',
          email='admin@example.com',
          display_name='Platform Admin',
          role=models.UserRole.ADMIN,
          assigned_projects=all_projects,
      ),
      models.ConsoleUser(
          user_id='usr-operator',
          email='operator@example.com',
          display_name='SRE Operator',
          role=models.UserRole.OPERATOR,
          assigned_projects=all_projects,
      ),
      models.ConsoleUser(
          user_id='usr-viewer',
          email='viewer@example.com',
          display_name='Engineering Viewer',
          role=models.UserRole.VIEWER,
          assigned_projects=('example-platform-pilot',),
      ),
  )
