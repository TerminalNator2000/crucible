/** Screen 5: Issue Inbox — deduplicated issues across runs with filters & status workflow. */
import { api } from '../api.js';
import { esc, fmtTime, issueStatusBadge, openModal, severityBadge, toast } from '../utils.js';

export async function renderIssueInbox(container, { state, navigate, refreshGlobalState }) {
  const filters = {
    project_id: state.activeProjectId || '',
    severity: '',
    pack: '',
    status: '',
    regression: '',
    q: '',
  };

  const packMetaMap = Object.fromEntries((state.meta?.packs || []).map((p) => [p.id, p]));
  const projectMap = Object.fromEntries((state.projects || []).map((p) => [p.id, p]));

  const loadAndDraw = async () => {
    const res = await api.listIssues(filters);
    const issues = res.issues || [];

    const tbody = container.querySelector('#inbox-tbody');
    const countEl = container.querySelector('#inbox-count');
    if (countEl) countEl.textContent = `${issues.length} deduplicated issue${issues.length === 1 ? '' : 's'}`;

    if (!tbody) return;
    if (issues.length === 0) {
      tbody.innerHTML = `
        <tr>
          <td colspan="7" style="text-align:center;padding:34px;" class="muted">
            No issues match the current filters. Run a verification check or relax your filters.
          </td>
        </tr>
      `;
      return;
    }

    tbody.innerHTML = issues
      .map((iss) => {
        const pname = (projectMap[iss.project_id] || {}).name || iss.project_id;
        const packShort = (packMetaMap[iss.pack] || {}).short_name || iss.pack;
        return `
          <tr class="clickable" data-open-issue="${esc(iss.id)}">
            <td>${severityBadge(iss.severity)}</td>
            <td>
              <div style="font-weight:650;">${esc(iss.title)}</div>
              <div class="muted" style="font-size:12px;margin-top:2px;">
                ${!filters.project_id ? `<strong>${esc(pname)}</strong> · ` : ''}
                <span class="mono">${esc(iss.location)}</span>
              </div>
              ${iss.is_regression ? '<span class="badge badge-regression" style="margin-top:4px;">REOPENED REGRESSION</span>' : ''}
            </td>
            <td><span class="badge badge-info">${esc(packShort)}</span></td>
            <td>
              <strong>${esc(iss.times_seen)}×</strong>
              <div class="muted" style="font-size:11.5px;">First: ${fmtTime(iss.first_seen_at)}</div>
            </td>
            <td style="font-size:12px;">${fmtTime(iss.last_seen_at)}</td>
            <td>
              ${issueStatusBadge(iss.status)}
              ${iss.ignore_reason ? `<div class="muted" style="font-size:11px;margin-top:2px;">${esc(iss.ignore_reason)}</div>` : ''}
            </td>
            <td style="text-align:right;" data-stop-click="1">
              <div class="row" style="justify-content:flex-end;gap:5px;">
                ${iss.status === 'open' ? `<button class="btn btn-sm" data-status-act="acknowledged" data-id="${esc(iss.id)}" type="button">Ack</button>` : ''}
                ${iss.status !== 'resolved' ? `<button class="btn btn-sm" data-status-act="resolved" data-id="${esc(iss.id)}" type="button">Resolve</button>` : `<button class="btn btn-sm" data-status-act="open" data-id="${esc(iss.id)}" type="button">Reopen</button>`}
                ${iss.status !== 'ignored' ? `<button class="btn btn-sm" data-status-act="ignored" data-id="${esc(iss.id)}" type="button">Ignore</button>` : ''}
              </div>
            </td>
          </tr>
        `;
      })
      .join('');

    tbody.querySelectorAll('tr[data-open-issue]').forEach((tr) => {
      tr.addEventListener('click', (e) => {
        if (e.target.closest('[data-stop-click]')) return;
        navigate(`#/issues/${tr.dataset.openIssue}`);
      });
    });

    tbody.querySelectorAll('button[data-status-act]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const id = btn.dataset.id;
        const targetStatus = btn.dataset.statusAct;
        if (targetStatus === 'ignored') {
          openModal({
            title: 'Ignore Issue (Reason Required)',
            bodyHtml: `
              <div class="field">
                <label for="ign-reason">Why is this issue being ignored?</label>
                <input id="ign-reason" class="input" placeholder="e.g. Accepted legacy behavior until Q1 migration" />
              </div>
            `,
            footerHtml: `
              <button type="button" class="btn" id="ign-cancel">Cancel</button>
              <button type="button" class="btn btn-primary" id="ign-save">Confirm Ignore</button>
            `,
            onMount(root, close) {
              root.querySelector('#ign-cancel').addEventListener('click', close);
              root.querySelector('#ign-save').addEventListener('click', async () => {
                const reason = root.querySelector('#ign-reason').value.trim();
                if (!reason) {
                  toast('Please provide a reason for ignoring.', 'error');
                  return;
                }
                await api.updateIssueStatus(id, 'ignored', reason);
                close();
                await refreshGlobalState();
                toast('Issue marked as ignored.', 'info');
                loadAndDraw();
              });
            },
          });
          return;
        }
        try {
          await api.updateIssueStatus(id, targetStatus);
          await refreshGlobalState();
          toast(`Issue status updated to ${targetStatus}.`, 'success');
          loadAndDraw();
        } catch (err) {
          toast(err.message, 'error');
        }
      });
    });
  };

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Issue Inbox</h1>
        <p class="page-subtitle">Deduplicated across runs by fingerprint. Resolved issues that reappear reopen automatically as regressions.</p>
      </div>
      <div class="header-actions">
        <span class="badge badge-info" id="inbox-count">Loading...</span>
      </div>
    </div>

    <div class="card stack-md" style="margin-bottom:16px;">
      <div class="grid-4">
        <div class="field">
          <label>Search</label>
          <input id="f-search" class="input" placeholder="Title, file, endpoint..." />
        </div>
        <div class="field">
          <label>Severity</label>
          <select id="f-severity" class="input">
            <option value="">All severities</option>
            <option value="critical">Critical</option>
            <option value="high">High</option>
            <option value="medium">Medium</option>
            <option value="low">Low</option>
            <option value="info">Info</option>
          </select>
        </div>
        <div class="field">
          <label>Check Pack</label>
          <select id="f-pack" class="input">
            <option value="">All packs</option>
            ${(state.meta?.packs || []).map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('')}
          </select>
        </div>
        <div class="field">
          <label>Status</label>
          <select id="f-status" class="input">
            <option value="">All statuses</option>
            <option value="open">Open</option>
            <option value="acknowledged">Acknowledged</option>
            <option value="resolved">Resolved</option>
            <option value="ignored">Ignored</option>
          </select>
        </div>
      </div>
      <div class="row-between">
        <label class="row" style="gap:6px;cursor:pointer;font-size:13px;">
          <input type="checkbox" id="f-regression" /> Show reopened regressions only
        </label>
        <button type="button" class="btn btn-sm" id="f-reset">Reset Filters</button>
      </div>
    </div>

    <div class="card" style="padding:0;overflow:hidden;">
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Severity</th>
              <th>Issue &amp; Location</th>
              <th>Pack</th>
              <th>Seen</th>
              <th>Last Seen</th>
              <th>Status</th>
              <th style="text-align:right;">Workflow</th>
            </tr>
          </thead>
          <tbody id="inbox-tbody"></tbody>
        </table>
      </div>
    </div>
  `;

  container.querySelector('#f-search')?.addEventListener('input', (e) => {
    filters.q = e.target.value.trim();
    loadAndDraw();
  });
  container.querySelector('#f-severity')?.addEventListener('change', (e) => {
    filters.severity = e.target.value;
    loadAndDraw();
  });
  container.querySelector('#f-pack')?.addEventListener('change', (e) => {
    filters.pack = e.target.value;
    loadAndDraw();
  });
  container.querySelector('#f-status')?.addEventListener('change', (e) => {
    filters.status = e.target.value;
    loadAndDraw();
  });
  container.querySelector('#f-regression')?.addEventListener('change', (e) => {
    filters.regression = e.target.checked ? '1' : '';
    loadAndDraw();
  });
  container.querySelector('#f-reset')?.addEventListener('click', () => {
    filters.severity = '';
    filters.pack = '';
    filters.status = '';
    filters.regression = '';
    filters.q = '';
    container.querySelector('#f-search').value = '';
    container.querySelector('#f-severity').value = '';
    container.querySelector('#f-pack').value = '';
    container.querySelector('#f-status').value = '';
    container.querySelector('#f-regression').checked = false;
    loadAndDraw();
  });

  await loadAndDraw();
}
