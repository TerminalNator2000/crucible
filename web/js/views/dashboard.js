/** Screen 1: Dashboard — fleet overview, project health cards, trend sparklines, quick run. */
import { api } from '../api.js';
import { setActiveProject } from '../app.js';
import { esc, fmtTime, renderSparkline, toast, verdictBadge } from '../utils.js';

export async function renderDashboard(container, { navigate, refreshGlobalState }) {
  const data = await api.getDashboard();
  const totals = data.totals || {};
  const cards = data.projects || [];

  const headerHtml = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Verification Dashboard</h1>
        <p class="page-subtitle">Deterministic pass/fail health across all projects. What survives the Crucible is proven.</p>
      </div>
      <div class="header-actions">
        <button class="btn" id="dash-load-demo-btn" type="button">Load Demo Project</button>
        <button class="btn btn-accent" id="dash-add-project-btn" type="button">+ Add Project</button>
      </div>
    </div>
  `;

  const metricsHtml = `
    <div class="grid-4" style="margin-bottom:20px;">
      <div class="metric-card">
        <div class="metric-label">Projects</div>
        <div class="metric-value">${esc(totals.projects || 0)}</div>
        <div class="metric-sub">Monitored repositories &amp; APIs</div>
      </div>
      <div class="metric-card">
        <div class="metric-label">Open Issues</div>
        <div class="metric-value" style="color:${totals.open_total > 0 ? 'var(--fail)' : 'var(--pass)'};">${esc(totals.open_total || 0)}</div>
        <div class="metric-sub">${esc(totals.open_critical || 0)} critical · ${esc(totals.open_high || 0)} high</div>
      </div>
      <div class="metric-card">
        <div class="metric-label">Active Regressions</div>
        <div class="metric-value" style="color:${totals.regressions > 0 ? 'var(--sev-critical)' : 'var(--text)'};">${esc(totals.regressions || 0)}</div>
        <div class="metric-sub">Resolved issues that reappeared</div>
      </div>
      <div class="metric-card">
        <div class="metric-label">Runner Sandbox</div>
        <div class="metric-value" style="font-size:18px;margin-top:8px;">${data.docker_available ? 'Docker' : 'Subprocess'}</div>
        <div class="metric-sub">${data.docker_available ? 'Container-isolated execution' : 'Restricted local fallback'}</div>
      </div>
    </div>
  `;

  let bodyHtml = '';
  if (cards.length === 0) {
    bodyHtml = `
      <div class="empty-state">
        <h3>Welcome to Crucible</h3>
        <p>Point Crucible at any GitHub repository, uploaded ZIP archive, or live API base URL — or load the bundled Demo Target project with planted defects across all 9 check packs.</p>
        <div class="row" style="justify-content:center;">
          <button class="btn btn-accent" id="empty-load-demo-btn" type="button">Load Demo Project &amp; Inspect</button>
          <button class="btn btn-primary" id="empty-add-project-btn" type="button">Add Your Own Project</button>
        </div>
      </div>
    `;
  } else {
    const projectCards = cards
      .map(({ project, summary }) => {
        const lastRun = summary.last_run;
        const oc = summary.open_counts || {};
        return `
          <div class="card stack-md" data-project-id="${esc(project.id)}">
            <div class="row-between">
              <div>
                <div style="font-size:16px;font-weight:700;">
                  <a href="#/projects/${esc(project.id)}" style="text-decoration:none;">${esc(project.name)}</a>
                </div>
                <div class="muted" style="font-size:12.5px;margin-top:2px;">
                  <span class="mono">${esc(project.source_type)}</span> · stack: <strong>${esc(project.detected_stack)}</strong>
                  ${project.source_ref ? ` · <span class="mono">${esc(project.source_ref)}</span>` : ''}
                </div>
              </div>
              <div>${lastRun ? verdictBadge(lastRun.verdict) : '<span class="badge badge-unverified">NO RUNS YET</span>'}</div>
            </div>

            <div class="row-between" style="background:var(--surface-subtle);padding:10px 12px;border-radius:var(--radius-sm);border:1px solid var(--border);">
              <div class="row" style="gap:6px;">
                <span class="badge badge-critical">CRIT ${esc(oc.critical || 0)}</span>
                <span class="badge badge-high">HIGH ${esc(oc.high || 0)}</span>
                <span class="badge badge-medium">MED ${esc(oc.medium || 0)}</span>
                <span class="badge badge-low">LOW ${esc(oc.low || 0)}</span>
                ${summary.regressions > 0 ? `<span class="badge badge-regression">REGR ${esc(summary.regressions)}</span>` : ''}
              </div>
              <div title="Issue count across recent runs">${renderSparkline(summary.trend)}</div>
            </div>

            <div class="row-between">
              <div class="muted" style="font-size:12px;">
                Last run: ${lastRun ? `<a href="#/runs/${esc(lastRun.id)}" style="text-decoration:underline;">${fmtTime(lastRun.started_at)}</a>` : 'Never'}
              </div>
              <div class="row">
                <button class="btn btn-sm" data-action="issues" data-id="${esc(project.id)}" type="button">Inbox (${esc(summary.open_total)})</button>
                <button class="btn btn-sm" data-action="settings" data-id="${esc(project.id)}" type="button">Settings</button>
                <button class="btn btn-sm btn-primary" data-action="run-all" data-id="${esc(project.id)}" type="button">▶ Run All Checks</button>
              </div>
            </div>
          </div>
        `;
      })
      .join('');
    bodyHtml = `<div class="grid-2">${projectCards}</div>`;
  }

  container.innerHTML = headerHtml + metricsHtml + bodyHtml;

  const handleLoadDemo = async (btn) => {
    btn.disabled = true;
    btn.textContent = 'Importing Demo...';
    try {
      const res = await api.loadDemoProject();
      setActiveProject(res.project.id);
      await refreshGlobalState();
      toast('Demo Target loaded with pristine baseline & expectations!', 'success');
      navigate(`#/run?project_id=${encodeURIComponent(res.project.id)}`);
    } catch (err) {
      toast(err.message, 'error');
      btn.disabled = false;
      btn.textContent = 'Load Demo Project';
    }
  };

  container.querySelector('#dash-load-demo-btn')?.addEventListener('click', (e) => handleLoadDemo(e.currentTarget));
  container.querySelector('#empty-load-demo-btn')?.addEventListener('click', (e) => handleLoadDemo(e.currentTarget));
  container.querySelector('#dash-add-project-btn')?.addEventListener('click', () => navigate('#/projects?add=1'));
  container.querySelector('#empty-add-project-btn')?.addEventListener('click', () => navigate('#/projects?add=1'));

  container.querySelectorAll('button[data-action]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const pid = btn.dataset.id;
      const action = btn.dataset.action;
      setActiveProject(pid);
      if (action === 'issues') {
        navigate('#/issues');
      } else if (action === 'settings') {
        navigate(`#/projects/${pid}`);
      } else if (action === 'run-all') {
        btn.disabled = true;
        btn.textContent = 'Starting...';
        try {
          const res = await api.startRun(pid, {});
          toast('Verification run launched', 'info');
          navigate(`#/run/${res.run.id}`);
        } catch (err) {
          toast(err.message, 'error');
          btn.disabled = false;
          btn.textContent = '▶ Run All Checks';
        }
      }
    });
  });
}
