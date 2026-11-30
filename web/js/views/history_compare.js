/** Screen 8: Run History & Regression Compare — select any two runs to diff fixed, introduced, persisting issues and output drifts. */
import { api } from '../api.js';
import {
  esc,
  fmtTime,
  renderSideBySideDiff,
  severityBadge,
  toast,
  verdictBadge,
} from '../utils.js';

export async function renderHistoryCompare(container, { state, navigate }) {
  const pid = state.activeProjectId || '';
  const res = await api.listRuns(pid);
  const runs = res.runs || [];
  const projectMap = Object.fromEntries((state.projects || []).map((p) => [p.id, p]));

  let selectedBase = runs.length >= 2 ? runs[1].id : '';
  let selectedTarget = runs.length >= 1 ? runs[0].id : '';

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Run History &amp; Regression Compare</h1>
        <p class="page-subtitle">Review past verification runs and compare any two runs side-by-side to spot regressions or output drift.</p>
      </div>
      <div class="header-actions">
        <a href="#/run" class="btn btn-accent">▶ New Verification Run</a>
      </div>
    </div>

    ${
      runs.length === 0
        ? `<div class="empty-state"><h3>No runs recorded yet</h3><p>Launch a verification run to build project health history and enable regression comparison.</p></div>`
        : `
      <div class="stack-lg">
        <div class="card stack-md">
          <div class="row-between">
            <strong>Compare Two Runs</strong>
            <span class="help-text">Select Base (earlier) and Target (newer) runs to see issues fixed, newly introduced, and outputs drifted.</span>
          </div>
          <div class="grid-3" style="align-items:end;">
            <div class="field">
              <label for="cmp-base">Base Run (Before)</label>
              <select id="cmp-base" class="input mono">
                ${runs.map((r) => `<option value="${esc(r.id)}" ${r.id === selectedBase ? 'selected' : ''}>${esc(r.id)} · ${esc(r.verdict)} (${esc(r.issue_count)} issues)</option>`).join('')}
              </select>
            </div>
            <div class="field">
              <label for="cmp-target">Target Run (After)</label>
              <select id="cmp-target" class="input mono">
                ${runs.map((r) => `<option value="${esc(r.id)}" ${r.id === selectedTarget ? 'selected' : ''}>${esc(r.id)} · ${esc(r.verdict)} (${esc(r.issue_count)} issues)</option>`).join('')}
              </select>
            </div>
            <div>
              <button type="button" class="btn btn-primary" id="cmp-run-btn" style="width:100%;">⇄ Compare Selected Runs</button>
            </div>
          </div>
          <div id="cmp-result-slot"></div>
        </div>

        <div class="card" style="padding:0;overflow:hidden;">
          <div style="padding:14px 18px;border-bottom:1px solid var(--border);"><strong>All Runs (${runs.length})</strong></div>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Run ID</th>
                  <th>Project</th>
                  <th>Verdict</th>
                  <th>Issues</th>
                  <th>Packs</th>
                  <th>Started</th>
                  <th style="text-align:right;">Actions</th>
                </tr>
              </thead>
              <tbody>
                ${runs
                  .map(
                    (r) => `
                  <tr class="clickable" data-open-run="${esc(r.id)}">
                    <td class="mono">${esc(r.id)}</td>
                    <td>${esc((projectMap[r.project_id] || {}).name || r.project_id)}</td>
                    <td>${verdictBadge(r.verdict)}</td>
                    <td><strong>${esc(r.issue_count ?? 0)}</strong></td>
                    <td>${esc((r.selected_packs || []).length)}</td>
                    <td>${fmtTime(r.started_at)}</td>
                    <td style="text-align:right;" data-stop="1">
                      <a href="/api/runs/${esc(r.id)}/report.md" download class="btn btn-sm">Export MD</a>
                    </td>
                  </tr>`
                  )
                  .join('')}
              </tbody>
            </table>
          </div>
        </div>
      </div>`
    }
  `;

  container.querySelectorAll('tr[data-open-run]').forEach((tr) => {
    tr.addEventListener('click', (e) => {
      if (e.target.closest('[data-stop]')) return;
      navigate(`#/runs/${tr.dataset.openRun}`);
    });
  });

  const runCompare = async () => {
    const baseId = container.querySelector('#cmp-base')?.value;
    const targetId = container.querySelector('#cmp-target')?.value;
    if (!baseId || !targetId) return;
    if (baseId === targetId) {
      toast('Select two different runs to compare.', 'info');
      return;
    }
    const slot = container.querySelector('#cmp-result-slot');
    slot.innerHTML = `<div class="muted">Computing diff...</div>`;
    try {
      const cmp = await api.compareRuns(baseId, targetId);
      const s = cmp.summary || {};
      const renderList = (items, emptyMsg) =>
        items.length === 0
          ? `<div class="muted" style="font-size:12.5px;">${emptyMsg}</div>`
          : `<ul style="margin:6px 0 0;padding-left:18px;font-size:13px;" class="stack-sm">
              ${items
                .map(
                  (i) => `<li>${severityBadge(i.severity)} <a href="#/issues/${esc(i.id)}" style="text-decoration:underline;font-weight:600;">${esc(i.title)}</a> <span class="muted mono" style="font-size:11.5px;">(${esc(i.location)})</span></li>`
                )
                .join('')}
            </ul>`;

      slot.innerHTML = `
        <div class="stack-md" style="padding-top:10px;border-top:1px solid var(--border);">
          <div class="grid-4">
            <div class="metric-card"><div class="metric-label">Verdict Delta</div><div style="font-weight:700;margin-top:6px;">${esc(cmp.verdict_delta)}</div></div>
            <div class="metric-card"><div class="metric-label">Issues Fixed</div><div class="metric-value" style="color:var(--pass);">${esc(s.fixed_count)}</div></div>
            <div class="metric-card"><div class="metric-label">Newly Introduced</div><div class="metric-value" style="color:${s.introduced_count > 0 ? 'var(--fail)' : 'var(--text)'};">${esc(s.introduced_count)}</div></div>
            <div class="metric-card"><div class="metric-label">Outputs Drifted</div><div class="metric-value" style="color:${s.output_drift_count > 0 ? 'var(--warn)' : 'var(--text)'};">${esc(s.output_drift_count)}</div></div>
          </div>

          <div class="grid-2">
            <div class="pack-card">
              <strong style="color:var(--fail);">Newly Introduced (${s.introduced_count})</strong>
              ${renderList(cmp.introduced || [], 'No newly introduced issues.')}
            </div>
            <div class="pack-card">
              <strong style="color:var(--pass);">Fixed Since Base (${s.fixed_count})</strong>
              ${renderList(cmp.fixed || [], 'No issues fixed between these runs.')}
            </div>
          </div>

          ${
            (cmp.output_drifts || []).length > 0
              ? `
            <div class="stack-sm">
              <strong>Drifted Outputs Between Runs</strong>
              ${cmp.output_drifts
                .map(
                  (d) => `
                <details open class="pack-card">
                  <summary style="cursor:pointer;font-weight:600;">${esc(d.name)} (+${d.added_lines} / -${d.removed_lines})</summary>
                  <div style="margin-top:8px;">${renderSideBySideDiff(d.rows, baseId, targetId)}</div>
                </details>`
                )
                .join('')}
            </div>`
              : ''
          }
        </div>
      `;
    } catch (err) {
      slot.innerHTML = `<div style="color:var(--fail);">${esc(err.message)}</div>`;
    }
  };

  container.querySelector('#cmp-run-btn')?.addEventListener('click', runCompare);
}
