(() => {
  'use strict';

  const state = { me: null, projects: [], settings: null };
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
    if (['completed', 'executed', 'sent', 'approved', 'VALID'].includes(status)) return 'badge badge-ok';
    if (['failed', 'rejected', 'cancelled', 'INVALID', 'no_contacts_found'].includes(status)) return 'badge badge-danger';
    if (['dry_run_preview', 'simulated_dry_run', 'dry_run'].includes(status)) return 'badge badge-dry';
    return 'badge badge-notify';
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

  function populateProjectSelects() {
    const targets = [$('proc-project'), $('contacts-project')];
    targets.forEach((select) => {
      const prev = select.value;
      select.replaceChildren();
      state.projects.forEach((p) => {
        const opt = document.createElement('option');
        opt.value = p.project_id;
        opt.textContent = p.project_id;
        select.appendChild(opt);
      });
      if (prev && state.projects.some((p) => p.project_id === prev)) select.value = prev;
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
    const isOrg = $('setting-scope-type').value === 'organization';
    $('setting-projects-wrap').classList.toggle('hidden', isOrg);
    $('setting-org-wrap').classList.toggle('hidden', !isOrg);
  }

  function toggleProcessScopeInputs() {
    const scope = $('proc-scope-type').value;
    $('proc-single-wrap').classList.toggle('hidden', scope !== 'single_project');
    $('proc-multi-wrap').classList.toggle('hidden', scope !== 'multi_project');
    $('proc-org-wrap').classList.toggle('hidden', scope !== 'organization');
  }

  function readProcessScopePayload() {
    const scopeType = $('proc-scope-type').value;
    if (scopeType === 'single_project') {
      return { scope_type: scopeType, project_ids: [$('proc-project').value].filter(Boolean), organization_id: '' };
    }
    if (scopeType === 'multi_project') {
      const ids = $('proc-project-ids').value.split(',').map((s) => s.trim()).filter(Boolean);
      return { scope_type: scopeType, project_ids: ids, organization_id: '' };
    }
    return { scope_type: scopeType, project_ids: [], organization_id: $('proc-org-id').value.trim() };
  }

  function renderSettings(settings) {
    state.settings = settings;
    $('active-scope-badge').textContent = settings.scope_type === 'organization'
      ? `scope: org/${settings.organization_id}`
      : `scope: ${settings.scope_type}`;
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
    $('setting-project').value = settings.default_project_id;
    $('setting-scope-type').value = settings.scope_type;
    $('setting-target-projects').value = (settings.target_project_ids || []).join(',');
    $('setting-org-id').value = settings.organization_id || '';
    setCheckedValues('setting_resource_type', settings.enabled_resource_types);
    toggleSettingsScopeInputs();
    if (!$('proc-org-id').value && settings.organization_id) {
      $('proc-org-id').value = settings.organization_id;
    }
    if (!$('proc-project-ids').value && settings.target_project_ids) {
      $('proc-project-ids').value = settings.target_project_ids.join(',');
    }
  }

  function emptyRow(colspan, message) {
    const tr = document.createElement('tr');
    const td = el('td', 'muted', message);
    td.colSpan = colspan;
    tr.appendChild(td);
    return tr;
  }

  async function loadProcesses() {
    const data = await api('/v1/processes');
    const body = $('processes-body');
    body.replaceChildren();
    if (!data.processes.length) {
      body.appendChild(emptyRow(8, 'No process runs yet. Launch a workflow above.'));
      return;
    }
    data.processes.forEach((run) => {
      const tr = document.createElement('tr');
      const scopeLabel = run.scope_type === 'organization'
        ? `org/${run.organization_id} (${run.target_project_ids.length})`
        : (run.target_project_ids || []).join(', ');
      tr.append(
        el('td', '', run.run_id),
        el('td', '', scopeLabel),
        el('td', '', (run.resource_types || []).join(', ')),
        el('td', '', run.workflow),
        (() => { const td = document.createElement('td'); td.appendChild(el('span', modeBadgeClass(run.execution_mode), run.execution_mode)); return td; })(),
        (() => { const td = document.createElement('td'); td.appendChild(el('span', statusBadgeClass(run.status), run.status)); return td; })(),
        el('td', '', run.summary),
        (() => {
          const td = document.createElement('td');
          if (hasRole('operator') && (run.status === 'queued' || run.status === 'running')) {
            const btn = el('button', 'btn btn-danger', 'Cancel');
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
            td.appendChild(btn);
          }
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
    if (!params.toString()) $('kpi-reports').textContent = String(data.reports.length);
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
      const pendingCount = data.remediations.filter((r) => r.status === 'pending_review' || r.status === 'approved').length;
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
      tr.append(
        el('td', '', rem.remediation_id),
        el('td', '', `${rem.project_id} / ${rem.resource_type} / ${rem.resource_name}`),
        el('td', '', rem.service_tier),
        el('td', '', String(rem.confidence)),
        statusTd,
        el('td', '', rem.summary),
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

  async function refreshAll() {
    const [settings, projects] = await Promise.all([api('/v1/settings'), api('/v1/projects')]);
    renderSettings(settings);
    state.projects = projects.projects;
    $('kpi-projects').textContent = String(state.projects.length);
    populateProjectSelects();
    await Promise.all([loadProcesses(), loadReports(), loadResults(), loadAudit(), loadRemediations(), loadContacts(), loadUsers()]);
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

    $('setting-scope-type').addEventListener('change', toggleSettingsScopeInputs);
    $('proc-scope-type').addEventListener('change', toggleProcessScopeInputs);
    $('proc-preview-scope-btn').addEventListener('click', async () => {
      const scope = readProcessScopePayload();
      const params = new URLSearchParams({ scope_type: scope.scope_type });
      if (scope.project_ids.length) params.set('project_ids', scope.project_ids.join(','));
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
    $('report-filter-service').addEventListener('change', () => loadReports().catch((e) => showBanner(e.message, true)));
    $('result-filter-category').addEventListener('change', () => loadResults().catch((e) => showBanner(e.message, true)));
    $('result-filter-service').addEventListener('change', () => loadResults().catch((e) => showBanner(e.message, true)));
    $('rem-filter-status').addEventListener('change', () => loadRemediations().catch((e) => showBanner(e.message, true)));
    $('rem-filter-service').addEventListener('change', () => loadRemediations().catch((e) => showBanner(e.message, true)));
    $('contacts-refresh-btn').addEventListener('click', () => loadContacts().catch((e) => showBanner(e.message, true)));
    $('contacts-project').addEventListener('change', () => loadContacts().catch((e) => showBanner(e.message, true)));
    $('report-close-detail').addEventListener('click', () => $('report-detail-card').classList.add('hidden'));

    $('settings-form').addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const checked = document.querySelector('input[name="execution_mode"]:checked');
      const targetIds = $('setting-target-projects').value.split(',').map((s) => s.trim()).filter(Boolean);
      const services = checkedValues('setting_resource_type');
      try {
        const updated = await api('/v1/settings', {
          method: 'PATCH',
          body: JSON.stringify({
            execution_mode: checked ? checked.value : undefined,
            autonomy_level: $('setting-level').value,
            min_confidence: Number($('setting-confidence').value),
            max_blast_radius_ratio: Number($('setting-blast-radius').value),
            default_project_id: $('setting-project').value.trim(),
            scope_type: $('setting-scope-type').value,
            target_project_ids: targetIds,
            organization_id: $('setting-org-id').value.trim(),
            enabled_resource_types: services,
          }),
        });
        renderSettings(updated);
        showBanner(`Saved setup: scope=${updated.scope_type}, level=${updated.autonomy_level}, mode=${updated.execution_mode}.`);
        await loadAudit();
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
            organization_id: scope.organization_id,
            resource_types: checkedValues('proc_resource_type'),
            location: $('proc-location').value.trim(),
            cluster_name: $('proc-cluster').value.trim(),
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

  async function init() {
    wireEvents();
    try {
      state.me = await api('/v1/me');
      $('current-user-label').textContent = `${state.me.display_name} (${state.me.role})`;
      applyRoleVisibility();
      await refreshAll();
    } catch (err) {
      $('current-user-label').textContent = 'Unauthenticated';
      showBanner(`Unable to load console: ${err.message}`, true);
    }
  }

  document.addEventListener('DOMContentLoaded', init);
})();
