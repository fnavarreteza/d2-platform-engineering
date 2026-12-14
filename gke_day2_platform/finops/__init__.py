"""Per-service FinOps Foundation evaluation registry and aggregator."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

import immutabledict

from gke_day2_platform import models
from gke_day2_platform.finops import cloud_run
from gke_day2_platform.finops import cloud_sql
from gke_day2_platform.finops import common
from gke_day2_platform.finops import dataproc
from gke_day2_platform.finops import gce
from gke_day2_platform.finops import gke
from gke_day2_platform.finops import vertex_ai

ServiceFinOpsEvaluator = Callable[
    [models.CloudResourceSnapshot, Mapping[str, object] | None],
    tuple[models.FinOpsAssessment, ...],
]

EVALUATORS_BY_RESOURCE: Mapping[models.ResourceType, ServiceFinOpsEvaluator] = (
    immutabledict.immutabledict({
        models.ResourceType.GKE: gke.evaluate,
        models.ResourceType.CLOUD_RUN: cloud_run.evaluate,
        models.ResourceType.CLOUD_SQL: cloud_sql.evaluate,
        models.ResourceType.GCE: gce.evaluate,
        models.ResourceType.DATAPROC: dataproc.evaluate,
        models.ResourceType.VERTEX_AI: vertex_ai.evaluate,
    })
)

PRICING_BASIS = common.PRICING_BASIS
compute_rightsizing_totals = common.compute_rightsizing_totals
summarize_assessments = common.summarize_assessments


def evaluate_resource(
    snapshot: models.CloudResourceSnapshot,
    metrics: Mapping[str, object] | None = None,
) -> tuple[models.FinOpsAssessment, ...]:
  """Dispatches snapshot evaluation to the service's dedicated FinOps module."""
  evaluator = EVALUATORS_BY_RESOURCE[snapshot.resource_type]
  return common.sort_assessments(evaluator(snapshot, metrics))


def evaluate_snapshots(
    snapshots: Sequence[models.CloudResourceSnapshot],
    metrics_by_key: Mapping[tuple[str, str, str], Mapping[str, object]] | None = None,
) -> tuple[models.FinOpsAssessment, ...]:
  """Evaluates all scoped snapshots with their corresponding service module."""
  collected: list[models.FinOpsAssessment] = []
  lookup = metrics_by_key or {}
  for snap in snapshots:
    key = (snap.project_id, snap.resource_type.value, snap.name)
    collected.extend(EVALUATORS_BY_RESOURCE[snap.resource_type](snap, lookup.get(key)))
  return common.sort_assessments(collected)


__all__ = (
    'EVALUATORS_BY_RESOURCE',
    'PRICING_BASIS',
    'ServiceFinOpsEvaluator',
    'cloud_run',
    'cloud_sql',
    'common',
    'compute_rightsizing_totals',
    'dataproc',
    'evaluate_resource',
    'evaluate_snapshots',
    'gce',
    'gke',
    'summarize_assessments',
    'vertex_ai',
)
