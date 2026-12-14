"""Predictive Smoke Detector forecasting potential service and infra issues.

Combines pure-Python OLS trend regression (time-to-breach estimation), EWMA
baseline z-score spike detection, and slope acceleration checks over recent
time-series metrics. Reads live time series from Google Cloud Monitoring v3
when --telemetry_mode=gcp, or deterministic multi-service trajectories when
--telemetry_mode=memory.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
import dataclasses
import datetime
import math
from typing import Any, Protocol

from absl import logging
import immutabledict

from gke_day2_platform import models

DEFAULT_HORIZON_HOURS = 24.0
DEFAULT_LOOKBACK_HOURS = 8.0
_EWMA_ALPHA = 0.35

_STATUS_RANK = immutabledict.immutabledict({
    'critical_imminent': 3,
    'warning_trending': 2,
    'watch': 1,
    'healthy': 0,
})


@dataclasses.dataclass(frozen=True)
class ThresholdSpec:
  """Warning/critical limits and remediation hint for one service metric."""

  warning: float
  critical: float
  unit: str
  likely_issue: str
  recommendation: str
  remediation_action: str
  gcp_metric_type: str = ''
  gcp_scale: float = 1.0
  gcp_name_label: str = ''
  gcp_aligner: str = 'ALIGN_MEAN'


METRIC_THRESHOLDS: Mapping[tuple[models.ResourceType, str], ThresholdSpec] = (
    immutabledict.immutabledict({
        (models.ResourceType.GKE, 'memory_utilization_pct'): ThresholdSpec(
            warning=80.0,
            critical=92.0,
            unit='%',
            likely_issue='OOMKilled / pod eviction risk from sustained memory growth.',
            recommendation=(
                'Inspect heap/memory retention against the latest rollout, '
                'raise memory limits via GitOps PR, or schedule a staged restart.'
            ),
            remediation_action='propose_gitops_pr',
            gcp_metric_type='kubernetes.io/container/memory/limit_utilization',
            gcp_scale=100.0,
            gcp_name_label='container_name',
        ),
        (models.ResourceType.GKE, 'cpu_throttling_pct'): ThresholdSpec(
            warning=15.0,
            critical=30.0,
            unit='%',
            likely_issue='CPU throttling leading to cascading tail-latency spikes.',
            recommendation=(
                'Increase container CPU request/limit headroom or lower HPA '
                'CPU scaling target before traffic peaks.'
            ),
            remediation_action='propose_gitops_pr',
        ),
        (models.ResourceType.GKE, 'p99_latency_ms'): ThresholdSpec(
            warning=400.0,
            critical=800.0,
            unit='ms',
            likely_issue='Tail-latency SLO burn trending toward request timeouts.',
            recommendation=(
                'Correlate recent ReplicaSet changes and upstream dependencies; '
                'scale replicas cautiously via HPA if saturated.'
            ),
            remediation_action='assisted_scale',
        ),
        (models.ResourceType.CLOUD_RUN, 'memory_utilization_pct'): ThresholdSpec(
            warning=80.0,
            critical=92.0,
            unit='%',
            likely_issue='Cloud Run container OOM kill risk from rising memory utilization.',
            recommendation=(
                'Inspect request-scoped memory retention and increase container '
                'memory limit or lower max_instance_request_concurrency via IaC.'
            ),
            remediation_action='propose_gitops_pr',
            gcp_metric_type='run.googleapis.com/container/memory/utilizations',
            gcp_scale=100.0,
            gcp_name_label='service_name',
            gcp_aligner='ALIGN_PERCENTILE_95',
        ),
        (models.ResourceType.CLOUD_RUN, 'cpu_utilization_pct'): ThresholdSpec(
            warning=75.0,
            critical=90.0,
            unit='%',
            likely_issue='Cloud Run container CPU saturation causing request queueing.',
            recommendation=(
                'Raise max_instance_count, reduce per-instance concurrency, or '
                'allocate additional vCPU to the Cloud Run service template.'
            ),
            remediation_action='propose_gitops_pr',
            gcp_metric_type='run.googleapis.com/container/cpu/utilizations',
            gcp_scale=100.0,
            gcp_name_label='service_name',
            gcp_aligner='ALIGN_PERCENTILE_95',
        ),
        (models.ResourceType.CLOUD_RUN, 'p99_latency_ms'): ThresholdSpec(
            warning=400.0,
            critical=800.0,
            unit='ms',
            likely_issue='Cloud Run request latency SLO degradation and cold-start spikes.',
            recommendation=(
                'Review upstream timeouts, raise min_instance_count if cold '
                'starts dominate, or tune container concurrency.'
            ),
            remediation_action='assisted_scale',
            gcp_metric_type='run.googleapis.com/request_latencies',
            gcp_scale=1.0,
            gcp_name_label='service_name',
            gcp_aligner='ALIGN_PERCENTILE_99',
        ),
        (models.ResourceType.CLOUD_SQL, 'connection_utilization_pct'): ThresholdSpec(
            warning=75.0,
            critical=90.0,
            unit='%',
            likely_issue='Cloud SQL connection pool exhaustion rejecting new clients.',
            recommendation=(
                'Introduce or tighten client connection pooling (PgBouncer / '
                'ProxySQL), audit idle transactions, and verify max_connections.'
            ),
            remediation_action='propose_gitops_pr',
        ),
        (models.ResourceType.CLOUD_SQL, 'connections'): ThresholdSpec(
            warning=350.0,
            critical=450.0,
            unit='count',
            likely_issue='Cloud SQL active connection count climbing toward tier cap.',
            recommendation=(
                'Inspect client pool limits and long-lived idle connections; '
                'plan a vertical tier increase if baseline demand grew.'
            ),
            remediation_action='propose_gitops_pr',
            gcp_metric_type='cloudsql.googleapis.com/database/network/connections',
            gcp_scale=1.0,
            gcp_name_label='database_id',
        ),
        (models.ResourceType.CLOUD_SQL, 'cpu_utilization_pct'): ThresholdSpec(
            warning=75.0,
            critical=90.0,
            unit='%',
            likely_issue='Database CPU saturation causing query queueing and lock contention.',
            recommendation=(
                'Review top queries in Query Insights, add missing indexes, '
                'offload read traffic to replicas, or upgrade vCPU capacity.'
            ),
            remediation_action='propose_gitops_pr',
            gcp_metric_type='cloudsql.googleapis.com/database/cpu/utilization',
            gcp_scale=100.0,
            gcp_name_label='database_id',
        ),
        (models.ResourceType.CLOUD_SQL, 'disk_utilization_pct'): ThresholdSpec(
            warning=75.0,
            critical=90.0,
            unit='%',
            likely_issue='Database disk-full outage risk (write stalls / forced offline).',
            recommendation=(
                'Verify storage_autoresize is enabled with sufficient '
                'storage_autoresize_limit and purge stale WAL/audit bloat.'
            ),
            remediation_action='propose_gitops_pr',
            gcp_metric_type='cloudsql.googleapis.com/database/disk/utilization',
            gcp_scale=100.0,
            gcp_name_label='database_id',
        ),
        (models.ResourceType.GCE, 'cpu_utilization_pct'): ThresholdSpec(
            warning=80.0,
            critical=95.0,
            unit='%',
            likely_issue='VM CPU starvation causing slow service health checks.',
            recommendation=(
                'Check runaway processes, increase MIG autoscaling max size, '
                'or step up the VM machine shape in Terraform.'
            ),
            remediation_action='propose_gitops_pr',
            gcp_metric_type='compute.googleapis.com/instance/cpu/utilization',
            gcp_scale=100.0,
            gcp_name_label='instance_id',
        ),
        (models.ResourceType.GCE, 'disk_utilization_pct'): ThresholdSpec(
            warning=80.0,
            critical=92.0,
            unit='%',
            likely_issue='Persistent disk fill risk breaking logging and local writes.',
            recommendation=(
                'Rotate or ship verbose logs to Cloud Logging and expand the '
                'persistent disk size via declarative IaC before 90%.'
            ),
            remediation_action='propose_gitops_pr',
        ),
        (models.ResourceType.DATAPROC, 'hdfs_utilization_pct'): ThresholdSpec(
            warning=75.0,
            critical=90.0,
            unit='%',
            likely_issue='Dataproc HDFS saturation stalling Spark/Hadoop shuffle stages.',
            recommendation=(
                'Clean orphaned staging directories, move durable datasets to '
                'Cloud Storage, or attach larger worker local/persistent disks.'
            ),
            remediation_action='propose_gitops_pr',
            gcp_metric_type='dataproc.googleapis.com/cluster/hdfs/storage_utilization',
            gcp_scale=100.0,
            gcp_name_label='cluster_name',
        ),
        (models.ResourceType.VERTEX_AI, 'p99_latency_ms'): ThresholdSpec(
            warning=350.0,
            critical=700.0,
            unit='ms',
            likely_issue='Online prediction latency anomaly threatening caller timeouts.',
            recommendation=(
                'Inspect request payload drift, container saturation, and '
                'recent model version deployments; raise minReplicaCount or '
                'pre-warm autoscaling headroom.'
            ),
            remediation_action='assisted_scale',
        ),
        (models.ResourceType.VERTEX_AI, 'replica_cpu_utilization_pct'): ThresholdSpec(
            warning=75.0,
            critical=90.0,
            unit='%',
            likely_issue='Vertex AI serving replica CPU saturation and queue backlog.',
            recommendation=(
                'Increase maxReplicaCount / lower CPU autoscaling target to '
                '65% before request queueing spills into 503 errors.'
            ),
            remediation_action='propose_gitops_pr',
            gcp_metric_type='aiplatform.googleapis.com/prediction/online/cpu/utilization',
            gcp_scale=100.0,
            gcp_name_label='endpoint_id',
        ),
        (models.ResourceType.VERTEX_AI, 'accelerator_duty_cycle_pct'): ThresholdSpec(
            warning=85.0,
            critical=96.0,
            unit='%',
            likely_issue='GPU accelerator saturation risking inference queue overflow.',
            recommendation=(
                'Scale out GPU serving replicas or tune batch timeout settings '
                'on the Vertex AI endpoint.'
            ),
            remediation_action='assisted_scale',
            gcp_metric_type='aiplatform.googleapis.com/prediction/online/accelerator/duty_cycle',
            gcp_scale=1.0,
            gcp_name_label='endpoint_id',
        ),
    })
)


def linear_trend(
    xs: Sequence[float], ys: Sequence[float]
) -> tuple[float, float, float]:
  """Computes ordinary least-squares (slope_per_hour, intercept, r_squared)."""
  n = len(xs)
  if n < 2 or n != len(ys):
    return 0.0, float(ys[-1]) if ys else 0.0, 0.0
  mean_x = sum(xs) / n
  mean_y = sum(ys) / n
  sxx = sum((x - mean_x) ** 2 for x in xs)
  if sxx <= 1e-12:
    return 0.0, mean_y, 0.0
  sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
  slope = sxy / sxx
  intercept = mean_y - slope * mean_x
  sst = sum((y - mean_y) ** 2 for y in ys)
  if sst <= 1e-12:
    return 0.0, intercept, 0.0
  sse = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
  r_squared = max(0.0, min(1.0, 1.0 - (sse / sst)))
  return slope, intercept, r_squared


def ewma_and_zscore(
    ys: Sequence[float], alpha: float = _EWMA_ALPHA
) -> tuple[float, float]:
  """Computes prior-window EWMA baseline and z-score for the newest point."""
  if not ys:
    return 0.0, 0.0
  if len(ys) < 3:
    return float(ys[0]), 0.0
  history = ys[:-1]
  ewma = float(history[0])
  for val in history[1:]:
    ewma = alpha * float(val) + (1.0 - alpha) * ewma
  mean = sum(history) / len(history)
  variance = sum((v - mean) ** 2 for v in history) / len(history)
  std = math.sqrt(variance)
  delta = float(ys[-1]) - ewma
  if std <= 1e-9:
    if abs(delta) <= 1e-9:
      return ewma, 0.0
    scale = max(1.0, abs(ewma) * 0.05)
    return ewma, delta / scale
  return ewma, delta / std


def is_accelerating(xs: Sequence[float], ys: Sequence[float]) -> bool:
  """Returns True when the second-half positive slope accelerates > 25%."""
  if len(xs) < 4 or len(xs) != len(ys):
    return False
  mid = len(xs) // 2
  first_slope, _, _ = linear_trend(xs[:mid], ys[:mid])
  second_slope, _, _ = linear_trend(xs[mid:], ys[mid:])
  return second_slope > 1e-6 and second_slope > max(0.0, first_slope) * 1.25


def forecast_series(
    series: models.MetricSeries,
    horizon_hours: float = DEFAULT_HORIZON_HOURS,
) -> models.SmokeDetectorForecast:
  """Produces a deterministic early-warning forecast for one metric series."""
  if not series.values or len(series.values) != len(series.offset_hours):
    raise ValueError(
        f'MetricSeries {series.resource_name}/{series.metric_name} requires '
        'non-empty equal-length offset_hours and values.'
    )
  spec = METRIC_THRESHOLDS.get((series.resource_type, series.metric_name))
  if spec is None:
    raise ValueError(
        f'No threshold policy registered for {series.resource_type.value}/'
        f'{series.metric_name}.'
    )
  paired = sorted(zip(series.offset_hours, series.values), key=lambda p: p[0])
  xs = [float(p[0]) for p in paired]
  ys = [float(p[1]) for p in paired]
  current = ys[-1]
  slope, _, r_squared = linear_trend(xs, ys)
  baseline, z_score = ewma_and_zscore(ys)
  accelerating = is_accelerating(xs, ys)

  if current >= spec.critical:
    ttb: float | None = 0.0
  elif slope > 1e-6:
    ttb = round((spec.critical - current) / slope, 2)
  else:
    ttb = None

  predicted = round(max(0.0, current + slope * horizon_hours), 2)

  if (
      current >= spec.critical
      or (ttb is not None and ttb <= 4.0 and r_squared >= 0.50)
      or (z_score >= 3.5 and current >= spec.warning * 0.90)
  ):
    status = 'critical_imminent'
    severity = 'critical'
  elif (
      current >= spec.warning
      or (ttb is not None and ttb <= horizon_hours and r_squared >= 0.45)
      or (z_score >= 2.5 and current >= spec.warning * 0.70)
  ):
    status = 'warning_trending'
    severity = 'high'
  elif (
      (ttb is not None and ttb <= horizon_hours * 2.0 and r_squared >= 0.50)
      or (slope > 0.0 and r_squared >= 0.75 and current >= spec.warning * 0.65)
      or (z_score >= 2.0 and current > baseline)
  ):
    status = 'watch'
    severity = 'medium'
  else:
    status = 'healthy'
    severity = 'low'

  proximity_pts = min(45.0, (current / max(1e-6, spec.critical)) * 45.0)
  if ttb is not None and ttb <= 0.0:
    urgency_pts = 35.0
  elif ttb is not None and ttb <= 4.0 and r_squared >= 0.50:
    urgency_pts = 30.0
  elif ttb is not None and ttb <= horizon_hours and r_squared >= 0.45:
    urgency_pts = 22.0
  elif ttb is not None and ttb <= horizon_hours * 2.0 and r_squared >= 0.50:
    urgency_pts = 12.0
  else:
    urgency_pts = 0.0
  anomaly_pts = min(15.0, max(0.0, z_score) * 4.0)
  accel_pts = 5.0 if accelerating else 0.0
  risk_score = round(
      min(100.0, proximity_pts + urgency_pts + anomaly_pts + accel_pts), 1
  )

  sample_factor = min(1.0, len(ys) / 8.0)
  signal_factor = max(r_squared, min(1.0, max(0.0, z_score) / 4.0))
  confidence = round(
      min(0.95, max(0.35, 0.35 + 0.60 * sample_factor * signal_factor)), 2
  )

  eta_clause = (
      'breaching now'
      if ttb == 0.0
      else (f'est. breach in {ttb:.1f}h' if ttb is not None else 'no linear breach')
  )
  forecast_id = (
      f'smk-{series.resource_type.value}-{series.resource_name}-'
      f'{series.metric_name}'
  )
  summary = (
      f'[{series.resource_type.value}/{status}] {series.resource_name} '
      f'{series.metric_name}={current:.1f}{spec.unit} '
      f'(crit {spec.critical:.1f}{spec.unit}, slope {slope:+.2f}/h, '
      f'z={z_score:+.1f}, {eta_clause}).'
  )
  patch_yaml = (
      f'project_id: {series.project_id}\n'
      f'resource_type: {series.resource_type.value}\n'
      f'resource_name: {series.resource_name}\n'
      f'metric_name: {series.metric_name}\n'
      f'current_value: {round(current, 2)}\n'
      f'critical_threshold: {spec.critical}\n'
      f'time_to_breach_hours: {ttb if ttb is not None else "none"}\n'
      f'forecast_status: {status}\n'
      f'recommended_action: {spec.remediation_action}'
  )
  return models.SmokeDetectorForecast(
      forecast_id=forecast_id,
      project_id=series.project_id,
      resource_type=series.resource_type,
      location=series.location,
      resource_name=series.resource_name,
      tier=series.tier,
      metric_name=series.metric_name,
      unit=spec.unit,
      current_value=round(current, 2),
      baseline_ewma=round(baseline, 2),
      warning_threshold=spec.warning,
      critical_threshold=spec.critical,
      slope_per_hour=round(slope, 3),
      r_squared=round(r_squared, 3),
      z_score=round(z_score, 2),
      accelerating=accelerating,
      predicted_value_at_horizon=predicted,
      time_to_breach_hours=ttb,
      status=status,
      severity=severity,
      risk_score=risk_score,
      confidence=confidence,
      likely_issue=spec.likely_issue,
      summary=summary,
      recommendation=spec.recommendation,
      remediation_action=spec.remediation_action,
      remediation_patch_yaml=patch_yaml,
      recent_values=tuple(round(v, 2) for v in ys),
      source=series.source,
  )


def evaluate_series(
    all_series: Iterable[models.MetricSeries],
    *,
    horizon_hours: float = DEFAULT_HORIZON_HOURS,
    include_healthy: bool = False,
) -> tuple[
    tuple[models.SmokeDetectorForecast, ...],
    int,
    dict[str, int],
    dict[str, int],
]:
  """Evaluates metric series and summarizes counts across all statuses."""
  by_status = {
      'critical_imminent': 0,
      'warning_trending': 0,
      'watch': 0,
      'healthy': 0,
  }
  by_service: dict[str, int] = {}
  forecasts: list[models.SmokeDetectorForecast] = []
  total_series = 0
  for series in all_series:
    if (series.resource_type, series.metric_name) not in METRIC_THRESHOLDS:
      continue
    total_series += 1
    fc = forecast_series(series, horizon_hours=horizon_hours)
    by_status[fc.status] = by_status.get(fc.status, 0) + 1
    if fc.status != 'healthy':
      svc = fc.resource_type.value
      by_service[svc] = by_service.get(svc, 0) + 1
    if include_healthy or fc.status != 'healthy':
      forecasts.append(fc)
  forecasts.sort(
      key=lambda f: (_STATUS_RANK.get(f.status, 0), f.risk_score),
      reverse=True,
  )
  return tuple(forecasts), total_series, by_status, by_service


class MetricSeriesProvider(Protocol):
  """Interface supplying recent metric histories for a scoped GCP project."""

  def list_series(
      self,
      project_id: str,
      resource_types: tuple[models.ResourceType, ...],
      snapshots: Sequence[models.CloudResourceSnapshot],
      lookback_hours: float = DEFAULT_LOOKBACK_HOURS,
  ) -> tuple[models.MetricSeries, ...]:
    """Returns chronological metric histories matching project and services."""


class InMemoryMetricSeriesProvider:
  """Deterministic multi-service time series for local runs and unit tests."""

  def __init__(self, series: tuple[models.MetricSeries, ...] = ()) -> None:
    self._series = series or _default_sample_series()

  def list_series(
      self,
      project_id: str,
      resource_types: tuple[models.ResourceType, ...],
      snapshots: Sequence[models.CloudResourceSnapshot],
      lookback_hours: float = DEFAULT_LOOKBACK_HOURS,
  ) -> tuple[models.MetricSeries, ...]:
    del snapshots, lookback_hours
    wanted = set(resource_types)
    return tuple(
        s
        for s in self._series
        if s.project_id == project_id and s.resource_type in wanted
    )


class GcpCloudMonitoringSeriesProvider:
  """Live read-only connector querying Cloud Monitoring v3 time series."""

  def __init__(self, client: Any | None = None) -> None:
    self._client = client

  def _ensure_client(self) -> Any:
    if self._client is None:
      from google.cloud import monitoring_v3  # pylint: disable=g-import-not-at-top

      self._client = monitoring_v3.MetricServiceClient()
    return self._client

  def list_series(
      self,
      project_id: str,
      resource_types: tuple[models.ResourceType, ...],
      snapshots: Sequence[models.CloudResourceSnapshot],
      lookback_hours: float = DEFAULT_LOOKBACK_HOURS,
  ) -> tuple[models.MetricSeries, ...]:
    from google.cloud import monitoring_v3  # pylint: disable=g-import-not-at-top

    wanted = set(resource_types)
    tier_by_name = {s.name: s.tier for s in snapshots}
    now = datetime.datetime.now(datetime.timezone.utc)
    start = now - datetime.timedelta(hours=lookback_hours)
    interval = monitoring_v3.TimeInterval(start_time=start, end_time=now)
    client = self._ensure_client()
    collected: list[models.MetricSeries] = []
    for (res_type, metric_name), spec in METRIC_THRESHOLDS.items():
      if res_type not in wanted or not spec.gcp_metric_type:
        continue
      aligner_enum = getattr(
          monitoring_v3.Aggregation.Aligner,
          spec.gcp_aligner,
          monitoring_v3.Aggregation.Aligner.ALIGN_MEAN,
      )
      aggregation = monitoring_v3.Aggregation(
          alignment_period={'seconds': 300},
          per_series_aligner=aligner_enum,
      )
      request = monitoring_v3.ListTimeSeriesRequest(
          name=f'projects/{project_id}',
          filter=f'metric.type = "{spec.gcp_metric_type}"',
          interval=interval,
          aggregation=aggregation,
          view=monitoring_v3.ListTimeSeriesRequest.TimeSeriesView.FULL,
      )
      logging.info(
          'Querying Cloud Monitoring project=%s metric=%s',
          project_id,
          spec.gcp_metric_type,
      )
      for ts in client.list_time_series(request=request):
        res_labels = dict(ts.resource.labels)
        met_labels = dict(ts.metric.labels)
        res_name = (
            met_labels.get('instance_name')
            or res_labels.get(spec.gcp_name_label)
            or res_labels.get('pod_name')
            or 'unknown'
        )
        location = (
            res_labels.get('location')
            or res_labels.get('region')
            or res_labels.get('zone')
            or 'global'
        )
        # ListTimeSeries returns points reverse-chronologically; sort ascending.
        raw_points: list[tuple[float, float]] = []
        for pt in reversed(list(ts.points)):
          end_dt = pt.interval.end_time
          offset_h = (end_dt - now).total_seconds() / 3600.0
          val_obj = pt.value
          numeric = (
              float(val_obj.double_value)
              if val_obj.double_value
              else float(val_obj.int64_value)
          )
          raw_points.append((round(offset_h, 4), numeric * spec.gcp_scale))
        if len(raw_points) < 2:
          continue
        collected.append(
            models.MetricSeries(
                project_id=project_id,
                resource_type=res_type,
                location=location,
                resource_name=res_name,
                tier=tier_by_name.get(res_name, models.ServiceTier.TIER_2),
                metric_name=metric_name,
                unit=spec.unit,
                offset_hours=tuple(p[0] for p in raw_points),
                values=tuple(p[1] for p in raw_points),
                source='cloud_monitoring',
            )
        )
    return tuple(collected)


def _default_sample_series() -> tuple[models.MetricSeries, ...]:
  offsets = (-7.0, -6.0, -5.0, -4.0, -3.0, -2.0, -1.0, 0.0)
  return (
      models.MetricSeries(
          project_id='example-platform-pilot',
          resource_type=models.ResourceType.GKE,
          location='prod-gke-cluster-1/ecommerce-checkout',
          resource_name='checkout-api',
          tier=models.ServiceTier.TIER_0,
          metric_name='memory_utilization_pct',
          unit='%',
          offset_hours=offsets,
          values=(66.0, 69.0, 72.0, 75.5, 79.0, 82.5, 86.0, 89.5),
      ),
      models.MetricSeries(
          project_id='example-platform-pilot',
          resource_type=models.ResourceType.CLOUD_SQL,
          location='us-central1',
          resource_name='orders-pg-primary',
          tier=models.ServiceTier.TIER_0,
          metric_name='connection_utilization_pct',
          unit='%',
          offset_hours=offsets,
          values=(56.0, 58.0, 60.5, 62.5, 65.0, 67.5, 70.0, 72.5),
      ),
      models.MetricSeries(
          project_id='example-platform-pilot',
          resource_type=models.ResourceType.GCE,
          location='us-central1-a',
          resource_name='legacy-batch-vm-01',
          tier=models.ServiceTier.TIER_2,
          metric_name='cpu_utilization_pct',
          unit='%',
          offset_hours=offsets,
          values=(21.0, 22.0, 21.5, 22.5, 22.0, 21.8, 22.2, 22.0),
      ),
      models.MetricSeries(
          project_id='example-payments-prod',
          resource_type=models.ResourceType.CLOUD_RUN,
          location='us-central1',
          resource_name='billing-webhook-svc',
          tier=models.ServiceTier.TIER_1,
          metric_name='memory_utilization_pct',
          unit='%',
          offset_hours=offsets,
          values=(62.0, 64.5, 67.0, 69.5, 72.0, 74.5, 77.0, 79.5),
      ),
      models.MetricSeries(
          project_id='example-payments-prod',
          resource_type=models.ResourceType.GCE,
          location='us-central1-b',
          resource_name='hsm-proxy-vm-01',
          tier=models.ServiceTier.TIER_0,
          metric_name='disk_utilization_pct',
          unit='%',
          offset_hours=offsets,
          values=(64.0, 66.0, 68.0, 70.0, 72.0, 74.0, 76.0, 78.0),
      ),
      models.MetricSeries(
          project_id='example-analytics-prod',
          resource_type=models.ResourceType.DATAPROC,
          location='us-central1',
          resource_name='daily-etl-cluster',
          tier=models.ServiceTier.TIER_2,
          metric_name='hdfs_utilization_pct',
          unit='%',
          offset_hours=offsets,
          values=(58.0, 60.0, 62.0, 64.0, 66.0, 68.0, 70.0, 72.0),
      ),
      models.MetricSeries(
          project_id='example-analytics-prod',
          resource_type=models.ResourceType.VERTEX_AI,
          location='us-central1',
          resource_name='fraud-scoring-endpoint',
          tier=models.ServiceTier.TIER_1,
          metric_name='p99_latency_ms',
          unit='ms',
          offset_hours=offsets,
          values=(142.0, 145.0, 140.0, 148.0, 144.0, 146.0, 143.0, 320.0),
      ),
  )
