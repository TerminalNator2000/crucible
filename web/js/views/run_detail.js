/** Screen 4: Run Detail — verdict summary, per-pack results, issues, captured outputs + Mark Golden, Export Markdown. */
import { api } from '../api.js';
import {
  esc,
  fmtDuration,
  fmtTime,
  issueStatusBadge,
  packStatusBadge,
  severityBadge,
  toast,
  verdictBadge,
  verdictHeroClass,
} from '../utils.js';

export async function renderRunDetail(container, runId, { state, navigate, refreshGlobalState }) {
  const data = await api.getRun(runId);
  const run = data.run;
  const project = data.project;
  const issues = data.issues || [];
  const artifacts = data.artifacts || [];
  const packMetaMap = Object.fromEntries((state.meta?.packs || []).map((p) => [p.id, p]));

  const packCards = (run.selected_packs || Object.keys(run.pack_results || {}))
    .map((pid) => {
      const pr = (run.pack_results || {})[pid] || {};
      const meta = packMetaMap[pid] || { name: pid };
      const logLines = (pr.logs || []).join('\n');
      return `
        <details class="card" style="padding:14px 16px;">
          <summary style="cursor:pointer;list-style:none;">
            <div class="row-between">
              <div class="row">
                <strong>${esc(meta.name)}</strong>
                ${packStatusBadge(pr.status)}
                ${pr.issue_count > 0 ? `<span class="badge badge-fail">${esc(pr.issue_count)} issue${pr.issue_count === 1 ? '' : 's'}</span>` : ''}
              </div>
              <div class="row muted" style="font-size:12.5px;">
                <span>${esc(pr.summary || '')}</span>
                <span class="mono">${fmtDuration(pr.duration_ms)}</span>
              </div>
            </div>
          </summary>
          <div style="margin-top:12px;">
            <div class="log-box">${esc(logLines || 'No log lines recorded.')}</div>
          </div>
        </details>
      `;
    })
    .join('');

  container.innerHTML = `
    <div class="page-header">
      <div>
        <div class="muted" style="font-size:12px;"><a href="#/history">← Run History</a></div>
        <h1 class="page-title">Run Detail — ${esc(project?.name || run.project_id)}</h1>
        <p class="page-subtitle"><code class="mono">${esc(run.id)}</code> · Started ${fmtTime(run.started_at)} · Finished ${fmtTime(run.finished_at)}</p>
      </div>
      <div class="header-actions">
        <a href="/api/runs/${esc(run.id)}/report.md" download="crucible-report-${esc(run.id)}.md" class="btn btn-primary">↓ Export Report (Markdown)</a>
        <button class="btn btn-accent" id="rd-rerun-btn" type="button">↻ Re-run Same Packs</button>
      </div>
    </div>

    <div class="stack-lg">
      <div class="verdict-hero ${verdictHeroClass(run.verdict)}">
        <div>
          <div class="verdict-label">Deterministic Verdict</div>
          <div class="verdict-text">${esc(run.verdict)}</div>
          <div class="muted" style="font-size:13px;margin-top:2px;">
            ${esc(issues.length)} issue(s) across ${esc((run.selected_packs || []).length)} check pack(s) · Sandbox: <strong>${esc(run.sandbox_mode)}</strong>
          </div>
        </div>
        <div>${verdictBadge(run.verdict)}</div>
      </div>

      ${
        run.sandbox_warning
          ? `<div class="card" style="background:#fffbeb;border-color:#fde68a;color:#92400e;font-size:13px;">
               <strong>Sandbox Notice:</strong> ${esc(run.sandbox_warning)}
             </div>`
          : ''
      }

      <div class="stack-sm">
        <h2 class="card-title">Per-Pack Results (click any pack to inspect logs)</h2>
        ${packCards}
      </div>

      <div class="card" style="padding:0;overflow:hidden;">
        <div style="padding:16px 20px;border-bottom:1px solid var(--border);" class="row-between">
          <h2 class="card-title" style="margin:0;">Issues Found in This Run (${esc(issues.length)})</h2>
          <a href="#/issues" class="btn btn-sm">Open Issue Inbox →</a>
        </div>
        ${
          issues.length === 0
            ? `<div style="padding:24px;text-align:center;" class="muted">Zero issues recorded in this run.</div>`
            : `
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Severity</th>
                  <th>Issue</th>
                  <th>Pack</th>
                  <th>Location</th>
                  <th>Seen</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                ${issues
                  .map(
                    (iss) => `
                  <tr class="clickable" data-issue-id="${esc(iss.id)}">
                    <td>${severityBadge(iss.severity)}</td>
                    <td>
                      <div style="font-weight:650;">${esc(iss.title)}</div>
                      ${iss.is_regression ? '<span class="badge badge-regression" style="margin-top:4px;">REGRESSION</span>' : ''}
                    </td>
                    <td><span class="badge badge-info">${esc((packMetaMap[iss.pack] || {}).short_name || iss.pack)}</span></td>
                    <td class="mono" style="font-size:12px;">${esc(iss.location)}</td>
                    <td>${esc(iss.times_seen)}×</td>
                    <td>${issueStatusBadge(iss.status)}</td>
                  </tr>`
                  )
                  .join('')}
              </tbody>
            </table>
          </div>`
        }
      </div>

      <div class="card stack-md">
        <div class="row-between">
          <div>
            <h2 class="card-title" style="margin:0;">Captured Outputs (${esc(artifacts.length)})</h2>
            <p class="help-text" style="margin:2px 0 0;">Mark any captured API response, CLI output, or generated file as a locked Golden baseline in one click.</p>
          </div>
          <a href="#/expectations?tab=goldens" class="btn btn-sm">View Golden Baselines</a>
        </div>
        ${
          artifacts.length === 0
            ? `<div class="muted">No output artifacts were captured during this run.</div>`
            : artifacts
                .map(
                  (art) => `
                <div class="pack-card">
                  <div class="row-between">
                    <div>
                      <strong class="mono">${esc(art.name)}</strong>
                      <span class="badge badge-info" style="margin-left:6px;">${esc(art.artifact_type)}</span>
                      <span class="muted mono" style="font-size:11.5px;margin-left:6px;">sha256: ${esc(art.sha256.slice(0, 12))}</span>
                    </div>
                    <button type="button" class="btn btn-sm btn-accent" data-mark-golden="${esc(art.id)}" data-art-name="${esc(art.name)}">★ Mark Output as Golden</button>
                  </div>
                  <pre class="code-block" style="margin-top:8px;max-height:220px;">${esc(art.preview || '')}</pre>
                </div>`
                )
                .join('')
        }
      </div>
    </div>
  `;

  container.querySelectorAll('tr[data-issue-id]').forEach((tr) => {
    tr.addEventListener('click', () => navigate(`#/issues/${tr.dataset.issueId}`));
  });

  container.querySelector('#rd-rerun-btn')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const res = await api.startRun(run.project_id, {
        selected_packs: run.selected_packs,
        options: run.options || {},
      });
      navigate(`#/run/${res.run.id}`);
    } catch (err) {
      toast(err.message, 'error');
      btn.disabled = false;
    }
  });

  container.querySelectorAll('button[data-mark-golden]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const aid = btn.dataset.markGolden;
      const artName = btn.dataset.artName;
      btn.disabled = true;
      btn.textContent = 'Locking Golden...';
      try {
        const res = await api.markArtifactGolden(aid, { name: `Golden: ${artName}` });
        toast(`Locked "${res.expectation.name}" (v${res.expectation.version}) as golden!`, 'success');
        btn.textContent = `✓ Golden v${res.expectation.version}`;
      } catch (err) {
        toast(err.message, 'error');
        btn.disabled = false;
        btn.textContent = '★ Mark Output as Golden';
      }
    });
  });
}
