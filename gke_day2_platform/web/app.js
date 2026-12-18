(() => {
  'use strict';

  const state = {
    me: null,
    session: null,
    entered: false,
    persona: 'all',
    projects: [],
    selectedProjectIds: [],
    settings: null,
    finops: null,
    smoke: null,
    security: null,
    processes: [],
    reports: [],
    remediations: [],
  };
  const $ = (id) => document.getElementById(id);

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function showBanner(message, isError = false) {
    const banner = $('status-banner');
    banner.textContent = message;
    banner.classList.toggle('error', isError);
    banner.classList.remove('hidden');
  }

  async function api(path, options = {}) {
    const headers = Object.assign({ 'Content-Type': 'application/json' }, options.headers || {});
    const resp = await fetch(path, Object.assign({}, options, { headers }));
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const body = await resp.json();
        if (body.detail) detail = body.detail;
      } catch (_) {}
      throw new Error(detail);
    }
    return resp.json();
  }

  function modeBadgeClass(mode) {
    if (mode === 'dry_run') return 'badge badge-dry';
    if (mode === 'automatic') return 'badge badge-auto';
    return 'badge badge-notify';
  }

  function statusBadgeClass(status) {
    if (['completed', 'executed', 'sent', 'approved', 'VALID', 'healthy'].includes(status)) return 'badge badge-ok';
    if (['failed', 'rejected', 'cancelled', 'INVALID', 'no_contacts_found', 'critical_imminent', 'high'].includes(status)) return 'badge badge-danger';
    if (['dry_run_preview', 'simulated_dry_run', 'dry_run', 'warning_trending', 'watch', 'medium'].includes(status)) return 'badge badge-dry';
    return 'badge badge-notify';
  }

  function renderSparkline(values, warn, crit) {
    const ns = 'http://www.w3.org/2000/svg';
    const w = 96;
    const h = 28;
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
    svg.setAttribute('class', 'sparkline');
    svg.setAttribute('aria-hidden', 'true');
    if (!values || values.length < 2) return svg;
    const minVal = Math.min(...values, warn * 0.5);
    const maxVal = Math.max(...values, crit);
    const span = Math.max(1e-6, maxVal - minVal);
    const yOf = (v) => (h - 3 - ((v - minVal) / span) * (h - 6)).toFixed(1);
    const critLine = document.createElementNS(ns, 'line');
    critLine.setAttribute('x1', '0');
    critLine.setAttribute('x2', String(w));
    critLine.setAttribute('y1', yOf(crit));
    critLine.setAttribute('y2', yOf(crit));
    critLine.setAttribute('stroke', '#f2b8b5');
    critLine.setAttribute('stroke-dasharray', '2,2');
    svg.appendChild(critLine);
    const pts = values.map((v, idx) => {
      const x = ((idx / (values.length - 1)) * (w - 4) + 2).toFixed(1);
      return `${x},${yOf(v)}`;
    }).join(' ');
    const poly = document.createElementNS(ns, 'polyline');
    poly.setAttribute('fill', 'none');
    poly.setAttribute('stroke', values[values.length - 1] >= warn ? '#c5221f' : '#1a73e8');
    poly.setAttribute('stroke-width', '1.8');
    poly.setAttribute('points', pts);
    svg.appendChild(poly);
    return svg;
  }

  async function loadFinops() {
    const params = new URLSearchParams();
    const service = $('finops-filter-service').value;
    if (service) params.set('resource_types', service);
    const qs = params.toString() ? `?${params.toString()}` : '';
    const data = await api(`/v1/finops/summary${qs}`);
    if (!service) state.finops = data;
    $('finops-kpi-cost').textContent = `$${Number(data.total_estimated_monthly_cost_usd || 0).toFixed(2)}`;
    $('finops-kpi-savings').textContent = `$${Number(data.total_estimated_monthly_savings_usd || 0).toFixed(2)}`;
    $('finops-kpi-compliance').textContent = `${data.allocation_compliance_pct}%`;
    $('finops-kpi-count').textContent = String(data.assessment_count);
    $('finops-basis-note').textContent = `Pricing basis: ${data.pricing_basis} (reference estimates for prioritization, not Cloud Billing invoice actuals).`;
    const chips = $('finops-capability-chips');
    chips.replaceChildren();
    Object.entries(data.by_capability || {}).forEach(([cap, count]) => {
      chips.appendChild(el('span', 'badge badge-neutral', `${cap}: ${count}`));
    });
    const body = $('finops-body');
    body.replaceChildren();
    if (!data.assessments.length) {
      body.appendChild(emptyRow(6, 'No FinOps Foundation assessments for the active scope/filter.'));
      return;
    }
    data.assessments.forEach((item) => {
      const tr = document.createElement('tr');
      const domTd = document.createElement('td');
      domTd.append(el('div', '', item.framework_capability), el('div', 'muted', item.framework_domain));
      const sevTd = document.createElement('td');
      sevTd.appendChild(el('span', statusBadgeClass(item.severity), item.severity));
      const recTd = document.createElement('td');
      recTd.append(el('div', '', item.summary), el('div', 'muted', item.recommendation));
      tr.append(
        el('td', '', item.rule_id),
        domTd,
        el('td', '', `${item.project_id} / ${item.resource_type} / ${item.resource_name}`),
        sevTd,
        el('td', '', `$${Number(item.estimated_monthly_savings_usd || 0).toFixed(2)}`),
        recTd
      );
      body.appendChild(tr);
    });
  }

  async function loadSmokeDetector() {
    const params = new URLSearchParams({
      horizon_hours: $('smoke-horizon').value || '24',
      include_healthy: String($('smoke-include-healthy').checked),
    });
    const service = $('smoke-filter-service').value;
    if (service) params.set('resource_types', service);
    const data = await api(`/v1/smoke-detector/forecast?${params.toString()}`);
    if (!service) state.smoke = data;
    $('smoke-kpi-imminent').textContent = String(data.imminent_count);
    $('smoke-kpi-warning').textContent = String(data.warning_count);
    $('smoke-kpi-watch').textContent = String(data.watch_count);
    $('smoke-kpi-series').textContent = String(data.monitored_series_count);
    const body = $('smoke-body');
    body.replaceChildren();
    if (!data.forecasts.length) {
      body.appendChild(emptyRow(7, 'No emerging anomalies forecasted within the selected horizon.'));
      return;
    }
    data.forecasts.forEach((fc) => {
      const tr = document.createElement('tr');
      const statusTd = document.createElement('td');
      statusTd.append(
        el('span', statusBadgeClass(fc.status), fc.status),
        el('div', 'muted', `risk ${fc.risk_score}/100 · conf ${fc.confidence}`)
      );
      const trendTd = document.createElement('td');
      trendTd.append(
        renderSparkline(fc.recent_values, fc.warning_threshold, fc.critical_threshold),
        el('div', 'muted', `${fc.slope_per_hour >= 0 ? '+' : ''}${fc.slope_per_hour}/h · z=${fc.z_score}`)
      );
      const eta = fc.time_to_breach_hours === 0
        ? 'breaching now'
        : (fc.time_to_breach_hours !== null && fc.time_to_breach_hours !== undefined ? `${fc.time_to_breach_hours}h` : 'stable');
      const issueTd = document.createElement('td');
      issueTd.append(el('div', '', fc.likely_issue), el('div', 'muted', fc.recommendation));
      tr.append(
        statusTd,
        el('td', '', `${fc.project_id} / ${fc.resource_type} / ${fc.resource_name}`),
        el('td', '', fc.metric_name),
        el('td', '', `${fc.current_value}${fc.unit} / ${fc.critical_threshold}${fc.unit}`),
        trendTd,
        el('td', '', eta),
        issueTd
      );
      body.appendChild(tr);
    });
  }

  function hasRole(required) {
    if (!state.me) return false;
    if (required === 'admin') return state.me.role === 'admin';
    if (required === 'operator') return state.me.role === 'admin' || state.me.role === 'operator';
    return true;
  }

  function applyRoleVisibility() {
    document.querySelectorAll('[data-requires]').forEach((node) => {
      node.classList.toggle('hidden', !hasRole(node.dataset.requires));
    });
    $('users-admin-card').classList.toggle('hidden', !hasRole('admin'));
  }

  function updateProjectChecklistCounts() {
    const total = state.projects.length;
    const setSelected = state.selectedProjectIds.length;
    $('setting-projects-count').textContent = `${setSelected} of ${total} selected`;
    const procSelected = checkedValues('proc_target_project').length;
    $('proc-projects-count').textContent = `${procSelected} of ${total} selected`;
  }

  function renderProjectChecklist(containerId, inputName, selectedSet, filterText = '') {
    const container = $(containerId);
    container.replaceChildren();
    const query = filterText.trim().toLowerCase();
    const visible = state.projects.filter((p) => !query || p.project_id.toLowerCase().includes(query));
    if (!visible.length) {
      container.appendChild(el('span', 'muted', state.projects.length ? 'No projects match filter.' : 'No organization projects loaded.'));
      updateProjectChecklistCounts();
      return;
    }
    visible.forEach((p) => {
      const label = document.createElement('label');
      label.className = 'project-check-item';
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.name = inputName;
      input.value = p.project_id;
      input.checked = selectedSet.has(p.project_id);
      input.addEventListener('change', () => {
        if (inputName === 'setting_target_project') {
          const next = new Set(state.selectedProjectIds);
          if (input.checked) {
            next.add(p.project_id);
          } else {
            next.delete(p.project_id);
          }
          state.selectedProjectIds = state.projects.map((item) => item.project_id).filter((id) => next.has(id));
          const scopeEl = $('setting-scope-type');
          if (!input.checked && (scopeEl.value === 'organization' || scopeEl.value === 'folder')) {
            scopeEl.value = state.selectedProjectIds.length === 1 ? 'single_project' : 'multi_project';
            toggleSettingsScopeInputs();
          } else if (state.selectedProjectIds.length > 1 && scopeEl.value === 'single_project') {
            scopeEl.value = 'multi_project';
            toggleSettingsScopeInputs();
          }
        }
        updateProjectChecklistCounts();
      });
      const code = el('code', '', p.project_id);
      label.append(input, code);
      container.appendChild(label);
    });
    updateProjectChecklistCounts();
  }

  function populateProjectSelects() {
    const targets = [$('setting-project'), $('proc-project'), $('contacts-project')];
    const desiredDefault = state.settings ? state.settings.default_project_id : '';
    targets.forEach((select) => {
      const prev = select.value || desiredDefault;
      select.replaceChildren();
      const ids = state.projects.map((p) => p.project_id);
      if (prev && !ids.includes(prev)) ids.unshift(prev);
      ids.forEach((pid) => {
        const opt = document.createElement('option');
        opt.value = pid;
        opt.textContent = pid;
        select.appendChild(opt);
      });
      if (prev) select.value = prev;
    });

    const filter = $('report-filter-project');
    const prevFilter = filter.value;
    filter.replaceChildren(el('option', '', 'All projects'));
    filter.firstChild.value = '';
    state.projects.forEach((p) => {
      const opt = el('option', '', p.project_id);
      opt.value = p.project_id;
      filter.appendChild(opt);
    });
    filter.value = prevFilter;

    const selectedSet = new Set(state.selectedProjectIds);
    renderProjectChecklist('setting-project-checklist', 'setting_target_project', selectedSet, $('setting-project-search').value);
    renderProjectChecklist('proc-project-checklist', 'proc_target_project', selectedSet);
  }

  async function loadOrgProjects(orgId) {
    const trimmed = (orgId || '').trim();
    const qs = trimmed ? `?organization_id=${encodeURIComponent(trimmed)}` : '';
    const data = await api(`/v1/projects${qs}`);
    state.projects = data.projects || [];
    state.selectedProjectIds = (data.selected_project_ids && data.selected_project_ids.length)
      ? data.selected_project_ids
      : state.projects.filter((p) => p.selected).map((p) => p.project_id);
    if (!state.selectedProjectIds.length && state.settings && state.settings.target_project_ids) {
      state.selectedProjectIds = state.settings.target_project_ids;
    }
    $('kpi-projects').textContent = String(state.projects.length);
    populateProjectSelects();
    return data;
  }

  function checkedValues(name) {
    return Array.from(document.querySelectorAll(`input[name="${name}"]:checked`)).map((n) => n.value);
  }

  function setCheckedValues(name, values) {
    const allowed = new Set(values || []);
    document.querySelectorAll(`input[name="${name}"]`).forEach((n) => {
      n.checked = allowed.has(n.value);
    });
  }

  function toggleSettingsScopeInputs() {
    const scope = $('setting-scope-type').value;
    $('setting-folder-wrap').classList.toggle('hidden', scope !== 'folder');
    if (scope === 'organization') {
      $('setting-projects-hint').textContent = 'Entire Organization scope evaluates every active project in the organization. Uncheck any project below to switch to Selected Projects scope.';
    } else if (scope === 'folder') {
      $('setting-projects-hint').textContent = 'Folder scope evaluates every active project in the folder above. Uncheck any project below to switch to Selected Projects scope.';
    } else {
      $('setting-projects-hint').textContent = 'Select the organization projects you want this solution to monitor and evaluate.';
    }
  }

  function toggleProcessScopeInputs() {
    const scope = $('proc-scope-type').value;
    $('proc-single-wrap').classList.toggle('hidden', scope !== 'single_project');
    $('proc-multi-wrap').classList.toggle('hidden', scope !== 'multi_project');
    $('proc-folder-wrap').classList.toggle('hidden', scope !== 'folder');
    $('proc-org-wrap').classList.toggle('hidden', scope !== 'organization');
  }

  function readProcessScopePayload() {
    const scopeType = $('proc-scope-type').value;
    if (scopeType === 'single_project') {
      return { scope_type: scopeType, project_ids: [$('proc-project').value].filter(Boolean), folder_id: '', organization_id: '' };
    }
    if (scopeType === 'multi_project') {
      return { scope_type: scopeType, project_ids: checkedValues('proc_target_project'), folder_id: '', organization_id: '' };
    }
    if (scopeType === 'folder') {
      return { scope_type: scopeType, project_ids: [], folder_id: $('proc-folder-id').value.trim(), organization_id: '' };
    }
    return { scope_type: scopeType, project_ids: [], folder_id: '', organization_id: $('proc-org-id').value.trim() };
  }

  function renderSettings(settings) {
    state.settings = settings;
    $('active-scope-badge').textContent = settings.scope_type === 'organization'
      ? `scope: org/${settings.organization_id}`
      : (settings.scope_type === 'folder'
        ? `scope: folder/${settings.folder_id}`
        : `scope: ${settings.scope_type} (${(settings.target_project_ids || []).length})`);
    $('active-mode-badge').textContent = `mode: ${settings.execution_mode}`;
    $('active-mode-badge').className = modeBadgeClass(settings.execution_mode);
    $('active-level-badge').textContent = `level: ${settings.autonomy_level}`;
    $('kpi-mode').textContent = settings.execution_mode;
    $('kpi-level').textContent = settings.autonomy_level;
    const radio = document.querySelector(`input[name="execution_mode"][value="${settings.execution_mode}"]`);
    if (radio) radio.checked = true;
    $('setting-level').value = settings.autonomy_level;
    $('setting-confidence').value = settings.min_confidence;
    $('setting-blast-radius').value = settings.max_blast_radius_ratio;
    $('setting-scope-type').value = settings.scope_type;
    $('setting-folder-id').value = settings.folder_id || '';
    $('setting-org-id').value = settings.organization_id || '';
    setCheckedValues('setting_resource_type', settings.enabled_resource_types);
    toggleSettingsScopeInputs();
    if (settings.scope_type === 'single_project' || settings.scope_type === 'multi_project') {
      state.selectedProjectIds = settings.target_project_ids || [];
    } else if (state.projects.length) {
      state.selectedProjectIds = state.projects.map((p) => p.project_id);
    }
    if (state.projects.length) {
      populateProjectSelects();
    }
    $('setting-project').value = settings.default_project_id;
    if (!$('proc-folder-id').value && settings.folder_id) {
      $('proc-folder-id').value = settings.folder_id;
    }
    if (!$('proc-org-id').value && settings.organization_id) {
      $('proc-org-id').value = settings.organization_id;
    }
  }

  function emptyRow(colspan, message) {
    const tr = document.createElement('tr');
    const td = el('td', 'muted', message);
    td.colSpan = colspan;
    tr.appendChild(td);
    return tr;
  }

  function renderFindingsCell(run) {
    const td = document.createElement('td');
    const qty = Number(run.finding_count || 0);
    const sev = run.severity_counts || {};
    const crit = Number(sev.critical || 0);
    const high = Number(sev.high || 0);
    const med = Number(sev.medium || 0);
    const low = Number(sev.low || 0);
    let badgeClass = 'badge badge-ok';
    if (crit > 0) badgeClass = 'badge badge-danger';
    else if (high > 0) badgeClass = 'badge badge-dry';
    else if (qty > 0) badgeClass = 'badge badge-notify';
    td.appendChild(el('span', badgeClass, `${qty} finding${qty === 1 ? '' : 's'}`));
    if (qty > 0) {
      const parts = [];
      if (crit > 0) parts.push(`${crit} crit`);
      if (high > 0) parts.push(`${high} high`);
      if (med > 0) parts.push(`${med} med`);
      if (low > 0) parts.push(`${low} low`);
      if (parts.length) {
        td.appendChild(el('div', 'muted', parts.join(' · ')));
      }
    }
    return td;
  }

  function makePdfLink(run, label) {
    const link = el('a', 'btn btn-primary btn-sm', label);
    link.href = run.pdf_report_url || `/v1/processes/${encodeURIComponent(run.run_id)}/report.pdf`;
    link.setAttribute('download', `day2-run-${run.run_id}-report.pdf`);
    link.title = 'Download Executive & SRE Lead PDF Report';
    return link;
  }

  async function loadProcesses() {
    const data = await api('/v1/processes');
    state.processes = data.processes || [];
    const body = $('processes-body');
    body.replaceChildren();
    if (!data.processes.length) {
      body.appendChild(emptyRow(9, 'No process runs yet. Launch a workflow above.'));
      return;
    }
    data.processes.forEach((run) => {
      const tr = document.createElement('tr');
      const scopeLabel = run.scope_type === 'organization'
        ? `org/${run.organization_id} (${run.target_project_ids.length})`
        : (run.scope_type === 'folder'
          ? `folder/${run.folder_id} (${run.target_project_ids.length})`
          : (run.target_project_ids || []).join(', '));
      const summaryTd = document.createElement('td');
      summaryTd.append(
        el('div', '', run.summary || '--'),
        el(
          'div',
          'muted',
          `${Number(run.finding_count || 0)} finding(s) · ${Number(run.remediation_count || 0)} remediation(s) · ${(run.report_ids || []).length} report(s)`
        )
      );
      tr.append(
        el('td', '', run.run_id),
        el('td', '', scopeLabel),
        el('td', '', (run.resource_types || []).join(', ')),
        el('td', '', run.workflow),
        (() => { const td = document.createElement('td'); td.appendChild(el('span', modeBadgeClass(run.execution_mode), run.execution_mode)); return td; })(),
        (() => { const td = document.createElement('td'); td.appendChild(el('span', statusBadgeClass(run.status), run.status)); return td; })(),
        renderFindingsCell(run),
        summaryTd,
        (() => {
          const td = document.createElement('td');
          const wrap = el('div', 'actions');
          wrap.appendChild(makePdfLink(run, 'Download PDF'));
          if (hasRole('operator') && (run.status === 'queued' || run.status === 'running')) {
            const btn = el('button', 'btn btn-danger btn-sm', 'Cancel');
            btn.type = 'button';
            btn.addEventListener('click', async () => {
              try {
                await api(`/v1/processes/${encodeURIComponent(run.run_id)}/cancel`, { method: 'POST' });
                showBanner(`Cancelled ${run.run_id}.`);
                await refreshAll();
              } catch (err) {
                showBanner(err.message, true);
              }
            });
            wrap.appendChild(btn);
          }
          td.appendChild(wrap);
          return td;
        })()
      );
      body.appendChild(tr);
    });
  }

  function openReportDetail(report) {
    $('report-detail-title').textContent = `Report ${report.report_id} (${report.project_id} · ${report.resource_type})`;
    $('report-detail-meta').textContent = `Resource: ${report.resource_name || 'n/a'} · Disposition: ${report.disposition} · Delivery: ${report.delivery_status} · Categories: ${report.contact_categories.join(', ')} · Recipients: ${report.recipients.join(', ') || 'none'}`;
    $('report-detail-reason').textContent = `${report.summary} — ${report.reason}`;
    $('report-detail-recommendation').textContent = report.recommendation ? `Recommendation: ${report.recommendation}` : '';
    $('report-detail-patch').textContent = report.recommended_patch_yaml || '# No patch payload attached.';
    $('report-download-md').href = `/v1/reports/${encodeURIComponent(report.report_id)}/export?format=md`;
    $('report-download-json').href = `/v1/reports/${encodeURIComponent(report.report_id)}/export?format=json`;
    $('report-detail-card').classList.remove('hidden');
  }

  async function loadReports() {
    const params = new URLSearchParams();
    if ($('report-filter-project').value) params.set('project_id', $('report-filter-project').value);
    if ($('report-filter-service').value) params.set('resource_type', $('report-filter-service').value);
    if ($('report-filter-disposition').value) params.set('disposition', $('report-filter-disposition').value);
    if ($('report-filter-query').value.trim()) params.set('q', $('report-filter-query').value.trim());
    const data = await api(`/v1/reports?${params.toString()}`);
    if (!params.toString()) {
      state.reports = data.reports || [];
      $('kpi-reports').textContent = String(state.reports.length);
    }
    const body = $('reports-body');
    body.replaceChildren();
    if (!data.reports.length) {
      body.appendChild(emptyRow(8, 'No reports matched the current filter.'));
      return;
    }
    data.reports.forEach((rep) => {
      const tr = document.createElement('tr');
      const actionsTd = document.createElement('td');
      const wrap = el('div', 'actions');
      const viewBtn = el('button', 'btn', 'View');
      viewBtn.type = 'button';
      viewBtn.addEventListener('click', () => openReportDetail(rep));
      wrap.appendChild(viewBtn);
      if (hasRole('operator')) {
        const resendBtn = el('button', 'btn', 'Resend');
        resendBtn.type = 'button';
        resendBtn.addEventListener('click', async () => {
          try {
            const created = await api(`/v1/reports/${encodeURIComponent(rep.report_id)}/resend`, { method: 'POST' });
            showBanner(`Sent report ${created.report_id} to ${created.recipients.length} contact(s).`);
            await refreshAll();
          } catch (err) {
            showBanner(err.message, true);
          }
        });
        wrap.appendChild(resendBtn);
      }
      actionsTd.appendChild(wrap);

      const statusTd = document.createElement('td');
      statusTd.appendChild(el('span', statusBadgeClass(rep.delivery_status), rep.delivery_status));
      tr.append(
        el('td', '', rep.report_id),
        el('td', '', rep.project_id),
        el('td', '', `${rep.resource_type} / ${rep.resource_name || 'n/a'}`),
        el('td', '', rep.service_tier),
        statusTd,
        el('td', '', (rep.recipients || []).join(', ') || 'none'),
        el('td', '', rep.summary),
        actionsTd
      );
      body.appendChild(tr);
    });
  }

  async function loadResults() {
    const params = new URLSearchParams();
    if ($('result-filter-category').value) params.set('category', $('result-filter-category').value);
    if ($('result-filter-service').value) params.set('resource_type', $('result-filter-service').value);
    const qs = params.toString() ? `?${params.toString()}` : '';
    const data = await api(`/v1/results${qs}`);
    const body = $('results-body');
    body.replaceChildren();
    if (!data.results.length) {
      body.appendChild(emptyRow(6, 'No diagnostic findings yet.'));
      return;
    }
    data.results.forEach((f) => {
      const tr = document.createElement('tr');
      tr.append(
        el('td', '', f.project_id),
        el('td', '', f.resource_type),
        el('td', '', `${f.location} / ${f.resource_name}`),
        el('td', '', f.category),
        el('td', '', f.severity),
        el('td', '', f.summary)
      );
      body.appendChild(tr);
    });
  }

  async function loadAudit() {
    const data = await api('/v1/audit');
    const body = $('audit-body');
    body.replaceChildren();
    if (!data.audit.length) {
      body.appendChild(emptyRow(6, 'No audit events recorded yet.'));
      return;
    }
    data.audit.forEach((entry) => {
      const tr = document.createElement('tr');
      const allowedTd = document.createElement('td');
      allowedTd.appendChild(el('span', entry.allowed ? 'badge badge-ok' : 'badge badge-danger', String(entry.allowed)));
      tr.append(
        el('td', '', entry.timestamp_utc),
        el('td', '', entry.agent_name),
        el('td', '', entry.tool_name),
        el('td', '', entry.autonomy_level),
        allowedTd,
        el('td', '', entry.summary)
      );
      body.appendChild(tr);
    });
  }

  async function loadRemediations() {
    const params = new URLSearchParams();
    const status = $('rem-filter-status').value;
    const service = $('rem-filter-service').value;
    if (status) params.set('status', status);
    if (service) params.set('resource_type', service);
    const qs = params.toString() ? `?${params.toString()}` : '';
    const data = await api(`/v1/remediations${qs}`);
    if (!status && !service) {
      state.remediations = data.remediations || [];
      const pendingCount = state.remediations.filter((r) => r.status === 'pending_review' || r.status === 'approved').length;
      $('kpi-pending').textContent = String(pendingCount);
    }
    const body = $('remediations-body');
    body.replaceChildren();
    if (!data.remediations.length) {
      body.appendChild(emptyRow(7, 'No remediations tracked yet.'));
      return;
    }
    data.remediations.forEach((rem) => {
      const tr = document.createElement('tr');
      const statusTd = document.createElement('td');
      statusTd.appendChild(el('span', statusBadgeClass(rem.status), rem.status));
      const controlsTd = document.createElement('td');
      const wrap = el('div', 'actions');
      const closed = rem.status === 'executed' || rem.status === 'rejected';
      if (hasRole('operator') && !closed) {
        if (!rem.human_approved) {
          const approveBtn = el('button', 'btn btn-success', 'Approve');
          approveBtn.type = 'button';
          approveBtn.addEventListener('click', async () => {
            try {
              await api(`/v1/remediations/${encodeURIComponent(rem.remediation_id)}/approve`, { method: 'POST' });
              showBanner(`Approved ${rem.remediation_id}.`);
              await refreshAll();
            } catch (err) {
              showBanner(err.message, true);
            }
          });
          wrap.appendChild(approveBtn);
        }
        const dryBtn = el('button', 'btn', 'Dry Run');
        dryBtn.type = 'button';
        dryBtn.addEventListener('click', async () => {
          try {
            const res = await api(`/v1/remediations/${encodeURIComponent(rem.remediation_id)}/execute`, {
              method: 'POST',
              body: JSON.stringify({ dry_run: true }),
            });
            showBanner(`Dry run for ${rem.remediation_id}: ${res.outcome.reason}`);
            await refreshAll();
          } catch (err) {
            showBanner(err.message, true);
          }
        });
        const execBtn = el('button', 'btn btn-primary', 'Execute');
        execBtn.type = 'button';
        execBtn.addEventListener('click', async () => {
          try {
            const res = await api(`/v1/remediations/${encodeURIComponent(rem.remediation_id)}/execute`, {
              method: 'POST',
              body: JSON.stringify({ dry_run: false }),
            });
            showBanner(`${rem.remediation_id}: ${res.outcome.disposition} — ${res.outcome.reason}`);
            await refreshAll();
          } catch (err) {
            showBanner(err.message, true);
          }
        });
        const rejectBtn = el('button', 'btn btn-danger', 'Reject');
        rejectBtn.type = 'button';
        rejectBtn.addEventListener('click', async () => {
          const reason = window.prompt('Enter rejection reason:');
          if (!reason || !reason.trim()) return;
          try {
            await api(`/v1/remediations/${encodeURIComponent(rem.remediation_id)}/reject`, {
              method: 'POST',
              body: JSON.stringify({ reason: reason.trim() }),
            });
            showBanner(`Rejected ${rem.remediation_id}.`);
            await refreshAll();
          } catch (err) {
            showBanner(err.message, true);
          }
        });
        wrap.append(dryBtn, execBtn, rejectBtn);
      }
      controlsTd.appendChild(wrap);
      const summaryTd = document.createElement('td');
      summaryTd.appendChild(el('div', '', rem.summary));
      if (rem.recommendation) {
        summaryTd.appendChild(el('div', 'muted', `Recommendation: ${rem.recommendation}`));
      }
      tr.append(
        el('td', '', rem.remediation_id),
        el('td', '', `${rem.project_id} / ${rem.resource_type} / ${rem.resource_name}`),
        el('td', '', rem.service_tier),
        el('td', '', String(rem.confidence)),
        statusTd,
        summaryTd,
        controlsTd
      );
      body.appendChild(tr);
    });
  }

  async function loadContacts() {
    const projectId = $('contacts-project').value;
    if (!projectId) return;
    const cat = $('contacts-category').value;
    const includeInvalid = $('contacts-include-invalid').checked;
    const data = await api(`/v1/projects/${encodeURIComponent(projectId)}/contacts?categories=${encodeURIComponent(cat)}&include_invalid=${includeInvalid}`);
    const body = $('contacts-body');
    body.replaceChildren();
    if (!data.contacts.length) {
      body.appendChild(emptyRow(6, 'No Essential Contacts found for this filter.'));
      return;
    }
    data.contacts.forEach((c) => {
      const tr = document.createElement('tr');
      const valTd = document.createElement('td');
      valTd.appendChild(el('span', statusBadgeClass(c.validation_state), c.validation_state));
      const actionTd = document.createElement('td');
      if (hasRole('admin') && c.source === 'manual_override') {
        const rmBtn = el('button', 'btn btn-danger', 'Remove');
        rmBtn.type = 'button';
        rmBtn.addEventListener('click', async () => {
          try {
            await api(`/v1/projects/${encodeURIComponent(projectId)}/contacts/${encodeURIComponent(c.email)}`, { method: 'DELETE' });
            showBanner(`Removed override ${c.email}.`);
            await loadContacts();
          } catch (err) {
            showBanner(err.message, true);
          }
        });
        actionTd.appendChild(rmBtn);
      }
      tr.append(
        el('td', '', c.email),
        el('td', '', (c.categories || []).join(', ')),
        valTd,
        el('td', '', c.source),
        el('td', '', c.resource_name || 'project override'),
        actionTd
      );
      body.appendChild(tr);
    });
  }

  async function loadUsers() {
    if (!hasRole('admin')) return;
    const data = await api('/v1/users');
    const body = $('users-body');
    body.replaceChildren();
    data.users.forEach((u) => {
      const tr = document.createElement('tr');
      const roleSelect = document.createElement('select');
      ['viewer', 'operator', 'admin'].forEach((role) => {
        const opt = el('option', '', role);
        opt.value = role;
        roleSelect.appendChild(opt);
      });
      roleSelect.value = u.role;
      roleSelect.addEventListener('change', async () => {
        try {
          await api(`/v1/users/${encodeURIComponent(u.user_id)}`, {
            method: 'PATCH',
            body: JSON.stringify({ role: roleSelect.value }),
          });
          showBanner(`Updated ${u.email} to ${roleSelect.value}.`);
          await loadAudit();
        } catch (err) {
          showBanner(err.message, true);
          await loadUsers();
        }
      });
      const roleTd = document.createElement('td');
      roleTd.appendChild(roleSelect);

      const actionsTd = document.createElement('td');
      const wrap = el('div', 'actions');
      const toggleBtn = el('button', 'btn', u.active ? 'Disable' : 'Enable');
      toggleBtn.type = 'button';
      toggleBtn.addEventListener('click', async () => {
        try {
          await api(`/v1/users/${encodeURIComponent(u.user_id)}`, {
            method: 'PATCH',
            body: JSON.stringify({ active: !u.active }),
          });
          await loadUsers();
        } catch (err) {
          showBanner(err.message, true);
        }
      });
      wrap.appendChild(toggleBtn);
      if (state.me && state.me.user_id !== u.user_id) {
        const delBtn = el('button', 'btn btn-danger', 'Delete');
        delBtn.type = 'button';
        delBtn.addEventListener('click', async () => {
          try {
            await api(`/v1/users/${encodeURIComponent(u.user_id)}`, { method: 'DELETE' });
            showBanner(`Deleted user ${u.email}.`);
            await loadUsers();
          } catch (err) {
            showBanner(err.message, true);
          }
        });
        wrap.appendChild(delBtn);
      }
      actionsTd.appendChild(wrap);

      tr.append(
        el('td', '', u.email),
        el('td', '', u.display_name),
        roleTd,
        el('td', '', (u.assigned_projects || []).join(', ') || 'all'),
        el('td', '', u.active ? 'yes' : 'no'),
        actionsTd
      );
      body.appendChild(tr);
    });
  }

  function openSecurityPatch(item) {
    $('sec-patch-title').textContent = `${item.finding_id} — ${item.project_id} / ${item.resource_type} / ${item.resource_name}`;
    const pkgText = item.package_name
      ? `Package: ${item.package_name} (${item.installed_version || '?'} -> ${item.fixed_version || 'no fix yet'}) · `
      : '';
    $('sec-patch-meta').textContent = `${pkgText}Severity: ${item.severity} (CVSS ${item.cvss_score}, Priority ${item.priority_score}) · Action: ${item.remediation_action || 'publish_admin_report'} · Fixable: ${item.fix_available ? 'Yes' : 'No (compensating controls)'}`;
    $('sec-patch-rec').textContent = item.recommendation || item.summary || '';
    $('sec-patch-yaml').textContent = item.remediation_patch_yaml || '# No patch payload attached.';
    $('sec-patch-card').classList.remove('hidden');
  }

  function renderSecurityTab(data) {
    const allFindings = (data && data.findings) ? data.findings : [];
    const sevFilter = ($('sec-filter-severity') && $('sec-filter-severity').value) || '';
    const fixableOnly = Boolean($('sec-filter-fixable') && $('sec-filter-fixable').checked);

    const cves = allFindings.filter((f) => f.finding_kind !== 'posture');
    const postures = allFindings.filter((f) => f.finding_kind === 'posture');

    $('sec-kpi-cves').textContent = String(cves.length);
    $('sec-kpi-exploited').textContent = String(cves.filter((f) => f.exploit_known).length);
    $('sec-kpi-fixable').textContent = String(cves.filter((f) => f.fix_available).length);
    $('sec-kpi-posture').textContent = String(postures.length);

    const matchesFilter = (f) => {
      if (sevFilter && String(f.severity || '').toUpperCase() !== sevFilter) return false;
      if (fixableOnly && !f.fix_available) return false;
      return true;
    };

    const filteredCves = cves.filter(matchesFilter);
    const cveBody = $('sec-cve-body');
    cveBody.replaceChildren();
    if (!filteredCves.length) {
      cveBody.appendChild(emptyRow(7, 'No CVE findings match the active scope and filters.'));
    } else {
      filteredCves.forEach((item) => {
        const tr = document.createElement('tr');
        const sevTd = document.createElement('td');
        const sevClass = item.severity === 'CRITICAL' ? 'badge badge-danger'
          : (item.severity === 'HIGH' ? 'badge badge-dry' : 'badge badge-notify');
        sevTd.append(
          el('span', sevClass, item.severity),
          el('div', 'muted', `CVSS ${item.cvss_score} · Prio ${item.priority_score}`)
        );

        const pkgTd = document.createElement('td');
        if (item.package_name) {
          pkgTd.append(
            el('div', '', item.package_name),
            el('div', 'muted', item.fix_available
              ? `${item.installed_version || '?'} -> ${item.fixed_version || 'patched'}`
              : `${item.installed_version || '?'} (no upstream fix)`)
          );
        } else {
          pkgTd.appendChild(el('span', 'muted', item.fix_available ? 'Patch available' : 'No upstream fix'));
        }

        const expTd = document.createElement('td');
        const badges = el('div', 'actions');
        if (item.exploit_known) badges.appendChild(el('span', 'badge badge-danger', 'Exploited'));
        if (item.internet_exposed) badges.appendChild(el('span', 'badge badge-dry', 'Exposed'));
        if (item.fix_available) badges.appendChild(el('span', 'badge badge-ok', 'Patchable'));
        else badges.appendChild(el('span', 'badge badge-neutral', 'Compensating'));
        expTd.appendChild(badges);

        const recTd = document.createElement('td');
        recTd.append(
          el('div', '', item.summary || ''),
          el('div', 'muted', item.recommendation || '')
        );

        const patchTd = document.createElement('td');
        const viewBtn = el('button', 'btn btn-sm', 'View Patch');
        viewBtn.type = 'button';
        viewBtn.addEventListener('click', () => openSecurityPatch(item));
        patchTd.appendChild(viewBtn);

        tr.append(
          el('td', '', item.finding_id),
          sevTd,
          el('td', '', `${item.project_id} / ${item.resource_type} / ${item.resource_name}`),
          pkgTd,
          expTd,
          recTd,
          patchTd
        );
        cveBody.appendChild(tr);
      });
    }

    const filteredPostures = postures.filter(matchesFilter);
    const posBody = $('sec-posture-body');
    posBody.replaceChildren();
    if (!filteredPostures.length) {
      posBody.appendChild(emptyRow(5, 'No security posture findings match the active scope and filters.'));
    } else {
      filteredPostures.forEach((item) => {
        const tr = document.createElement('tr');
        const sevTd = document.createElement('td');
        const sevClass = item.severity === 'CRITICAL' ? 'badge badge-danger'
          : (item.severity === 'HIGH' ? 'badge badge-dry' : 'badge badge-notify');
        sevTd.append(
          el('span', sevClass, item.severity),
          el('div', 'muted', `Prio ${item.priority_score}`)
        );
        const sumTd = document.createElement('td');
        sumTd.append(
          el('div', '', item.summary || ''),
          el('div', 'muted', item.recommendation || '')
        );
        const patchTd = document.createElement('td');
        const viewBtn = el('button', 'btn btn-sm', 'View Patch');
        viewBtn.type = 'button';
        viewBtn.addEventListener('click', () => openSecurityPatch(item));
        patchTd.appendChild(viewBtn);

        tr.append(
          el('td', '', item.finding_id),
          sevTd,
          el('td', '', `${item.project_id} / ${item.resource_type} / ${item.resource_name}`),
          sumTd,
          patchTd
        );
        posBody.appendChild(tr);
      });
    }
  }

  async function loadSecurity() {
    const params = new URLSearchParams();
    const service = ($('sec-filter-service') && $('sec-filter-service').value) || '';
    if (service) params.set('resource_types', service);
    const qs = params.toString() ? `?${params.toString()}` : '';
    const data = await api(`/v1/security/summary${qs}`);
    if (!service) state.security = data;
    renderSecurityTab(data);
  }

  function renderHexSvg(cells) {
    const ns = 'http://www.w3.org/2000/svg';
    const r = 18;
    const dx = r * Math.sqrt(3);
    const dy = r * 1.5;
    const cols = 3;
    const rows = Math.max(1, Math.ceil(cells.length / cols));
    const width = Math.ceil(cols * dx + dx * 0.65);
    const height = Math.ceil(rows * dy + r * 1.2);
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
    svg.setAttribute('class', 'hex-svg');

    const colorByStatus = {
      critical: '#ef4444',
      warning: '#f59e0b',
      watch: '#4ade80',
      healthy: '#16a34a',
      healthy_alt: '#22c55e',
    };

    cells.forEach((cell, idx) => {
      const col = idx % cols;
      const row = Math.floor(idx / cols);
      const cx = r + col * dx + (row % 2 === 1 ? dx / 2 : 0) + 4;
      const cy = r + row * dy + 4;
      const pts = [];
      for (let i = 0; i < 6; i += 1) {
        const angle = (Math.PI / 180) * (60 * i - 30);
        pts.push(`${(cx + (r - 1.5) * Math.cos(angle)).toFixed(1)},${(cy + (r - 1.5) * Math.sin(angle)).toFixed(1)}`);
      }
      const poly = document.createElementNS(ns, 'polygon');
      poly.setAttribute('points', pts.join(' '));
      const fillKey = cell.status === 'healthy' && idx % 2 === 1 ? 'healthy_alt' : cell.status;
      poly.setAttribute('fill', colorByStatus[fillKey] || '#16a34a');
      poly.setAttribute('stroke', '#121420');
      poly.setAttribute('stroke-width', '2');
      poly.setAttribute('class', 'hex-cell');
      const title = document.createElementNS(ns, 'title');
      title.textContent = cell.label;
      poly.appendChild(title);
      svg.appendChild(poly);
    });
    return svg;
  }

  function renderDonutChart(svgId, legendId, slices) {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = $(svgId);
    const legend = $(legendId);
    svg.replaceChildren();
    legend.replaceChildren();

    const total = slices.reduce((sum, s) => sum + s.value, 0);
    const cx = 80;
    const cy = 80;
    const radius = 54;
    const strokeW = 14;
    const circumference = 2 * Math.PI * radius;

    const bg = document.createElementNS(ns, 'circle');
    bg.setAttribute('cx', String(cx));
    bg.setAttribute('cy', String(cy));
    bg.setAttribute('r', String(radius));
    bg.setAttribute('fill', 'none');
    bg.setAttribute('stroke', '#23273d');
    bg.setAttribute('stroke-width', String(strokeW));
    svg.appendChild(bg);

    let offset = 0;
    slices.forEach((slice) => {
      if (slice.value > 0 && total > 0) {
        const len = (slice.value / total) * circumference;
        const seg = document.createElementNS(ns, 'circle');
        seg.setAttribute('cx', String(cx));
        seg.setAttribute('cy', String(cy));
        seg.setAttribute('r', String(radius));
        seg.setAttribute('fill', 'none');
        seg.setAttribute('stroke', slice.color);
        seg.setAttribute('stroke-width', String(strokeW));
        seg.setAttribute('stroke-dasharray', `${len.toFixed(2)} ${(circumference - len).toFixed(2)}`);
        seg.setAttribute('stroke-dashoffset', String((-offset).toFixed(2)));
        seg.setAttribute('transform', `rotate(-90 ${cx} ${cy})`);
        const title = document.createElementNS(ns, 'title');
        title.textContent = `${slice.label}: ${slice.value}`;
        seg.appendChild(title);
        svg.appendChild(seg);
        offset += len;
      }
      const item = el('span', 'legend-item');
      item.append(el('span', `legend-swatch ${slice.swatchClass}`), el('span', '', `${slice.label}: ${slice.value}`));
      legend.appendChild(item);
    });

    const centerVal = document.createElementNS(ns, 'text');
    centerVal.setAttribute('x', String(cx));
    centerVal.setAttribute('y', String(cy + 4));
    centerVal.setAttribute('text-anchor', 'middle');
    centerVal.setAttribute('fill', '#eef0f8');
    centerVal.setAttribute('font-size', '22');
    centerVal.setAttribute('font-weight', '700');
    centerVal.textContent = String(total);
    svg.appendChild(centerVal);

    const centerSub = document.createElementNS(ns, 'text');
    centerSub.setAttribute('x', String(cx));
    centerSub.setAttribute('y', String(cy + 20));
    centerSub.setAttribute('text-anchor', 'middle');
    centerSub.setAttribute('fill', '#8c92b0');
    centerSub.setAttribute('font-size', '10');
    centerSub.textContent = 'total';
    svg.appendChild(centerSub);
  }

  function renderCockpit() {
    const fin = state.finops || {};
    const smk = state.smoke || {};
    const sec = state.security || {};
    const settings = state.settings || {};

    $('cockpit-metric-projects').textContent = String(state.projects.length);
    $('cockpit-metric-scope-sub').textContent = `scope: ${settings.scope_type || '--'} · ${settings.execution_mode || '--'}`;

    const savings = Number(fin.total_estimated_monthly_savings_usd || 0);
    $('cockpit-metric-savings').textContent = `$${savings >= 1000 ? `${(savings / 1000).toFixed(1)}k` : savings.toFixed(0)}`;
    $('cockpit-metric-compliance-sub').textContent = `label compliance: ${fin.allocation_compliance_pct ?? 0}%`;

    const imminent = Number(smk.imminent_count || 0);
    const warning = Number(smk.warning_count || 0);
    const smokeTotal = imminent + warning;
    $('cockpit-metric-smoke').textContent = String(smokeTotal);
    $('cockpit-metric-smoke-sub').textContent = `${imminent} imminent · ${warning} warning`;
    $('cockpit-tile-smoke').className = `dora-tile ${imminent > 0 ? 'accent-danger' : (warning > 0 ? 'accent-warn' : 'accent-emerald')}`;

    const secTotal = Number(sec.finding_count || 0);
    const bySev = sec.by_severity || {};
    const critCount = Number(bySev.CRITICAL || 0);
    const expCount = Number(sec.exploited_count || 0);
    $('cockpit-metric-sec').textContent = String(secTotal);
    $('cockpit-metric-sec-sub').textContent = `${critCount} critical · ${expCount} exploited`;
    $('cockpit-tile-sec').className = `dora-tile ${critCount > 0 || expCount > 0 ? 'accent-danger' : (secTotal > 0 ? 'accent-warn' : 'accent-emerald')}`;

    const compPct = Number(fin.allocation_compliance_pct || 0);
    const compEl = $('cockpit-slo-compliance');
    compEl.textContent = `${compPct}%`;
    compEl.className = `slo-metric-val ${compPct >= 80 ? 'good' : (compPct >= 50 ? 'warn' : 'bad')}`;
    $('cockpit-slo-finops-count').textContent = String(fin.assessment_count || 0);
    const pendingRem = state.remediations.filter((r) => r.status === 'pending_review' || r.status === 'approved').length;
    $('cockpit-slo-pending').textContent = String(pendingRem);

    const fixablePct = secTotal > 0 ? Math.round((Number(sec.fixable_count || 0) / secTotal) * 100) : 100;
    $('cockpit-slo-fixable').textContent = `${fixablePct}%`;
    $('cockpit-slo-series').textContent = String(smk.monitored_series_count || 0);
    $('cockpit-slo-reports').textContent = String(state.reports.length);

    const services = ['gke', 'cloud_run', 'cloud_sql', 'gce', 'dataproc', 'vertex_ai'];
    const labels = {
      gke: 'GKE',
      cloud_run: 'Cloud Run',
      cloud_sql: 'Cloud SQL',
      gce: 'GCE',
      dataproc: 'Dataproc',
      vertex_ai: 'Vertex AI',
    };
    const strip = $('cockpit-service-strip');
    strip.replaceChildren();
    const smokeForecasts = smk.forecasts || [];
    const secFindings = sec.findings || [];
    services.forEach((svc) => {
      const svcSmoke = smokeForecasts.filter((f) => f.resource_type === svc);
      const svcSec = secFindings.filter((f) => f.resource_type === svc);
      const hasCrit = svcSmoke.some((f) => f.status === 'critical_imminent') || svcSec.some((f) => f.severity === 'CRITICAL');
      const hasWarn = svcSmoke.some((f) => f.status === 'warning_trending') || svcSec.some((f) => f.severity === 'HIGH');
      const health = hasCrit ? 'bad' : (hasWarn ? 'warn' : 'good');
      const statusText = hasCrit ? 'Action Needed' : (hasWarn ? 'Degraded' : 'Healthy');

      const tile = el('article', 'service-slo-tile');
      tile.title = `Inspect ${labels[svc]} details`;
      tile.addEventListener('click', () => openServiceInspector(svc, labels[svc]));
      const head = el('div', 'service-slo-head');
      head.append(el('span', 'service-slo-name', labels[svc]), el('span', '', `${svcSec.length} sec · ${svcSmoke.length} fc`));
      const row = el('div', 'service-slo-status');
      row.append(el('span', `status-dot ${health}`), el('span', '', statusText));
      tile.append(head, row);
      strip.appendChild(tile);
    });

    const runsBody = $('cockpit-runs-body');
    runsBody.replaceChildren();
    const recentRuns = state.processes.slice(0, 6);
    if (!recentRuns.length) {
      runsBody.appendChild(emptyRow(7, 'No workflow runs yet. Click "Run Full Audit" to launch.'));
    } else {
      recentRuns.forEach((run) => {
        const tr = document.createElement('tr');
        const modeTd = document.createElement('td');
        modeTd.appendChild(el('span', modeBadgeClass(run.execution_mode), run.execution_mode));
        const stTd = document.createElement('td');
        stTd.appendChild(el('span', statusBadgeClass(run.status), run.status));
        const pdfTd = document.createElement('td');
        pdfTd.appendChild(makePdfLink(run, 'PDF'));
        tr.append(
          el('td', '', run.run_id),
          el('td', '', run.workflow),
          el('td', '', `${run.scope_type} (${(run.target_project_ids || []).length})`),
          modeTd,
          stTd,
          renderFindingsCell(run),
          pdfTd
        );
        runsBody.appendChild(tr);
      });
    }

    const hexWrap = $('cockpit-hex-groups');
    hexWrap.replaceChildren();
    const groupProjects = state.projects.length ? state.projects.slice(0, 3) : [{ project_id: settings.default_project_id || 'default' }];
    groupProjects.forEach((proj) => {
      const pid = proj.project_id;
      const card = el('article', 'hex-group-card');
      card.appendChild(el('div', 'hex-group-title', pid));
      const cells = [];
      services.forEach((svc) => {
        const pSmoke = smokeForecasts.filter((f) => f.project_id === pid && f.resource_type === svc);
        const pSec = secFindings.filter((f) => f.project_id === pid && f.resource_type === svc);
        const isCrit = pSmoke.some((f) => f.status === 'critical_imminent') || pSec.some((f) => f.severity === 'CRITICAL');
        const isWarn = pSmoke.some((f) => f.status === 'warning_trending') || pSec.some((f) => f.severity === 'HIGH');
        const isWatch = pSmoke.some((f) => f.status === 'watch') || pSec.some((f) => f.severity === 'MEDIUM');
        const st = isCrit ? 'critical' : (isWarn ? 'warning' : (isWatch ? 'watch' : 'healthy'));
        cells.push({
          status: st,
          label: `${pid} / ${labels[svc]} — ${st} (${pSec.length} security, ${pSmoke.length} forecast)`,
        });
      });
      const finAssess = (fin.assessments || []).filter((a) => a.project_id === pid);
      cells.push({
        status: finAssess.some((a) => a.severity === 'high') ? 'warning' : 'healthy',
        label: `${pid} / FinOps — ${finAssess.length} assessment(s)`,
      });
      const pReports = state.reports.filter((r) => r.project_id === pid);
      cells.push({
        status: pReports.some((r) => r.delivery_status === 'no_contacts_found') ? 'warning' : 'healthy',
        label: `${pid} / Essential Contacts — ${pReports.length} report(s)`,
      });
      const pRems = state.remediations.filter((r) => r.project_id === pid && r.status === 'pending_review');
      cells.push({
        status: pRems.length > 0 ? 'watch' : 'healthy',
        label: `${pid} / Remediations — ${pRems.length} pending`,
      });
      card.appendChild(renderHexSvg(cells));
      hexWrap.appendChild(card);
    });

    renderDonutChart('cockpit-donut-severity', 'cockpit-legend-severity', [
      { label: 'CRITICAL', value: Number(bySev.CRITICAL || 0), color: '#ef4444', swatchClass: 'swatch-critical' },
      { label: 'HIGH', value: Number(bySev.HIGH || 0), color: '#f97316', swatchClass: 'swatch-high' },
      { label: 'MEDIUM', value: Number(bySev.MEDIUM || 0), color: '#eab308', swatchClass: 'swatch-medium' },
      { label: 'LOW', value: Number(bySev.LOW || 0), color: '#38bdf8', swatchClass: 'swatch-low' },
    ]);

    const byKind = sec.by_kind || {};
    const cveCount = Number(byKind.cve || 0);
    const postureCount = Number(byKind.posture || 0);
    const unfixableCount = Math.max(0, secTotal - Number(sec.fixable_count || 0));
    renderDonutChart('cockpit-donut-kind', 'cockpit-legend-kind', [
      { label: 'CVEs', value: cveCount, color: '#f43f5e', swatchClass: 'swatch-cve' },
      { label: 'Posture', value: postureCount, color: '#eab308', swatchClass: 'swatch-medium' },
      { label: 'Unfixable', value: unfixableCount, color: '#6366f1', swatchClass: 'swatch-unfixable' },
      { label: 'Exploited', value: expCount, color: '#ef4444', swatchClass: 'swatch-critical' },
    ]);

    const topCves = $('cockpit-top-cves');
    topCves.replaceChildren();
    secFindings.filter((f) => f.finding_kind === 'cve').slice(0, 3).forEach((f) => {
      const row = el('div', 'vuln-mini-row');
      row.append(el('span', '', `${f.finding_id} (${f.resource_name})`), el('span', statusBadgeClass(f.severity.toLowerCase()), f.severity));
      topCves.appendChild(row);
    });
    if (!topCves.childNodes.length) topCves.appendChild(el('span', 'muted', 'No active CVEs in scope.'));

    const topPosture = $('cockpit-top-posture');
    topPosture.replaceChildren();
    secFindings.filter((f) => f.finding_kind === 'posture').slice(0, 3).forEach((f) => {
      const row = el('div', 'vuln-mini-row');
      row.append(el('span', '', `${f.finding_id} (${f.resource_name})`), el('span', statusBadgeClass(f.severity.toLowerCase()), f.severity));
      topPosture.appendChild(row);
    });
    if (!topPosture.childNodes.length) topPosture.appendChild(el('span', 'muted', 'No posture baseline violations.'));

    // Update Platform Maturity Scorecards (Bronze / Silver / Gold)
    const setScorecard = (key, scorePct, metaText) => {
      const tier = scorePct >= 85 ? 'Gold' : (scorePct >= 60 ? 'Silver' : 'Bronze');
      const badgeCls = scorePct >= 85 ? 'badge badge-ok' : (scorePct >= 60 ? 'badge badge-dry' : 'badge badge-danger');
      const barCls = scorePct >= 85 ? 'bar-good' : (scorePct >= 60 ? 'bar-warn' : 'bar-bad');
      const widthCls = scorePct >= 95 ? 'w-100' : (scorePct >= 85 ? 'w-90' : (scorePct >= 70 ? 'w-75' : (scorePct >= 45 ? 'w-50' : (scorePct >= 20 ? 'w-25' : 'w-0'))));
      const badge = $(`sc-badge-${key}`);
      if (badge) { badge.textContent = `${tier} · ${scorePct}%`; badge.className = badgeCls; }
      const bar = $(`sc-bar-${key}`);
      if (bar) { bar.className = `scorecard-bar ${barCls} ${widthCls}`; }
      const meta = $(`sc-meta-${key}`);
      if (meta) { meta.textContent = metaText; }
    };

    const sreScore = Math.max(15, 100 - (Number(smk.imminent_count || 0) * 30) - (Number(smk.warning_count || 0) * 12));
    setScorecard('sre', sreScore, `${smk.imminent_count || 0} imminent · ${smk.warning_count || 0} warning`);
    setScorecard('finops', Math.round(compPct), `${Math.round(compPct)}% labels · $${Number(fin.total_estimated_monthly_savings_usd || 0).toFixed(0)}/mo est.`);
    const secScore = Math.max(10, 100 - (expCount * 35) - (critCount * 20) - (Number(bySev.HIGH || 0) * 8));
    setScorecard('secops', secScore, `${critCount} crit · ${expCount} exploited · ${fixablePct}% fixable`);
    const govScore = (state.session && state.session.auth_method === 'iap_jwt' ? 50 : 35) + (pendingRem === 0 ? 50 : Math.max(20, 50 - pendingRem * 5));
    setScorecard('gov', Math.min(100, govScore), `${pendingRem} pending · ${state.reports.length} reports`);

    // Latest Executive PDF link in Persona Bar
    const latestPdf = $('cockpit-latest-pdf-link');
    if (latestPdf) {
      if (state.processes.length) {
        const newest = state.processes[0];
        latestPdf.href = newest.pdf_report_url || `/v1/processes/${encodeURIComponent(newest.run_id)}/report.pdf`;
        latestPdf.setAttribute('download', `day2-run-${newest.run_id}-report.pdf`);
        latestPdf.classList.remove('hidden');
      } else {
        latestPdf.classList.add('hidden');
      }
    }

    // Apply Persona highlight
    document.querySelectorAll('.scorecard-card').forEach((card) => {
      card.classList.toggle('persona-highlight', state.persona !== 'all' && card.dataset.domain === state.persona);
    });
  }

  function switchTab(tabName) {
    const btn = document.querySelector(`.tab[data-tab="${tabName}"]`);
    if (!btn) return;
    document.querySelectorAll('.tab').forEach((b) => b.classList.remove('active'));
    document.querySelectorAll('.panel').forEach((p) => p.classList.remove('active'));
    btn.classList.add('active');
    const panel = $(`tab-${tabName}`);
    if (panel) panel.classList.add('active');
  }

  function closeInspector() {
    $('inspector-drawer').classList.add('hidden');
    $('inspector-backdrop').classList.add('hidden');
  }

  function openServiceInspector(svcKey, svcLabel) {
    const secFindings = (state.security && state.security.findings) ? state.security.findings.filter((f) => f.resource_type === svcKey) : [];
    const finItems = (state.finops && state.finops.assessments) ? state.finops.assessments.filter((a) => a.resource_type === svcKey) : [];
    const smkItems = (state.smoke && state.smoke.forecasts) ? state.smoke.forecasts.filter((f) => f.resource_type === svcKey) : [];

    $('drawer-kind-badge').textContent = 'GCP Service Inspector';
    $('drawer-title').textContent = svcLabel;
    $('drawer-subtitle').textContent = `${secFindings.length} security finding(s) · ${finItems.length} FinOps item(s) · ${smkItems.length} Smoke forecast(s)`;

    const body = $('drawer-body');
    body.replaceChildren();

    const makeSec = (title, lines) => {
      const box = el('div', 'drawer-section');
      box.appendChild(el('div', 'drawer-section-title', title));
      if (!lines.length) {
        box.appendChild(el('div', 'muted', 'No active items for this service.'));
      } else {
        lines.slice(0, 5).forEach((txt) => box.appendChild(el('div', '', txt)));
      }
      return box;
    };

    body.append(
      makeSec('CVEs & Security Posture', secFindings.map((f) => `[${f.severity}] ${f.finding_id} — ${f.project_id}/${f.resource_name}`)),
      makeSec('FinOps Optimization', finItems.map((a) => `${a.rule_id}: $${Number(a.estimated_monthly_savings_usd || 0).toFixed(0)}/mo — ${a.summary}`)),
      makeSec('Smoke Detector Forecasts', smkItems.map((f) => `[${f.status}] ${f.resource_name}: ${f.metric_name} (ETA ${f.eta_hours ?? '--'}h)`))
    );

    const actions = $('drawer-actions');
    actions.replaceChildren();
    const goSec = el('button', 'btn btn-sm', 'Open in Security');
    goSec.type = 'button';
    goSec.addEventListener('click', () => {
      $('sec-filter-service').value = svcKey;
      closeInspector();
      switchTab('security');
      loadSecurity().catch((e) => showBanner(e.message, true));
    });
    const goFin = el('button', 'btn btn-sm', 'Open in FinOps');
    goFin.type = 'button';
    goFin.addEventListener('click', () => {
      $('finops-filter-service').value = svcKey;
      closeInspector();
      switchTab('finops');
      loadFinops().catch((e) => showBanner(e.message, true));
    });
    const goSmk = el('button', 'btn btn-sm', 'Open in Smoke');
    goSmk.type = 'button';
    goSmk.addEventListener('click', () => {
      $('smoke-filter-service').value = svcKey;
      closeInspector();
      switchTab('smoke');
      loadSmokeDetector().catch((e) => showBanner(e.message, true));
    });
    actions.append(goSec, goFin, goSmk);

    $('inspector-backdrop').classList.remove('hidden');
    $('inspector-drawer').classList.remove('hidden');
  }

  function buildCommandItems() {
    const items = [
      { label: 'Go to Platform Engineering Cockpit', sub: 'Navigation', action: () => switchTab('cockpit') },
      { label: 'Go to Setup & Scope', sub: 'Navigation', action: () => switchTab('setup') },
      { label: 'Go to Runs & PDF Reports', sub: 'Navigation', action: () => switchTab('processes') },
      { label: 'Go to FinOps Foundation', sub: 'Navigation', action: () => switchTab('finops') },
      { label: 'Go to Smoke Detector', sub: 'Navigation', action: () => switchTab('smoke') },
      { label: 'Go to Security (CVEs & Patching)', sub: 'Navigation', action: () => switchTab('security') },
      { label: 'Go to Reports & Audit', sub: 'Navigation', action: () => switchTab('reports') },
      { label: 'Go to Manual Remediations', sub: 'Navigation', action: () => switchTab('remediations') },
      { label: 'Go to Users & Essential Contacts', sub: 'Navigation', action: () => switchTab('users') },
    ];
    if (hasRole('operator')) {
      items.push(
        { label: 'Action: Run Full Day-2 Audit', sub: 'Workflow', action: () => $('cockpit-quick-audit-btn').click() },
        { label: 'Action: Run CVE & Patch Scan', sub: 'Workflow', action: () => $('sec-dispatch-btn').click() },
        { label: 'Action: Run FinOps Assessment', sub: 'Workflow', action: () => $('finops-dispatch-btn').click() },
        { label: 'Action: Run Smoke Detector Forecast', sub: 'Workflow', action: () => $('smoke-dispatch-btn').click() }
      );
    }
    if (state.processes.length) {
      const latest = state.processes[0];
      items.push({
        label: `Download Executive PDF (${latest.run_id})`,
        sub: 'PDF Report',
        action: () => { window.location.href = latest.pdf_report_url || `/v1/processes/${encodeURIComponent(latest.run_id)}/report.pdf`; },
      });
    }
    (state.security && state.security.findings ? state.security.findings : []).slice(0, 12).forEach((f) => {
      items.push({
        label: `${f.finding_id} — ${f.project_id}/${f.resource_name}`,
        sub: `Security · ${f.severity}`,
        action: () => { switchTab('security'); openSecurityPatch(f); },
      });
    });
    return items;
  }

  function renderCommandPalette(query = '') {
    const q = query.trim().toLowerCase();
    const list = $('cmd-results');
    list.replaceChildren();
    const matched = buildCommandItems().filter((it) => !q || it.label.toLowerCase().includes(q) || it.sub.toLowerCase().includes(q));
    if (!matched.length) {
      list.appendChild(el('div', 'muted', 'No matching commands, tabs, or findings.'));
      return;
    }
    matched.slice(0, 14).forEach((it) => {
      const btn = el('button', 'cmd-item');
      btn.type = 'button';
      btn.append(el('span', '', it.label), el('span', 'cmd-item-sub', it.sub));
      btn.addEventListener('click', () => {
        closeCommandPalette();
        it.action();
      });
      list.appendChild(btn);
    });
  }

  function openCommandPalette() {
    $('cmd-palette').classList.remove('hidden');
    $('cmd-input').value = '';
    renderCommandPalette('');
    $('cmd-input').focus();
  }

  function closeCommandPalette() {
    $('cmd-palette').classList.add('hidden');
  }

  async function refreshAll() {
    const [settings, projects] = await Promise.all([api('/v1/settings'), api('/v1/projects')]);
    state.projects = projects.projects || [];
    state.selectedProjectIds = projects.selected_project_ids || [];
    $('kpi-projects').textContent = String(state.projects.length);
    renderSettings(settings);
    populateProjectSelects();
    const loaders = [
      ['Processes', loadProcesses],
      ['FinOps', loadFinops],
      ['Smoke Detector', loadSmokeDetector],
      ['Security', loadSecurity],
      ['Reports', loadReports],
      ['Results', loadResults],
      ['Audit', loadAudit],
      ['Remediations', loadRemediations],
      ['Contacts', loadContacts],
      ['Users', loadUsers],
    ];
    const settled = await Promise.allSettled(loaders.map(([, fn]) => fn()));
    renderCockpit();
    const synced = $('last-synced-badge');
    if (synced) {
      const now = new Date();
      synced.textContent = `Synced ${now.toTimeString().slice(0, 5)}`;
    }
    const errors = [];
    settled.forEach((res, idx) => {
      if (res.status === 'rejected') {
        const msg = res.reason && res.reason.message ? res.reason.message : String(res.reason);
        errors.push(`${loaders[idx][0]}: ${msg}`);
      }
    });
    if (errors.length) {
      showBanner(`Some console sections failed to load: ${errors.join(' | ')}`, true);
    }
  }

  function wireEvents() {
    document.querySelectorAll('.tab').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('.tab').forEach((b) => b.classList.remove('active'));
        document.querySelectorAll('.panel').forEach((p) => p.classList.remove('active'));
        btn.classList.add('active');
        $(`tab-${btn.dataset.tab}`).classList.add('active');
      });
    });

    $('setting-scope-type').addEventListener('change', () => {
      toggleSettingsScopeInputs();
      if ($('setting-scope-type').value === 'organization' || $('setting-scope-type').value === 'folder') {
        state.selectedProjectIds = state.projects.map((p) => p.project_id);
        renderProjectChecklist('setting-project-checklist', 'setting_target_project', new Set(state.selectedProjectIds), $('setting-project-search').value);
      }
    });
    $('setting-load-org-projects-btn').addEventListener('click', async () => {
      const orgId = $('setting-org-id').value.trim();
      try {
        const data = await loadOrgProjects(orgId);
        showBanner(`Loaded ${data.projects.length} project(s)${data.organization_id ? ` from organization ${data.organization_id}` : ''}.`);
      } catch (err) {
        showBanner(err.message, true);
      }
    });
    $('setting-project-search').addEventListener('input', () => {
      renderProjectChecklist('setting-project-checklist', 'setting_target_project', new Set(state.selectedProjectIds), $('setting-project-search').value);
    });
    $('setting-projects-all-btn').addEventListener('click', () => {
      const next = new Set(state.selectedProjectIds);
      document.querySelectorAll('input[name="setting_target_project"]').forEach((n) => {
        n.checked = true;
        next.add(n.value);
      });
      state.selectedProjectIds = state.projects.map((p) => p.project_id).filter((id) => next.has(id));
      if ($('setting-scope-type').value === 'single_project' && state.selectedProjectIds.length > 1) {
        $('setting-scope-type').value = 'multi_project';
        toggleSettingsScopeInputs();
      }
      updateProjectChecklistCounts();
    });
    $('setting-projects-clear-btn').addEventListener('click', () => {
      const next = new Set(state.selectedProjectIds);
      document.querySelectorAll('input[name="setting_target_project"]').forEach((n) => {
        n.checked = false;
        next.delete(n.value);
      });
      state.selectedProjectIds = state.projects.map((p) => p.project_id).filter((id) => next.has(id));
      if ($('setting-scope-type').value === 'organization' || $('setting-scope-type').value === 'folder') {
        $('setting-scope-type').value = 'multi_project';
        toggleSettingsScopeInputs();
      }
      updateProjectChecklistCounts();
    });
    $('proc-projects-all-btn').addEventListener('click', () => {
      document.querySelectorAll('input[name="proc_target_project"]').forEach((n) => { n.checked = true; });
      updateProjectChecklistCounts();
    });
    $('proc-projects-clear-btn').addEventListener('click', () => {
      document.querySelectorAll('input[name="proc_target_project"]').forEach((n) => { n.checked = false; });
      updateProjectChecklistCounts();
    });
    $('proc-scope-type').addEventListener('change', toggleProcessScopeInputs);
    $('proc-preview-scope-btn').addEventListener('click', async () => {
      const scope = readProcessScopePayload();
      const params = new URLSearchParams({ scope_type: scope.scope_type });
      if (scope.project_ids.length) params.set('project_ids', scope.project_ids.join(','));
      if (scope.folder_id) params.set('folder_id', scope.folder_id);
      if (scope.organization_id) params.set('organization_id', scope.organization_id);
      try {
        const preview = await api(`/v1/scope/preview?${params.toString()}`);
        $('proc-scope-preview').textContent = `${preview.project_count} project(s): ${preview.project_ids.join(', ')}`;
      } catch (err) {
        $('proc-scope-preview').textContent = '';
        showBanner(err.message, true);
      }
    });
    $('report-filter-btn').addEventListener('click', () => loadReports().catch((e) => showBanner(e.message, true)));
    $('finops-filter-service').addEventListener('change', () => loadFinops().catch((e) => showBanner(e.message, true)));
    $('finops-refresh-btn').addEventListener('click', () => loadFinops().catch((e) => showBanner(e.message, true)));
    $('finops-dispatch-btn').addEventListener('click', async () => {
      try {
        const svc = $('finops-filter-service').value;
        const payload = { workflow: 'finops' };
        if (svc) payload.resource_types = [svc];
        const run = await api('/v1/processes', { method: 'POST', body: JSON.stringify(payload) });
        showBanner(`FinOps run ${run.run_id}: ${run.summary}`);
        await refreshAll();
      } catch (err) {
        showBanner(err.message, true);
      }
    });
    $('smoke-filter-service').addEventListener('change', () => loadSmokeDetector().catch((e) => showBanner(e.message, true)));
    $('smoke-horizon').addEventListener('change', () => loadSmokeDetector().catch((e) => showBanner(e.message, true)));
    $('smoke-include-healthy').addEventListener('change', () => loadSmokeDetector().catch((e) => showBanner(e.message, true)));
    $('smoke-refresh-btn').addEventListener('click', () => loadSmokeDetector().catch((e) => showBanner(e.message, true)));
    $('sec-filter-service').addEventListener('change', () => loadSecurity().catch((e) => showBanner(e.message, true)));
    $('sec-filter-severity').addEventListener('change', () => loadSecurity().catch((e) => showBanner(e.message, true)));
    $('sec-filter-fixable').addEventListener('change', () => loadSecurity().catch((e) => showBanner(e.message, true)));
    $('sec-refresh-btn').addEventListener('click', () => loadSecurity().catch((e) => showBanner(e.message, true)));
    $('sec-patch-close-btn').addEventListener('click', () => $('sec-patch-card').classList.add('hidden'));
    $('sec-dispatch-btn').addEventListener('click', async () => {
      try {
        const svc = $('sec-filter-service').value;
        const payload = { workflow: 'secops' };
        if (svc) payload.resource_types = [svc];
        const run = await api('/v1/processes', { method: 'POST', body: JSON.stringify(payload) });
        showBanner(`CVE & Patch scan ${run.run_id}: ${run.summary}`);
        await refreshAll();
      } catch (err) {
        showBanner(err.message, true);
      }
    });
    $('smoke-dispatch-btn').addEventListener('click', async () => {
      try {
        const svc = $('smoke-filter-service').value;
        const payload = { workflow: 'smoke_detector', horizon_hours: Number($('smoke-horizon').value || 24) };
        if (svc) payload.resource_types = [svc];
        const run = await api('/v1/processes', { method: 'POST', body: JSON.stringify(payload) });
        showBanner(`Smoke Detector run ${run.run_id}: ${run.summary}`);
        await refreshAll();
      } catch (err) {
        showBanner(err.message, true);
      }
    });
    $('report-filter-service').addEventListener('change', () => loadReports().catch((e) => showBanner(e.message, true)));
    $('result-filter-category').addEventListener('change', () => loadResults().catch((e) => showBanner(e.message, true)));
    $('result-filter-service').addEventListener('change', () => loadResults().catch((e) => showBanner(e.message, true)));
    $('rem-filter-status').addEventListener('change', () => loadRemediations().catch((e) => showBanner(e.message, true)));
    $('rem-filter-service').addEventListener('change', () => loadRemediations().catch((e) => showBanner(e.message, true)));
    $('contacts-refresh-btn').addEventListener('click', () => loadContacts().catch((e) => showBanner(e.message, true)));
    $('contacts-project').addEventListener('change', () => loadContacts().catch((e) => showBanner(e.message, true)));
    $('report-close-detail').addEventListener('click', () => $('report-detail-card').classList.add('hidden'));
    $('auth-retry-btn').addEventListener('click', () => window.location.reload());
    $('cockpit-refresh-btn').addEventListener('click', () => refreshAll().catch((e) => showBanner(e.message, true)));
    $('cmd-palette-btn').addEventListener('click', openCommandPalette);
    $('cmd-close-btn').addEventListener('click', closeCommandPalette);
    $('cmd-palette').addEventListener('click', (ev) => {
      if (ev.target === $('cmd-palette')) closeCommandPalette();
    });
    $('cmd-input').addEventListener('input', (ev) => renderCommandPalette(ev.target.value));
    document.addEventListener('keydown', (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === 'k') {
        ev.preventDefault();
        if ($('cmd-palette').classList.contains('hidden')) openCommandPalette();
        else closeCommandPalette();
      } else if (ev.key === 'Escape') {
        closeCommandPalette();
        closeInspector();
      }
    });
    $('drawer-close-btn').addEventListener('click', closeInspector);
    $('inspector-backdrop').addEventListener('click', closeInspector);
    document.querySelectorAll('.persona-pill').forEach((pill) => {
      pill.addEventListener('click', () => {
        document.querySelectorAll('.persona-pill').forEach((p) => p.classList.remove('active'));
        pill.classList.add('active');
        state.persona = pill.dataset.persona || 'all';
        renderCockpit();
      });
    });
    document.querySelectorAll('[data-jump-tab]').forEach((btn) => {
      btn.addEventListener('click', () => switchTab(btn.dataset.jumpTab));
    });
    $('cockpit-quick-cve-btn').addEventListener('click', () => $('sec-dispatch-btn').click());
    $('cockpit-quick-audit-btn').addEventListener('click', async () => {
      try {
        const run = await api('/v1/processes', { method: 'POST', body: JSON.stringify({ workflow: 'full_audit' }) });
        showBanner(`Completed ${run.run_id}: ${run.summary}`);
        await refreshAll();
      } catch (err) {
        showBanner(err.message, true);
      }
    });

    $('settings-form').addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const checked = document.querySelector('input[name="execution_mode"]:checked');
      let scopeType = $('setting-scope-type').value;
      let targetIds = state.selectedProjectIds.slice();
      const defaultProject = $('setting-project').value.trim();
      if (scopeType === 'single_project') {
        if (targetIds.length > 1) {
          scopeType = 'multi_project';
          $('setting-scope-type').value = scopeType;
          toggleSettingsScopeInputs();
        } else if (targetIds.length === 0 && defaultProject) {
          targetIds = [defaultProject];
        }
      } else if (scopeType === 'multi_project' && targetIds.length === 0) {
        showBanner('Select at least one project checkbox to include in the solution.', true);
        return;
      }
      const services = checkedValues('setting_resource_type');
      try {
        const updated = await api('/v1/settings', {
          method: 'PATCH',
          body: JSON.stringify({
            execution_mode: checked ? checked.value : undefined,
            autonomy_level: $('setting-level').value,
            min_confidence: Number($('setting-confidence').value),
            max_blast_radius_ratio: Number($('setting-blast-radius').value),
            default_project_id: defaultProject || (targetIds[0] || ''),
            scope_type: scopeType,
            target_project_ids: targetIds,
            folder_id: $('setting-folder-id').value.trim(),
            organization_id: $('setting-org-id').value.trim(),
            enabled_resource_types: services,
          }),
        });
        renderSettings(updated);
        showBanner(`Saved setup: scope=${updated.scope_type} (${updated.target_project_ids.length} selected), level=${updated.autonomy_level}, mode=${updated.execution_mode}.`);
        await Promise.all([loadAudit(), loadFinops(), loadSmokeDetector()]);
      } catch (err) {
        showBanner(err.message, true);
      }
    });

    $('process-form').addEventListener('submit', async (ev) => {
      ev.preventDefault();
      try {
        const modeVal = $('proc-mode').value || null;
        const scope = readProcessScopePayload();
        const run = await api('/v1/processes', {
          method: 'POST',
          body: JSON.stringify({
            scope_type: scope.scope_type,
            project_ids: scope.project_ids,
            folder_id: scope.folder_id,
            organization_id: scope.organization_id,
            resource_types: checkedValues('proc_resource_type'),
            location: $('proc-location').value.trim(),
            workflow: $('proc-workflow').value,
            execution_mode: modeVal,
            desired_specs_json: $('proc-manifests').value.trim(),
          }),
        });
        showBanner(`Completed ${run.run_id}: ${run.summary}`);
        await refreshAll();
      } catch (err) {
        showBanner(err.message, true);
      }
    });

    $('contact-override-form').addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const projectId = $('contacts-project').value;
      const categories = $('override-categories').value.split(',').map((s) => s.trim()).filter(Boolean);
      try {
        await api(`/v1/projects/${encodeURIComponent(projectId)}/contacts`, {
          method: 'POST',
          body: JSON.stringify({ email: $('override-email').value.trim(), categories }),
        });
        $('override-email').value = '';
        $('override-categories').value = '';
        showBanner(`Added project contact override for ${projectId}.`);
        await loadContacts();
      } catch (err) {
        showBanner(err.message, true);
      }
    });

    $('user-create-form').addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const assigned = $('new-user-projects').value.split(',').map((s) => s.trim()).filter(Boolean);
      try {
        await api('/v1/users', {
          method: 'POST',
          body: JSON.stringify({
            email: $('new-user-email').value.trim(),
            display_name: $('new-user-name').value.trim(),
            role: $('new-user-role').value,
            assigned_projects: assigned,
          }),
        });
        $('new-user-email').value = '';
        $('new-user-name').value = '';
        $('new-user-projects').value = '';
        showBanner('Added console user.');
        await loadUsers();
      } catch (err) {
        showBanner(err.message, true);
      }
    });
  }

  function authMethodLabel(method) {
    if (method === 'iap_jwt') return 'auth: Google IAP (JWT)';
    if (method === 'google_oidc') return 'auth: Google OIDC';
    if (method === 'iap_header') return 'auth: IAP Header';
    if (method === 'dev_fallback') return 'auth: Local Dev';
    return 'auth: --';
  }

  function showAuthGate(title, message, switchUrl = '') {
    $('auth-gate-title').textContent = title;
    $('auth-gate-message').textContent = message;
    const switchLink = $('auth-switch-link');
    if (switchUrl) {
      switchLink.href = switchUrl;
      switchLink.classList.remove('hidden');
    } else {
      switchLink.classList.add('hidden');
    }
    $('auth-gate-card').classList.remove('hidden');
    document.querySelectorAll('.panel').forEach((p) => p.classList.remove('active'));
  }

  function showLoginScreen() {
    state.entered = false;
    try { sessionStorage.removeItem('day2_console_entered'); } catch (_) {}
    $('app-shell').classList.add('hidden');
    $('login-screen').classList.remove('hidden');
  }

  async function enterPlatform() {
    if (!state.me) {
      window.location.reload();
      return;
    }
    state.entered = true;
    try { sessionStorage.setItem('day2_console_entered', '1'); } catch (_) {}
    $('login-screen').classList.add('hidden');
    $('app-shell').classList.remove('hidden');
    $('auth-gate-card').classList.add('hidden');
    $('current-user-label').textContent = `${state.me.display_name} (${state.me.role})`;
    applyRoleVisibility();
    try {
      await refreshAll();
    } catch (err) {
      showBanner(`Unable to load console data: ${err.message}`, true);
    }
  }

  function renderLoginState({ pillText, pillClass, authText, message, user = null, email = '', switchUrl = '', enterLabel = 'Continue to Platform', canEnter = false }) {
    const pill = $('login-status-pill');
    pill.textContent = pillText;
    pill.className = `badge ${pillClass}`;
    $('login-auth-method').textContent = authText;
    $('login-message').textContent = message;

    const acctRow = $('login-account-row');
    if (user || email) {
      const display = (user && user.display_name) ? user.display_name : (email || 'Google Account');
      const addr = (user && user.email) ? user.email : email;
      const role = (user && user.role) ? user.role : 'unauthorized';
      $('login-account-avatar').textContent = (display || 'G').trim().charAt(0).toUpperCase();
      $('login-account-name').textContent = display;
      $('login-account-email').textContent = addr;
      const roleBadge = $('login-account-role');
      roleBadge.textContent = role;
      roleBadge.className = `badge ${user ? 'badge-ok' : 'badge-danger'}`;
      acctRow.classList.remove('hidden');
    } else {
      acctRow.classList.add('hidden');
    }

    const enterBtn = $('login-enter-btn');
    enterBtn.textContent = enterLabel;
    enterBtn.disabled = false;
    enterBtn.dataset.canEnter = canEnter ? '1' : '0';

    const switchLink = $('login-switch-link');
    if (switchUrl) {
      switchLink.href = switchUrl;
      switchLink.classList.remove('hidden');
    } else {
      switchLink.classList.add('hidden');
    }
  }

  async function init() {
    wireEvents();
    $('login-enter-btn').addEventListener('click', () => {
      if ($('login-enter-btn').dataset.canEnter === '1') {
        enterPlatform();
      } else {
        window.location.reload();
      }
    });
    const lockBtn = $('lock-login-btn');
    if (lockBtn) {
      lockBtn.addEventListener('click', () => showLoginScreen());
    }

    try {
      const session = await api('/v1/auth/session');
      state.session = session;
      const authText = authMethodLabel(session.auth_method);
      $('auth-method-badge').textContent = authText;
      const logoutLink = $('iap-logout-link');
      if (session.iap_logout_url) {
        logoutLink.href = session.iap_logout_url;
        logoutLink.classList.remove('hidden');
      } else {
        logoutLink.classList.add('hidden');
      }

      if (!session.authorized || !session.user) {
        $('current-user-label').textContent = session.email ? `${session.email} (unauthorized)` : 'Unauthorized';
        const msg = `Signed in as ${session.email || 'unknown Google account'}, but this account is not yet enabled in the Day-2 Console RBAC directory. Ask an admin to add ${session.email || 'your email'} under Users & Essential Contacts (or set bootstrap_admin_email / auto_provision_iap_viewer).`;
        renderLoginState({
          pillText: 'Account Not Authorized',
          pillClass: 'badge-danger',
          authText,
          message: msg,
          email: session.email || '',
          switchUrl: session.iap_logout_url || '',
          enterLabel: 'Retry Sign-In',
          canEnter: false,
        });
        showAuthGate('Google Account Not Authorized for Console', msg, session.iap_logout_url || '');
        return;
      }

      state.me = session.user;
      renderLoginState({
        pillText: 'Google Cloud Session Verified',
        pillClass: 'badge-ok',
        authText,
        message: 'Your Google Cloud identity is verified and authorized. Click below to enter the Platform Engineering Cockpit.',
        user: session.user,
        switchUrl: session.iap_logout_url || '',
        enterLabel: 'Enter Platform',
        canEnter: true,
      });

      let alreadyEntered = false;
      try { alreadyEntered = sessionStorage.getItem('day2_console_entered') === '1'; } catch (_) {}
      if (alreadyEntered) {
        await enterPlatform();
      }
    } catch (err) {
      $('auth-method-badge').textContent = 'auth: unauthenticated';
      $('current-user-label').textContent = 'Unauthenticated';
      const msg = `Unable to establish an authenticated Google Cloud IAP session (${err.message}). Click Sign in with Google Cloud to authenticate via the External HTTPS Load Balancer.`;
      renderLoginState({
        pillText: 'Sign-In Required',
        pillClass: 'badge-dry',
        authText: 'auth: unauthenticated',
        message: msg,
        enterLabel: 'Sign in with Google Cloud',
        canEnter: false,
      });
      showAuthGate('Google Cloud Sign-In Required', msg);
    }
  }

  document.addEventListener('DOMContentLoaded', init);
})();
