"""Bounded autonomy guardrails, 3-mode disposition routing, and ADK hooks."""

from __future__ import annotations

from collections.abc import Iterator
import contextlib
import contextvars
import datetime
from typing import Any

from absl import logging
from google.adk.tools import base_tool
from google.adk.tools import tool_context
import immutabledict

from gke_day2_platform import models

MAX_BLAST_RADIUS_RATIO = 0.20
MIN_AUTO_EXECUTION_CONFIDENCE = 0.85

ACTION_MIN_LEVEL = immutabledict.immutabledict({
    'read_telemetry': models.AutonomyLevel.L0_OBSERVER,
    'detect_drift': models.AutonomyLevel.L0_OBSERVER,
    'analyze_finops': models.AutonomyLevel.L0_OBSERVER,
    'prioritize_cves': models.AutonomyLevel.L0_OBSERVER,
    'validate_policy': models.AutonomyLevel.L0_OBSERVER,
    'publish_admin_report': models.AutonomyLevel.L0_OBSERVER,
    'propose_gitops_pr': models.AutonomyLevel.L1_PR_COPILOT,
    'assisted_rollout_restart': models.AutonomyLevel.L2_ASSISTED,
    'assisted_scale': models.AutonomyLevel.L2_ASSISTED,
    'cleanup_unattached_resource': models.AutonomyLevel.L3_BOUNDED,
    'canary_patch_deploy': models.AutonomyLevel.L3_BOUNDED,
})

_MUTATING_TOOL_MIN_LEVEL = immutabledict.immutabledict({
    'propose_gitops_pull_request': models.AutonomyLevel.L1_PR_COPILOT,
    'execute_assisted_restart': models.AutonomyLevel.L2_ASSISTED,
    'propose_canary_patch_plan': models.AutonomyLevel.L3_BOUNDED,
})


class PolicyGate:
  """Enforces L0-L3 bounded autonomy, Tier-0 protection, and 3-mode routing.

  Supported execution modes:
    - dry_run: Simulates evaluation without mutations or contact notifications.
    - notification_only: Blocks mutations; sends reports to Essential Contacts.
    - automatic: Executes when PolicyGate, confidence, and tier pass; downgrades
      to notification_only otherwise.
  """

  def __init__(
      self,
      configured_level: models.AutonomyLevel = (
          models.AutonomyLevel.L0_OBSERVER
      ),
      execution_mode: models.ExecutionMode = (
          models.ExecutionMode.NOTIFICATION_ONLY
      ),
      max_blast_radius_ratio: float = MAX_BLAST_RADIUS_RATIO,
      min_confidence: float = MIN_AUTO_EXECUTION_CONFIDENCE,
  ) -> None:
    self.configured_level = configured_level
    self.execution_mode = execution_mode
    self.max_blast_radius_ratio = max_blast_radius_ratio
    self.min_confidence = min_confidence
    self.audit_log: list[models.AuditRecord] = []
    self._mode_override: contextvars.ContextVar[models.ExecutionMode | None] = (
        contextvars.ContextVar(f'day2_mode_override_{id(self)}', default=None)
    )

  @property
  def effective_execution_mode(self) -> models.ExecutionMode:
    """Returns the task-scoped execution mode override, or configured default."""
    override = self._mode_override.get()
    return override if override is not None else self.execution_mode

  @contextlib.contextmanager
  def override_execution_mode(
      self, mode: models.ExecutionMode | None
  ) -> Iterator[models.ExecutionMode]:
    """Temporarily overrides execution_mode strictly within the current task."""
    if mode is None:
      yield self.effective_execution_mode
      return
    token = self._mode_override.set(mode)
    try:
      yield mode
    finally:
      self._mode_override.reset(token)

  def evaluate_action(
      self,
      action_type: str,
      service_tier: models.ServiceTier,
      target_ratio: float,
      dry_run_passed: bool,
      human_approved: bool = False,
  ) -> models.PolicyDecision:
    """Evaluates whether a Day-2 action complies with platform guardrails."""
    violations: list[str] = []
    min_level = ACTION_MIN_LEVEL.get(
        action_type, models.AutonomyLevel.L3_BOUNDED
    )

    if self.configured_level < min_level:
      violations.append(
          f'AUTONOMY_INSUFFICIENT: requires {min_level.name}, '
          f'runtime is {self.configured_level.name}'
      )

    if target_ratio > self.max_blast_radius_ratio:
      violations.append(
          f'BLAST_RADIUS_EXCEEDED: ratio {target_ratio:.2f} > '
          f'{self.max_blast_radius_ratio:.2f}'
      )

    is_mutating = min_level >= models.AutonomyLevel.L1_PR_COPILOT
    if is_mutating and not dry_run_passed:
      violations.append('DRY_RUN_REQUIRED: dry-run validation has not passed')

    requires_human = (
        service_tier == models.ServiceTier.TIER_0
        and min_level >= models.AutonomyLevel.L1_PR_COPILOT
    ) or min_level in (
        models.AutonomyLevel.L1_PR_COPILOT,
        models.AutonomyLevel.L2_ASSISTED,
    )

    if (
        service_tier == models.ServiceTier.TIER_0
        and min_level >= models.AutonomyLevel.L2_ASSISTED
        and not human_approved
    ):
      violations.append(
          'TIER0_HUMAN_APPROVAL_REQUIRED: Tier-0 runtime mutation blocked'
      )

    if violations:
      return models.PolicyDecision(
          allowed=False,
          requires_human_approval=requires_human,
          reason='; '.join(violations),
          violated_rules=tuple(violations),
      )

    return models.PolicyDecision(
        allowed=True,
        requires_human_approval=requires_human,
        reason='Action permitted under bounded autonomy policy.',
        violated_rules=(),
    )

  def decide_disposition(
      self,
      action_type: str,
      service_tier: models.ServiceTier,
      target_ratio: float,
      dry_run_passed: bool,
      confidence: float,
      human_approved: bool = False,
      requested_mode: models.ExecutionMode | None = None,
  ) -> models.RecommendationDecision:
    """Routes a recommendation to dry_run, notification_only, or execute."""
    effective_mode = requested_mode or self.effective_execution_mode
    policy_decision = self.evaluate_action(
        action_type=action_type,
        service_tier=service_tier,
        target_ratio=target_ratio,
        dry_run_passed=dry_run_passed,
        human_approved=human_approved,
    )

    if effective_mode == models.ExecutionMode.DRY_RUN:
      return models.RecommendationDecision(
          disposition=models.RecommendationDisposition.DRY_RUN,
          policy_decision=policy_decision,
          reason=(
              'Execution mode is dry_run; simulated only (no mutations or '
              'Essential Contacts notifications dispatched).'
          ),
      )

    if effective_mode == models.ExecutionMode.NOTIFICATION_ONLY:
      return models.RecommendationDecision(
          disposition=models.RecommendationDisposition.NOTIFICATION_ONLY,
          policy_decision=policy_decision,
          reason=(
              'Execution mode is notification_only; delivering report to '
              'project Essential Contacts.'
          ),
      )

    if not policy_decision.allowed:
      return models.RecommendationDecision(
          disposition=models.RecommendationDisposition.NOTIFICATION_ONLY,
          policy_decision=policy_decision,
          reason=(
              'Execution blocked by PolicyGate; routing report to project '
              f'Essential Contacts: {policy_decision.reason}'
          ),
      )

    if confidence < self.min_confidence:
      return models.RecommendationDecision(
          disposition=models.RecommendationDisposition.NOTIFICATION_ONLY,
          policy_decision=policy_decision,
          reason=(
              f'Confidence {confidence:.2f} < threshold '
              f'{self.min_confidence:.2f}; routing report to project Essential '
              'Contacts.'
          ),
      )

    if service_tier == models.ServiceTier.TIER_0 and not human_approved:
      return models.RecommendationDecision(
          disposition=models.RecommendationDisposition.NOTIFICATION_ONLY,
          policy_decision=policy_decision,
          reason=(
              'Tier-0 workload without explicit approval under automatic mode; '
              'routing report to project Essential Contacts.'
          ),
      )

    return models.RecommendationDecision(
        disposition=models.RecommendationDisposition.EXECUTE,
        policy_decision=policy_decision,
        reason='PolicyGate, confidence, and tier checks passed for execution.',
    )

  def record_audit(
      self,
      agent_name: str,
      tool_name: str,
      allowed: bool,
      summary: str,
  ) -> models.AuditRecord:
    """Appends an immutable audit entry and emits a Day2Audit log record."""
    safe_agent = agent_name.replace('\r', ' ').replace('\n', ' ')
    safe_tool = tool_name.replace('\r', ' ').replace('\n', ' ')
    safe_summary = summary.replace('\r', ' ').replace('\n', ' ')
    entry = models.AuditRecord(
        timestamp_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        agent_name=safe_agent,
        tool_name=safe_tool,
        autonomy_level=self.configured_level,
        allowed=allowed,
        summary=safe_summary,
    )
    self.audit_log.append(entry)
    logging.info(
        'Day2Audit agent=%s tool=%s level=%s mode=%s allowed=%s summary=%s',
        safe_agent,
        safe_tool,
        self.configured_level.name,
        self.effective_execution_mode.value,
        allowed,
        safe_summary,
    )
    return entry

  def before_tool_callback(
      self,
      tool: base_tool.BaseTool,
      args: dict[str, Any],
      context: tool_context.ToolContext,
  ) -> dict[str, Any] | None:
    """ADK before_tool_callback blocking unauthorized mutations at runtime."""
    agent_name = context.agent_name or 'unknown'
    active_mode = self.effective_execution_mode
    required_level = _MUTATING_TOOL_MIN_LEVEL.get(tool.name)
    if required_level is not None and (
        active_mode != models.ExecutionMode.AUTOMATIC
        or self.configured_level < required_level
    ):
      msg = (
          f'Blocked mutating tool {tool.name!r}: '
          f'level={self.configured_level.name}, '
          f'mode={active_mode.value}.'
      )
      self.record_audit(agent_name, tool.name, allowed=False, summary=msg)
      return {'status': 'blocked', 'reason': msg}

    self.record_audit(
        agent_name,
        tool.name,
        allowed=True,
        summary=f'args_keys={sorted(args.keys())}',
    )
    return None
