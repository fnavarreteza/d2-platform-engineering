"""Unit tests for PolicyGate bounded autonomy, 3 modes, and ADK hooks."""

from __future__ import annotations

from unittest import mock

from absl.testing import absltest
from absl.testing import parameterized
from google.adk.tools import base_tool
from google.adk.tools import tool_context

from gke_day2_platform import guardrails
from gke_day2_platform import models


class PolicyGateTest(parameterized.TestCase):

  @parameterized.named_parameters(
      dict(
          testcase_name='l0_read_telemetry_allowed',
          configured_level=models.AutonomyLevel.L0_OBSERVER,
          action_type='read_telemetry',
          service_tier=models.ServiceTier.TIER_0,
          target_ratio=0.10,
          dry_run_passed=False,
          human_approved=False,
          expected_allowed=True,
          expected_human=False,
      ),
      dict(
          testcase_name='l0_pr_blocked',
          configured_level=models.AutonomyLevel.L0_OBSERVER,
          action_type='propose_gitops_pr',
          service_tier=models.ServiceTier.TIER_2,
          target_ratio=0.10,
          dry_run_passed=True,
          human_approved=False,
          expected_allowed=False,
          expected_human=True,
      ),
      dict(
          testcase_name='l1_pr_allowed_with_dry_run',
          configured_level=models.AutonomyLevel.L1_PR_COPILOT,
          action_type='propose_gitops_pr',
          service_tier=models.ServiceTier.TIER_2,
          target_ratio=0.15,
          dry_run_passed=True,
          human_approved=False,
          expected_allowed=True,
          expected_human=True,
      ),
      dict(
          testcase_name='l1_pr_blocked_without_dry_run',
          configured_level=models.AutonomyLevel.L1_PR_COPILOT,
          action_type='propose_gitops_pr',
          service_tier=models.ServiceTier.TIER_2,
          target_ratio=0.10,
          dry_run_passed=False,
          human_approved=False,
          expected_allowed=False,
          expected_human=True,
      ),
      dict(
          testcase_name='blast_radius_exceeded_blocked',
          configured_level=models.AutonomyLevel.L3_BOUNDED,
          action_type='canary_patch_deploy',
          service_tier=models.ServiceTier.TIER_2,
          target_ratio=0.35,
          dry_run_passed=True,
          human_approved=True,
          expected_allowed=False,
          expected_human=False,
      ),
      dict(
          testcase_name='tier0_l2_requires_human_approval',
          configured_level=models.AutonomyLevel.L2_ASSISTED,
          action_type='assisted_rollout_restart',
          service_tier=models.ServiceTier.TIER_0,
          target_ratio=0.10,
          dry_run_passed=True,
          human_approved=False,
          expected_allowed=False,
          expected_human=True,
      ),
      dict(
          testcase_name='tier0_l2_allowed_with_human_approval',
          configured_level=models.AutonomyLevel.L2_ASSISTED,
          action_type='assisted_rollout_restart',
          service_tier=models.ServiceTier.TIER_0,
          target_ratio=0.10,
          dry_run_passed=True,
          human_approved=True,
          expected_allowed=True,
          expected_human=True,
      ),
  )
  def test_evaluate_action(
      self,
      configured_level: models.AutonomyLevel,
      action_type: str,
      service_tier: models.ServiceTier,
      target_ratio: float,
      dry_run_passed: bool,
      human_approved: bool,
      expected_allowed: bool,
      expected_human: bool,
  ):
    gate = guardrails.PolicyGate(configured_level=configured_level)
    decision = gate.evaluate_action(
        action_type=action_type,
        service_tier=service_tier,
        target_ratio=target_ratio,
        dry_run_passed=dry_run_passed,
        human_approved=human_approved,
    )
    self.assertEqual(decision.allowed, expected_allowed)
    self.assertEqual(decision.requires_human_approval, expected_human)

  @parameterized.named_parameters(
      dict(
          testcase_name='dry_run_never_executes_or_notifies',
          configured_level=models.AutonomyLevel.L3_BOUNDED,
          execution_mode=models.ExecutionMode.DRY_RUN,
          service_tier=models.ServiceTier.NON_PROD,
          target_ratio=0.05,
          dry_run_passed=True,
          confidence=0.99,
          human_approved=True,
          expected_disposition=models.RecommendationDisposition.DRY_RUN,
      ),
      dict(
          testcase_name='notification_only_never_executes',
          configured_level=models.AutonomyLevel.L3_BOUNDED,
          execution_mode=models.ExecutionMode.NOTIFICATION_ONLY,
          service_tier=models.ServiceTier.NON_PROD,
          target_ratio=0.05,
          dry_run_passed=True,
          confidence=0.99,
          human_approved=True,
          expected_disposition=(
              models.RecommendationDisposition.NOTIFICATION_ONLY
          ),
      ),
      dict(
          testcase_name='automatic_executes_safe_tier2_pr',
          configured_level=models.AutonomyLevel.L1_PR_COPILOT,
          execution_mode=models.ExecutionMode.AUTOMATIC,
          service_tier=models.ServiceTier.TIER_2,
          target_ratio=0.10,
          dry_run_passed=True,
          confidence=0.92,
          human_approved=False,
          expected_disposition=models.RecommendationDisposition.EXECUTE,
      ),
      dict(
          testcase_name='automatic_downgrades_low_confidence_to_notification',
          configured_level=models.AutonomyLevel.L1_PR_COPILOT,
          execution_mode=models.ExecutionMode.AUTOMATIC,
          service_tier=models.ServiceTier.TIER_2,
          target_ratio=0.10,
          dry_run_passed=True,
          confidence=0.60,
          human_approved=False,
          expected_disposition=(
              models.RecommendationDisposition.NOTIFICATION_ONLY
          ),
      ),
      dict(
          testcase_name='automatic_downgrades_unapproved_tier0',
          configured_level=models.AutonomyLevel.L1_PR_COPILOT,
          execution_mode=models.ExecutionMode.AUTOMATIC,
          service_tier=models.ServiceTier.TIER_0,
          target_ratio=0.10,
          dry_run_passed=True,
          confidence=0.95,
          human_approved=False,
          expected_disposition=(
              models.RecommendationDisposition.NOTIFICATION_ONLY
          ),
      ),
      dict(
          testcase_name='automatic_executes_approved_tier0',
          configured_level=models.AutonomyLevel.L1_PR_COPILOT,
          execution_mode=models.ExecutionMode.AUTOMATIC,
          service_tier=models.ServiceTier.TIER_0,
          target_ratio=0.10,
          dry_run_passed=True,
          confidence=0.95,
          human_approved=True,
          expected_disposition=models.RecommendationDisposition.EXECUTE,
      ),
      dict(
          testcase_name='automatic_downgrades_when_policy_blocks',
          configured_level=models.AutonomyLevel.L0_OBSERVER,
          execution_mode=models.ExecutionMode.AUTOMATIC,
          service_tier=models.ServiceTier.TIER_2,
          target_ratio=0.10,
          dry_run_passed=True,
          confidence=0.99,
          human_approved=False,
          expected_disposition=(
              models.RecommendationDisposition.NOTIFICATION_ONLY
          ),
      ),
  )
  def test_decide_disposition(
      self,
      configured_level: models.AutonomyLevel,
      execution_mode: models.ExecutionMode,
      service_tier: models.ServiceTier,
      target_ratio: float,
      dry_run_passed: bool,
      confidence: float,
      human_approved: bool,
      expected_disposition: models.RecommendationDisposition,
  ):
    gate = guardrails.PolicyGate(
        configured_level=configured_level,
        execution_mode=execution_mode,
    )
    decision = gate.decide_disposition(
        action_type='propose_gitops_pr',
        service_tier=service_tier,
        target_ratio=target_ratio,
        dry_run_passed=dry_run_passed,
        confidence=confidence,
        human_approved=human_approved,
    )
    self.assertEqual(decision.disposition, expected_disposition)

  @parameterized.parameters(
      (models.AutonomyLevel.L0_OBSERVER, models.ExecutionMode.AUTOMATIC),
      (models.AutonomyLevel.L2_ASSISTED, models.ExecutionMode.DRY_RUN),
      (
          models.AutonomyLevel.L2_ASSISTED,
          models.ExecutionMode.NOTIFICATION_ONLY,
      ),
  )
  def test_before_tool_callback_blocks_mutating_tool(
      self,
      level: models.AutonomyLevel,
      mode: models.ExecutionMode,
  ):
    gate = guardrails.PolicyGate(configured_level=level, execution_mode=mode)
    fake_tool = mock.create_autospec(base_tool.BaseTool, instance=True)
    fake_tool.name = 'propose_gitops_pull_request'
    fake_ctx = mock.create_autospec(tool_context.ToolContext, instance=True)
    fake_ctx.agent_name = 'drift_policy_validator'

    with self.assertLogs(level='INFO') as logs:
      result = gate.before_tool_callback(
          fake_tool, {'repo': 'example-org/gitops'}, fake_ctx
      )

    self.assertIsNotNone(result)
    self.assertEqual(result['status'], 'blocked')
    self.assertLen(gate.audit_log, 1)
    self.assertFalse(gate.audit_log[0].allowed)
    self.assertIn('Day2Audit', '\n'.join(logs.output))

  @parameterized.parameters(
      (models.AutonomyLevel.L2_ASSISTED, models.ExecutionMode.AUTOMATIC, True),
      (models.AutonomyLevel.L3_BOUNDED, models.ExecutionMode.DRY_RUN, True),
      (
          models.AutonomyLevel.L3_BOUNDED,
          models.ExecutionMode.NOTIFICATION_ONLY,
          True,
      ),
      (models.AutonomyLevel.L3_BOUNDED, models.ExecutionMode.AUTOMATIC, False),
  )
  def test_before_tool_callback_enforces_l3_for_canary_patch_plan(
      self,
      level: models.AutonomyLevel,
      mode: models.ExecutionMode,
      expect_blocked: bool,
  ):
    gate = guardrails.PolicyGate(configured_level=level, execution_mode=mode)
    fake_tool = mock.create_autospec(base_tool.BaseTool, instance=True)
    fake_tool.name = 'propose_canary_patch_plan'
    fake_ctx = mock.create_autospec(tool_context.ToolContext, instance=True)
    fake_ctx.agent_name = 'secops_cve_agent'

    result = gate.before_tool_callback(
        fake_tool, {'finding_id': 'CVE-2026-4305'}, fake_ctx
    )
    if expect_blocked:
      self.assertIsNotNone(result)
      self.assertEqual(result['status'], 'blocked')
      self.assertFalse(gate.audit_log[0].allowed)
    else:
      self.assertIsNone(result)
      self.assertTrue(gate.audit_log[0].allowed)

  def test_override_execution_mode_is_scoped_and_restored(self):
    gate = guardrails.PolicyGate(
        configured_level=models.AutonomyLevel.L1_PR_COPILOT,
        execution_mode=models.ExecutionMode.NOTIFICATION_ONLY,
    )
    with gate.override_execution_mode(models.ExecutionMode.DRY_RUN):
      self.assertEqual(
          gate.effective_execution_mode, models.ExecutionMode.DRY_RUN
      )
      self.assertEqual(
          gate.execution_mode, models.ExecutionMode.NOTIFICATION_ONLY
      )
    self.assertEqual(
        gate.effective_execution_mode, models.ExecutionMode.NOTIFICATION_ONLY
    )


if __name__ == '__main__':
  absltest.main()
