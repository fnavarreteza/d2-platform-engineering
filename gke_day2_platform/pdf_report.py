"""Executive & SRE Lead PDF report generator for Day-2 workflow runs."""

from __future__ import annotations

from collections import Counter
import datetime
import io
from typing import Mapping, Sequence
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import KeepTogether
from reportlab.platypus import PageBreak
from reportlab.platypus import Paragraph
from reportlab.platypus import SimpleDocTemplate
from reportlab.platypus import Spacer
from reportlab.platypus import Table
from reportlab.platypus import TableStyle

from gke_day2_platform import models


# Palette aligned with the Platform Engineering Cockpit
_NAVY_DARK = colors.HexColor('#13141f')
_NAVY_MID = colors.HexColor('#1c1e2e')
_INDIGO = colors.HexColor('#4f46e5')
_TEAL = colors.HexColor('#0d9488')
_SLATE_TEXT = colors.HexColor('#1e293b')
_MUTED_TEXT = colors.HexColor('#64748b')
_BORDER = colors.HexColor('#cbd5e1')
_ROW_ALT = colors.HexColor('#f8fafc')
_SURFACE = colors.HexColor('#f1f5f9')
_CRIT_RED = colors.HexColor('#dc2626')
_HIGH_ORANGE = colors.HexColor('#ea580c')
_MED_AMBER = colors.HexColor('#d97706')
_LOW_BLUE = colors.HexColor('#2563eb')
_OK_GREEN = colors.HexColor('#16a34a')

_SEVERITY_ORDER = {
    'critical': 0,
    'high': 1,
    'medium': 2,
    'low': 3,
    'info': 4,
}


def _safe(value: object, fallback: str = '--') -> str:
  text = str(value).strip() if value is not None else ''
  return xml_escape(text or fallback)


def _norm_severity(raw: str) -> str:
  val = (raw or '').strip().lower()
  if val in ('critical', 'critical_imminent', 'sev1', 'p0'):
    return 'critical'
  if val in ('high', 'warning_trending', 'sev2', 'p1'):
    return 'high'
  if val in ('medium', 'warning', 'watch', 'sev3', 'p2'):
    return 'medium'
  if val in ('low', 'info', 'healthy', 'sev4', 'p3'):
    return 'low'
  return 'medium'


def summarize_finding_severities(
    findings: Sequence[models.FindingRecord],
) -> dict[str, int]:
  counts = {'critical': 0, 'high': 0, 'medium': 0, 'low': 0}
  for item in findings:
    counts[_norm_severity(item.severity)] += 1
  return counts


def _extract_estimated_savings(
    findings: Sequence[models.FindingRecord],
) -> float:
  total = 0.0
  for f in findings:
    details = f.details or {}
    for key in (
        'estimated_monthly_savings_usd',
        'total_estimated_monthly_savings_usd',
        'monthly_savings_usd',
    ):
      raw = details.get(key)
      if isinstance(raw, (int, float)):
        total += float(raw)
        break
  return round(total, 2)


def _risk_posture(sev: Mapping[str, int]) -> tuple[str, colors.Color]:
  if sev.get('critical', 0) > 0:
    return ('CRITICAL ACTION', _CRIT_RED)
  if sev.get('high', 0) > 0:
    return ('ELEVATED RISK', _HIGH_ORANGE)
  if sev.get('medium', 0) > 0:
    return ('MODERATE', _MED_AMBER)
  return ('HEALTHY', _OK_GREEN)


def _severity_color(sev: str) -> colors.Color:
  norm = _norm_severity(sev)
  if norm == 'critical':
    return _CRIT_RED
  if norm == 'high':
    return _HIGH_ORANGE
  if norm == 'medium':
    return _MED_AMBER
  return _LOW_BLUE


def build_run_pdf_report(
    *,
    run: models.ProcessRun,
    findings: Sequence[models.FindingRecord],
    remediations: Sequence[models.RemediationRecord],
    reports: Sequence[models.AdminReportDict],
    autonomy_level: str,
    generated_by: str,
) -> bytes:
  """Generates a polished multi-page PDF report for SRE Leads & Executives."""
  buf = io.BytesIO()
  generated_utc = datetime.datetime.now(datetime.timezone.utc).strftime(
      '%Y-%m-%d %H:%M UTC'
  )

  doc = SimpleDocTemplate(
      buf,
      pagesize=LETTER,
      leftMargin=0.6 * inch,
      rightMargin=0.6 * inch,
      topMargin=0.8 * inch,
      bottomMargin=0.7 * inch,
      title=f'GCP Day-2 Executive & SRE Run Report — {run.run_id}',
      author='GCP Day-2 Agentic Engineering Platform',
  )

  base = getSampleStyleSheet()
  st_banner_title = ParagraphStyle(
      'BannerTitle',
      parent=base['Title'],
      fontName='Helvetica-Bold',
      fontSize=17,
      leading=21,
      textColor=colors.white,
      alignment=0,
      spaceAfter=4,
  )
  st_banner_sub = ParagraphStyle(
      'BannerSub',
      parent=base['Normal'],
      fontName='Helvetica',
      fontSize=9.5,
      leading=13,
      textColor=colors.HexColor('#cbd5e1'),
  )
  st_h2 = ParagraphStyle(
      'SectionH2',
      parent=base['Heading2'],
      fontName='Helvetica-Bold',
      fontSize=12.5,
      leading=16,
      textColor=_NAVY_DARK,
      spaceBefore=14,
      spaceAfter=6,
  )
  st_body = ParagraphStyle(
      'BodyTextCustom',
      parent=base['Normal'],
      fontName='Helvetica',
      fontSize=9.2,
      leading=13.5,
      textColor=_SLATE_TEXT,
      spaceAfter=6,
  )
  st_small = ParagraphStyle(
      'SmallText',
      parent=base['Normal'],
      fontName='Helvetica',
      fontSize=8,
      leading=10.8,
      textColor=_SLATE_TEXT,
  )
  st_small_bold = ParagraphStyle(
      'SmallBold',
      parent=st_small,
      fontName='Helvetica-Bold',
  )
  st_muted = ParagraphStyle(
      'MutedSmall',
      parent=st_small,
      textColor=_MUTED_TEXT,
  )
  st_kpi_label = ParagraphStyle(
      'KpiLabel',
      parent=base['Normal'],
      fontName='Helvetica-Bold',
      fontSize=7.5,
      leading=10,
      textColor=_MUTED_TEXT,
  )
  st_kpi_val = ParagraphStyle(
      'KpiVal',
      parent=base['Normal'],
      fontName='Helvetica-Bold',
      fontSize=16,
      leading=20,
      textColor=_NAVY_DARK,
  )
  st_code = ParagraphStyle(
      'CodeBlock',
      parent=base['Code'],
      fontName='Courier',
      fontSize=7.5,
      leading=9.8,
      textColor=colors.HexColor('#0f172a'),
      backColor=_SURFACE,
      leftIndent=6,
      rightIndent=6,
      spaceBefore=3,
      spaceAfter=6,
  )

  sev_counts = summarize_finding_severities(findings)
  total_findings = max(len(findings), int(run.finding_count or 0))
  est_savings = _extract_estimated_savings(findings)
  posture_label, posture_color = _risk_posture(sev_counts)
  pending_rems = [
      r for r in remediations
      if r.status in (
          models.RemediationStatus.PENDING_REVIEW,
          models.RemediationStatus.APPROVED,
      )
  ]
  cat_counts = Counter(f.category for f in findings)
  proj_counts = Counter(f.project_id for f in findings)
  proj_crit_high = Counter(
      f.project_id
      for f in findings
      if _norm_severity(f.severity) in ('critical', 'high')
  )

  story: list[object] = []

  # --- 1. Executive Header Banner ---
  scope_str = (
      f'Organization {run.organization_id}'
      if run.scope_type == models.ScopeType.ORGANIZATION
      else (
          f'Folder {run.folder_id}'
          if run.scope_type == models.ScopeType.FOLDER
          else f'{run.scope_type.value} ({len(run.target_project_ids)} project(s))'
      )
  )
  services_str = ', '.join(rt.value for rt in run.resource_types) or 'all'

  banner_table = Table(
      [[
          Paragraph(
              'GCP Day-2 Platform Engineering — Executive &amp; SRE Run Report',
              st_banner_title,
          )
      ], [
          Paragraph(
              f'Run ID: <b>{_safe(run.run_id)}</b> &nbsp;|&nbsp; '
              f'Workflow: <b>{_safe(run.workflow)}</b> &nbsp;|&nbsp; '
              f'Mode: <b>{_safe(run.execution_mode.value)}</b> &nbsp;|&nbsp; '
              f'Autonomy: <b>{_safe(autonomy_level)}</b><br/>'
              f'Scope: {_safe(scope_str)} &nbsp;|&nbsp; '
              f'Services: {_safe(services_str)} &nbsp;|&nbsp; '
              f'Generated: {_safe(generated_utc)} by {_safe(generated_by)}',
              st_banner_sub,
          )
      ]],
      colWidths=[7.3 * inch],
  )
  banner_table.setStyle(
      TableStyle([
          ('BACKGROUND', (0, 0), (-1, -1), _NAVY_DARK),
          ('LINEBELOW', (0, 1), (-1, 1), 3, _INDIGO),
          ('LEFTPADDING', (0, 0), (-1, -1), 14),
          ('RIGHTPADDING', (0, 0), (-1, -1), 14),
          ('TOPPADDING', (0, 0), (-1, 0), 12),
          ('BOTTOMPADDING', (0, 1), (-1, 1), 12),
      ])
  )
  story.append(banner_table)
  story.append(Spacer(1, 12))

  # --- 2. C-Level KPI Callout Strip ---
  st_posture_val = ParagraphStyle(
      'PostureVal',
      parent=st_kpi_val,
      fontSize=12,
      leading=16,
      textColor=posture_color,
  )
  kpi_cells = [
      [
          Paragraph('TOTAL FINDINGS', st_kpi_label),
          Paragraph('RISK POSTURE', st_kpi_label),
          Paragraph('SCOPE COVERAGE', st_kpi_label),
          Paragraph('REMEDIATIONS &amp; FINOPS', st_kpi_label),
      ],
      [
          Paragraph(str(total_findings), st_kpi_val),
          Paragraph(_safe(posture_label), st_posture_val),
          Paragraph(f'{len(run.target_project_ids)} Projects', st_kpi_val),
          Paragraph(
              f'{len(remediations)} Actions'
              + (f' / ${est_savings:,.0f}' if est_savings > 0 else ''),
              ParagraphStyle(
                  'KpiValMed', parent=st_kpi_val, fontSize=13, leading=17
              ),
          ),
      ],
      [
          Paragraph(
              f'{sev_counts["critical"]} Crit · {sev_counts["high"]} High · '
              f'{sev_counts["medium"]} Med · {sev_counts["low"]} Low',
              st_muted,
          ),
          Paragraph(f'Status: {_safe(run.status.value)}', st_muted),
          Paragraph(f'{len(run.resource_types)} GCP services', st_muted),
          Paragraph(
              f'{len(pending_rems)} awaiting human review'
              + (
                  ' · est. monthly savings'
                  if est_savings > 0
                  else f' · {len(reports)} report(s)'
              ),
              st_muted,
          ),
      ],
  ]
  kpi_table = Table(kpi_cells, colWidths=[1.825 * inch] * 4)
  kpi_table.setStyle(
      TableStyle([
          ('BACKGROUND', (0, 0), (-1, -1), _SURFACE),
          ('BOX', (0, 0), (0, -1), 0.75, _BORDER),
          ('BOX', (1, 0), (1, -1), 0.75, _BORDER),
          ('BOX', (2, 0), (2, -1), 0.75, _BORDER),
          ('BOX', (3, 0), (3, -1), 0.75, _BORDER),
          ('LINEABOVE', (0, 0), (0, 0), 2.5, _INDIGO),
          ('LINEABOVE', (1, 0), (1, 0), 2.5, posture_color),
          ('LINEABOVE', (2, 0), (2, 0), 2.5, _TEAL),
          ('LINEABOVE', (3, 0), (3, 0), 2.5, _OK_GREEN),
          ('LEFTPADDING', (0, 0), (-1, -1), 8),
          ('RIGHTPADDING', (0, 0), (-1, -1), 8),
          ('TOPPADDING', (0, 0), (-1, 0), 8),
          ('BOTTOMPADDING', (0, 2), (-1, 2), 8),
          ('VALIGN', (0, 0), (-1, -1), 'TOP'),
      ])
  )
  story.append(kpi_table)
  story.append(Spacer(1, 10))

  # --- 3. Executive Summary (C-Level) ---
  story.append(Paragraph('1. Executive Summary (C-Level Briefing)', st_h2))
  exec_bullets = [
      (
          f'<b>Operational Outcome:</b> Workflow <b>{_safe(run.workflow)}</b> '
          f'completed with status <b>{_safe(run.status.value)}</b> across '
          f'<b>{len(run.target_project_ids)}</b> Google Cloud project(s), '
          f'identifying <b>{total_findings}</b> finding(s) '
          f'({sev_counts["critical"]} critical, {sev_counts["high"]} high, '
          f'{sev_counts["medium"]} medium, {sev_counts["low"]} low).'
      ),
      (
          f'<b>Governance &amp; Safety Posture:</b> Executed under '
          f'<b>{_safe(run.execution_mode.value)}</b> mode at autonomy tier '
          f'<b>{_safe(autonomy_level)}</b>. All production Tier-0 actions '
          f'remain gated behind human approval and OPA policy guardrails; '
          f'<b>{len(pending_rems)}</b> candidate remediation(s) are queued '
          f'for SRE review.'
      ),
      (
          f'<b>Business &amp; FinOps Impact:</b> '
          + (
              f'Identified approximately <b>${est_savings:,.2f}/month</b> in '
              'reference FinOps optimization opportunities alongside security '
              'and reliability risk reductions.'
              if est_savings > 0
              else (
                  'Evaluated workload reliability, security posture, and '
                  'configuration hygiene with zero disruptive changes applied.'
              )
          )
      ),
      f'<b>Run Summary Note:</b> {_safe(run.summary, "No additional summary.")}',
  ]
  for bullet in exec_bullets:
    story.append(Paragraph(f'&bull; &nbsp;{bullet}', st_body))

  # --- 4. Distribution by Severity, Domain & Project ---
  story.append(
      Paragraph('2. Risk &amp; Findings Distribution by Domain &amp; Project', st_h2)
  )

  # Domain breakdown
  dom_rows = [[
      Paragraph('<b>Domain / Category</b>', st_small_bold),
      Paragraph('<b>Findings Qty</b>', st_small_bold),
      Paragraph('<b>Share</b>', st_small_bold),
  ]]
  if cat_counts:
    for cat, cnt in cat_counts.most_common():
      pct = (cnt / len(findings) * 100.0) if findings else 0.0
      dom_rows.append([
          Paragraph(_safe(cat), st_small),
          Paragraph(str(cnt), st_small),
          Paragraph(f'{pct:.0f}%', st_small),
      ])
  else:
    dom_rows.append([
        Paragraph('No findings recorded in this run', st_muted),
        Paragraph('0', st_muted),
        Paragraph('0%', st_muted),
    ])

  dom_table = Table(dom_rows, colWidths=[1.8 * inch, 0.9 * inch, 0.7 * inch])
  dom_table.setStyle(
      TableStyle([
          ('BACKGROUND', (0, 0), (-1, 0), _NAVY_MID),
          ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
          ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, _ROW_ALT]),
          ('GRID', (0, 0), (-1, -1), 0.5, _BORDER),
          ('LEFTPADDING', (0, 0), (-1, -1), 6),
          ('RIGHTPADDING', (0, 0), (-1, -1), 6),
          ('TOPPADDING', (0, 0), (-1, -1), 5),
          ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
      ])
  )

  # Project breakdown
  proj_rows = [[
      Paragraph('<b>GCP Project</b>', st_small_bold),
      Paragraph('<b>Total</b>', st_small_bold),
      Paragraph('<b>Crit / High</b>', st_small_bold),
  ]]
  display_projects = list(run.target_project_ids)[:12]
  if display_projects:
    for pid in display_projects:
      proj_rows.append([
          Paragraph(_safe(pid), st_small),
          Paragraph(str(proj_counts.get(pid, 0)), st_small),
          Paragraph(str(proj_crit_high.get(pid, 0)), st_small),
      ])
    if len(run.target_project_ids) > 12:
      proj_rows.append([
          Paragraph(
              f'+ {len(run.target_project_ids) - 12} additional project(s)',
              st_muted,
          ),
          Paragraph('--', st_muted),
          Paragraph('--', st_muted),
      ])
  else:
    proj_rows.append([
        Paragraph('No projects listed', st_muted),
        Paragraph('0', st_muted),
        Paragraph('0', st_muted),
    ])

  proj_table = Table(proj_rows, colWidths=[2.2 * inch, 0.7 * inch, 0.8 * inch])
  proj_table.setStyle(
      TableStyle([
          ('BACKGROUND', (0, 0), (-1, 0), _NAVY_MID),
          ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
          ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, _ROW_ALT]),
          ('GRID', (0, 0), (-1, -1), 0.5, _BORDER),
          ('LEFTPADDING', (0, 0), (-1, -1), 6),
          ('RIGHTPADDING', (0, 0), (-1, -1), 6),
          ('TOPPADDING', (0, 0), (-1, -1), 5),
          ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
      ])
  )

  # Style header paragraphs white inside dark header row
  for tbl in (dom_table, proj_table):
    for cell in tbl._cellvalues[0]:
      cell.style = ParagraphStyle(
          'TblHdrWhite', parent=st_small_bold, textColor=colors.white
      )

  side_by_side = Table(
      [[dom_table, proj_table]],
      colWidths=[3.55 * inch, 3.75 * inch],
  )
  side_by_side.setStyle(
      TableStyle([
          ('VALIGN', (0, 0), (-1, -1), 'TOP'),
          ('LEFTPADDING', (0, 0), (-1, -1), 0),
          ('RIGHTPADDING', (0, 0), (-1, -1), 0),
          ('TOPPADDING', (0, 0), (-1, -1), 0),
          ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
      ])
  )
  story.append(side_by_side)

  # --- 5. SRE Lead Technical Findings Register ---
  story.append(PageBreak())
  story.append(
      Paragraph(
          f'3. SRE Lead Technical Findings Register ({len(findings)} Findings)',
          st_h2,
      )
  )

  hdr_style = ParagraphStyle(
      'HdrWhite', parent=st_small_bold, textColor=colors.white
  )
  sorted_findings = sorted(
      findings,
      key=lambda f: (
          _SEVERITY_ORDER.get(_norm_severity(f.severity), 9),
          f.project_id,
          f.category,
      ),
  )

  if sorted_findings:
    f_rows = [[
        Paragraph('Severity', hdr_style),
        Paragraph('Category', hdr_style),
        Paragraph('Project / Service / Resource', hdr_style),
        Paragraph('Finding Summary &amp; Technical Context', hdr_style),
    ]]
    for item in sorted_findings[:150]:
      sev_norm = _norm_severity(item.severity).upper()
      sev_style = ParagraphStyle(
          f'Sev_{sev_norm}',
          parent=st_small_bold,
          textColor=_severity_color(item.severity),
      )
      res_line = (
          f'<b>{_safe(item.project_id)}</b><br/>'
          f'{_safe(item.resource_type.value)} / {_safe(item.resource_name)}'
      )
      if item.location:
        res_line += f' ({_safe(item.location)})'
      detail_bits: list[str] = []
      rec = (item.details or {}).get('recommendation')
      if rec:
        detail_bits.append(f'<i>Action:</i> {_safe(rec)}')
      sav = (item.details or {}).get('estimated_monthly_savings_usd')
      if isinstance(sav, (int, float)) and sav > 0:
        detail_bits.append(f'<i>Est. savings:</i> ${sav:,.2f}/mo')
      summary_html = _safe(item.summary)
      if detail_bits:
        summary_html += '<br/>' + ' &nbsp;|&nbsp; '.join(detail_bits)

      f_rows.append([
          Paragraph(sev_norm, sev_style),
          Paragraph(_safe(item.category), st_small),
          Paragraph(res_line, st_small),
          Paragraph(summary_html, st_small),
      ])

    f_table = Table(
        f_rows,
        colWidths=[0.75 * inch, 0.95 * inch, 2.05 * inch, 3.55 * inch],
        repeatRows=1,
    )
    f_table.setStyle(
        TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), _NAVY_MID),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, _ROW_ALT]),
            ('GRID', (0, 0), (-1, -1), 0.4, _BORDER),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ])
    )
    story.append(f_table)
    if len(sorted_findings) > 150:
      story.append(
          Paragraph(
              f'Showing top 150 prioritized findings out of '
              f'{len(sorted_findings)} total.',
              st_muted,
          )
      )
  else:
    story.append(
        Paragraph(
            'No operational, drift, FinOps, security, or Smoke Detector '
            'findings were detected for the selected scope in this run.',
            st_body,
        )
    )

  # --- 6. SRE Actionable Remediation & Patch Queue ---
  story.append(
      Paragraph(
          f'4. SRE Remediation &amp; Patch Queue ({len(remediations)} Items)',
          st_h2,
      )
  )
  if remediations:
    r_rows = [[
        Paragraph('ID / Tier', hdr_style),
        Paragraph('Resource', hdr_style),
        Paragraph('Action / Status', hdr_style),
        Paragraph('Recommendation &amp; Guardrails', hdr_style),
    ]]
    for rem in remediations[:80]:
      r_rows.append([
          Paragraph(
              f'<b>{_safe(rem.remediation_id)}</b><br/>{_safe(rem.service_tier.value)}',
              st_small,
          ),
          Paragraph(
              f'{_safe(rem.project_id)}<br/>'
              f'{_safe(rem.resource_type.value)} / {_safe(rem.resource_name)}',
              st_small,
          ),
          Paragraph(
              f'<b>{_safe(rem.action_type)}</b><br/>'
              f'Status: {_safe(rem.status.value)}<br/>'
              f'Conf: {rem.confidence:.2f}',
              st_small,
          ),
          Paragraph(
              f'{_safe(rem.summary)}<br/>'
              + (
                  f'<i>Rec:</i> {_safe(rem.recommendation)}'
                  if rem.recommendation
                  else ''
              ),
              st_small,
          ),
      ])
    r_table = Table(
        r_rows,
        colWidths=[1.15 * inch, 1.85 * inch, 1.35 * inch, 2.95 * inch],
        repeatRows=1,
    )
    r_table.setStyle(
        TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), _NAVY_MID),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, _ROW_ALT]),
            ('GRID', (0, 0), (-1, -1), 0.4, _BORDER),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ])
    )
    story.append(r_table)

    # Top patch snippets for SRE Lead
    patched = [r for r in remediations if (r.recommended_patch_yaml or '').strip()][:5]
    if patched:
      story.append(Spacer(1, 8))
      story.append(
          Paragraph('Selected Recommended Patch Templates (Top 5)', st_small_bold)
      )
      for rem in patched:
        snippet = (rem.recommended_patch_yaml or '').strip()[:900]
        block = [
            Paragraph(
                f'<b>{_safe(rem.remediation_id)}</b> — '
                f'{_safe(rem.project_id)} / {_safe(rem.resource_name)}',
                st_muted,
            ),
            Paragraph(_safe(snippet).replace('\n', '<br/>'), st_code),
        ]
        story.append(KeepTogether(block))
  else:
    story.append(
        Paragraph('No candidate remediations were queued by this run.', st_body)
    )

  # --- 7. Governance, Notifications & Essential Contacts Audit ---
  story.append(
      Paragraph(
          f'5. Governance, Essential Contacts &amp; Run Metadata ({len(reports)} Report(s))',
          st_h2,
      )
  )
  meta_rows = [[
      Paragraph('Run Metadata Field', hdr_style),
      Paragraph('Value', hdr_style),
  ], [
      Paragraph('Run ID', st_small_bold),
      Paragraph(_safe(run.run_id), st_small),
  ], [
      Paragraph('Initiated By', st_small_bold),
      Paragraph(_safe(run.initiated_by), st_small),
  ], [
      Paragraph('Started / Finished (UTC)', st_small_bold),
      Paragraph(
          f'{_safe(run.started_at_utc)} &rarr; {_safe(run.finished_at_utc)}',
          st_small,
      ),
  ], [
      Paragraph('Evaluated Projects', st_small_bold),
      Paragraph(
          _safe(', '.join(run.target_project_ids) or 'none'), st_small
      ),
  ]]
  meta_table = Table(meta_rows, colWidths=[1.9 * inch, 5.4 * inch])
  meta_table.setStyle(
      TableStyle([
          ('BACKGROUND', (0, 0), (-1, 0), _NAVY_MID),
          ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, _ROW_ALT]),
          ('GRID', (0, 0), (-1, -1), 0.4, _BORDER),
          ('VALIGN', (0, 0), (-1, -1), 'TOP'),
          ('LEFTPADDING', (0, 0), (-1, -1), 6),
          ('RIGHTPADDING', (0, 0), (-1, -1), 6),
          ('TOPPADDING', (0, 0), (-1, -1), 4),
          ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
      ])
  )
  story.append(meta_table)

  if reports:
    story.append(Spacer(1, 8))
    rep_rows = [[
        Paragraph('Report ID', hdr_style),
        Paragraph('Project / Service', hdr_style),
        Paragraph('Disposition / Delivery', hdr_style),
        Paragraph('Essential Contacts Categories', hdr_style),
    ]]
    for rep in reports[:40]:
      cats = ', '.join(rep.get('contact_categories', ())) or '--'
      recip_count = len(rep.get('recipients', ()))
      rep_rows.append([
          Paragraph(_safe(rep.get('report_id')), st_small),
          Paragraph(
              f'{_safe(rep.get("project_id"))} / {_safe(rep.get("resource_type"))}',
              st_small,
          ),
          Paragraph(
              f'{_safe(rep.get("disposition"))} / {_safe(rep.get("delivery_status"))}',
              st_small,
          ),
          Paragraph(f'{_safe(cats)} ({recip_count} recipient(s))', st_small),
      ])
    rep_table = Table(
        rep_rows,
        colWidths=[1.3 * inch, 1.9 * inch, 1.9 * inch, 2.2 * inch],
        repeatRows=1,
    )
    rep_table.setStyle(
        TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), _NAVY_MID),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, _ROW_ALT]),
            ('GRID', (0, 0), (-1, -1), 0.4, _BORDER),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ])
    )
    story.append(rep_table)

  def _draw_chrome(canvas, doc_obj):
    canvas.saveState()
    w, h = LETTER
    canvas.setStrokeColor(_BORDER)
    canvas.setLineWidth(0.5)
    # Top running header (skip on cover banner page 1)
    if doc_obj.page > 1:
      canvas.setFont('Helvetica-Bold', 8)
      canvas.setFillColor(_NAVY_DARK)
      canvas.drawString(
          0.6 * inch,
          h - 0.5 * inch,
          f'GCP Day-2 Platform Engineering Report — Run {run.run_id}',
      )
      canvas.setFont('Helvetica', 8)
      canvas.setFillColor(_MUTED_TEXT)
      canvas.drawRightString(
          w - 0.6 * inch,
          h - 0.5 * inch,
          f'Workflow: {run.workflow} | Mode: {run.execution_mode.value}',
      )
      canvas.line(0.6 * inch, h - 0.56 * inch, w - 0.6 * inch, h - 0.56 * inch)
    # Bottom running footer
    canvas.line(0.6 * inch, 0.52 * inch, w - 0.6 * inch, 0.52 * inch)
    canvas.setFont('Helvetica', 7.5)
    canvas.setFillColor(_MUTED_TEXT)
    canvas.drawString(
        0.6 * inch,
        0.38 * inch,
        f'Confidential — Prepared for C-Level Executive & SRE Leadership · {generated_utc}',
    )
    canvas.drawRightString(w - 0.6 * inch, 0.38 * inch, f'Page {doc_obj.page}')
    canvas.restoreState()

  doc.build(story, onFirstPage=_draw_chrome, onLaterPages=_draw_chrome)
  return buf.getvalue()
