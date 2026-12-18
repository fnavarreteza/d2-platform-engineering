"""State store protocol and in-memory implementation for the management UI."""

from __future__ import annotations

from collections.abc import Iterable
import dataclasses
import datetime
from typing import Protocol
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
