/** Screen 3: New Run launcher & Live Run streaming progress view. */
import { api } from '../api.js';
import { setActiveProject } from '../app.js';
import { esc, fmtDuration, packStatusBadge, toast, verdictBadge } from '../utils.js';

export async function renderLiveRun(container, runId, { state, navigate, refreshGlobalState, query }) {
  if (runId) {
    return renderActiveRunStream(container, runId, { state, navigate, refreshGlobalState });
  }

  const projects = state.projects || [];
  if (projects.length === 0) {
    container.innerHTML = `
      <div class="empty-state">
        <h3>Add a project before launching a run</h3>
        <p>Import a GitHub repo, ZIP archive, API URL, or load the bundled Demo Target first.</p>
        <button class="btn btn-accent" id="nr-go-projects" type="button">Go to Projects</button>
      </div>
    `;
    container.querySelector('#nr-go-projects')?.addEventListener('click', () => navigate('#/projects'));
    return null;
  }

  const selectedPid = query?.get('project_id') || state.activeProjectId || projects[0].id;
  setActiveProject(selectedPid);
  const project = projects.find((p) => p.id === selectedPid) || projects[0];
  const allPacks = state.meta?.packs || [];
  const enabled = new Set(project.enabled_packs || allPacks.map((p) => p.id));

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Launch Verification Run</h1>
        <p class="page-subtitle">Pick the deterministic check packs to run and watch live progress with streaming logs.</p>
      </div>
    </div>

    <div class="card stack-md">
      <div class="grid-2">
        <div class="field">
          <label for="nr-project">Target Project</label>
          <select id="nr-project" class="input">
            ${projects.map((p) => `<option value="${esc(p.id)}" ${p.id === project.id ? 'selected' : ''}>${esc(p.name)} (${esc(p.detected_stack)})</option>`).join('')}
          </select>
        </div>
        <div class="field">
          <label>Test Integrity Options</label>
          <div class="row" style="padding-top:6px;">
            <label class="row" style="gap:6px;cursor:pointer;"><input type="checkbox" id="opt-pristine" checked /> Run pristine baseline tests</label>
            <label class="row" style="gap:6px;cursor:pointer;"><input type="checkbox" id="opt-mutants" checked /> Run mutation spot-checks</label>
          </div>
        </div>
      </div>

      <div class="row-between">
        <strong>Check Packs</strong>
        <div class="row">
          <button type="button" class="btn btn-sm" id="nr-select-all">Select All</button>
          <button type="button" class="btn btn-sm" id="nr-select-none">Clear</button>
        </div>
      </div>

      <div class="grid-3">
        ${allPacks
          .map(
            (pk) => `
          <label class="pack-card ${enabled.has(pk.id) ? 'selected' : ''}" style="cursor:pointer;">
            <div class="row-between">
              <strong>${esc(pk.name)}</strong>
              <input type="checkbox" class="nr-pack-cb" value="${esc(pk.id)}" ${enabled.has(pk.id) ? 'checked' : ''} />
            </div>
            <span class="help-text">${esc(pk.description)}</span>
          </label>`
          )
          .join('')}
      </div>

      <div class="row-between" style="padding-top:6px;">
        <span class="help-text">Source files are never modified — all execution happens in an isolated sandbox or scratch copy.</span>
        <button type="button" class="btn btn-accent" id="nr-launch-btn">▶ Launch Verification Run</button>
      </div>
    </div>
  `;

  container.querySelector('#nr-project')?.addEventListener('change', (e) => {
    setActiveProject(e.target.value);
    navigate(`#/run?project_id=${encodeURIComponent(e.target.value)}`);
  });

  const syncCards = () => {
    container.querySelectorAll('.nr-pack-cb').forEach((cb) => {
      cb.closest('.pack-card').classList.toggle('selected', cb.checked);
    });
  };
  container.querySelectorAll('.nr-pack-cb').forEach((cb) => cb.addEventListener('change', syncCards));
  container.querySelector('#nr-select-all')?.addEventListener('click', () => {
    container.querySelectorAll('.nr-pack-cb').forEach((cb) => (cb.checked = true));
    syncCards();
  });
  container.querySelector('#nr-select-none')?.addEventListener('click', () => {
    container.querySelectorAll('.nr-pack-cb').forEach((cb) => (cb.checked = false));
    syncCards();
  });

  container.querySelector('#nr-launch-btn')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    const pid = container.querySelector('#nr-project').value;
    const selectedPacks = [...container.querySelectorAll('.nr-pack-cb:checked')].map((c) => c.value);
    if (selectedPacks.length === 0) {
      toast('Select at least one check pack.', 'error');
      return;
    }
    btn.disabled = true;
    btn.textContent = 'Launching...';
    try {
      const res = await api.startRun(pid, {
        selected_packs: selectedPacks,
        options: {
          run_pristine_baseline: container.querySelector('#opt-pristine').checked,
          run_mutation_checks: container.querySelector('#opt-mutants').checked,
        },
      });
      navigate(`#/run/${res.run.id}`);
    } catch (err) {
      toast(err.message, 'error');
      btn.disabled = false;
      btn.textContent = '▶ Launch Verification Run';
    }
  });

  return null;
}

async function renderActiveRunStream(container, runId, { state, navigate, refreshGlobalState }) {
  const detail = await api.getRun(runId);
  let run = detail.run;
  const project = detail.project;
  const packMetaMap = Object.fromEntries((state.meta?.packs || []).map((p) => [p.id, p]));
  let selectedLogPack = run.selected_packs?.[0] || Object.keys(run.pack_results || {})[0] || '';

  const logsByPack = {};
  for (const [pid, pr] of Object.entries(run.pack_results || {})) {
    logsByPack[pid] = [...(pr.logs || [])];
  }

  const draw = () => {
    const prMap = run.pack_results || {};
    const ordered = run.selected_packs || Object.keys(prMap);
    const activeLogs = logsByPack[selectedLogPack] || [];
    const done = run.status === 'completed' || run.status === 'failed';

    container.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">Live Run — ${esc(project?.name || run.project_id)}</h1>
          <p class="page-subtitle">Run <code class="mono">${esc(run.id)}</code> · Sandbox: <strong>${esc(run.sandbox_mode)}</strong> · Status: <strong>${esc(run.status.toUpperCase())}</strong></p>
        </div>
        <div class="header-actions">
          ${done ? verdictBadge(run.verdict) : '<span class="badge badge-running">RUNNING LIVE</span>'}
          <a href="#/runs/${esc(run.id)}" class="btn ${done ? 'btn-primary' : ''}">Open Full Run Detail →</a>
        </div>
      </div>

      <div class="grid-2" style="align-items:start;">
        <div class="card stack-sm">
          <div class="card-header" style="margin-bottom:6px;">
            <h2 class="card-title">Pack Progress</h2>
            <span class="muted" style="font-size:12px;">Click a pack to view its log stream</span>
          </div>
          ${ordered
            .map((pid) => {
              const pr = prMap[pid] || { status: 'queued', summary: 'Queued', duration_ms: 0, issue_count: 0 };
              const meta = packMetaMap[pid] || { name: pid };
              const isSel = pid === selectedLogPack;
              return `
                <div class="pack-card ${isSel ? 'selected' : ''}" data-select-pack="${esc(pid)}" style="cursor:pointer;">
                  <div class="row-between">
                    <strong>${esc(meta.name)}</strong>
                    <div class="row" style="gap:6px;">
                      ${pr.issue_count > 0 ? `<span class="badge badge-fail">${esc(pr.issue_count)} issue${pr.issue_count === 1 ? '' : 's'}</span>` : ''}
                      ${packStatusBadge(pr.status)}
                    </div>
                  </div>
                  <div class="row-between muted" style="font-size:12px;">
                    <span>${esc(pr.summary || '')}</span>
                    <span class="mono">${fmtDuration(pr.duration_ms)}</span>
                  </div>
                </div>
              `;
            })
            .join('')}
        </div>

        <div class="card stack-sm">
          <div class="card-header" style="margin-bottom:6px;">
            <h2 class="card-title">Log Stream: ${esc((packMetaMap[selectedLogPack] || {}).name || selectedLogPack)}</h2>
            ${done ? `<a class="btn btn-sm" href="/api/runs/${esc(run.id)}/report.md" download>Export Markdown</a>` : ''}
          </div>
          <div class="log-box" id="live-log-box">${esc(activeLogs.join('\n') || 'Waiting for output...')}</div>
        </div>
      </div>
    `;

    const logBox = container.querySelector('#live-log-box');
    if (logBox) logBox.scrollTop = logBox.scrollHeight;

    container.querySelectorAll('[data-select-pack]').forEach((el) => {
      el.addEventListener('click', () => {
        selectedLogPack = el.dataset.selectPack;
        draw();
      });
    });
  };

  draw();

  if (run.status === 'completed' || run.status === 'failed') {
    await refreshGlobalState();
    return null;
  }

  // Subscribe to SSE live updates
  const es = new EventSource(`/api/runs/${encodeURIComponent(runId)}/stream`);
  es.onmessage = async (event) => {
    try {
      const ev = JSON.parse(event.data);
      if (ev.type === 'snapshot' && ev.run) {
        run = ev.run;
        for (const [pid, pr] of Object.entries(run.pack_results || {})) {
          logsByPack[pid] = [...(pr.logs || [])];
        }
        draw();
      } else if (ev.type === 'pack_status') {
        if (!run.pack_results[ev.pack_id]) run.pack_results[ev.pack_id] = {};
        run.pack_results[ev.pack_id].status = ev.status;
        if (ev.summary !== undefined) run.pack_results[ev.pack_id].summary = ev.summary;
        if (ev.duration_ms !== undefined) run.pack_results[ev.pack_id].duration_ms = ev.duration_ms;
        if (ev.issue_count !== undefined) run.pack_results[ev.pack_id].issue_count = ev.issue_count;
        if (ev.status === 'running') selectedLogPack = ev.pack_id;
        draw();
      } else if (ev.type === 'pack_log') {
        logsByPack[ev.pack_id] = logsByPack[ev.pack_id] || [];
        logsByPack[ev.pack_id].push(ev.line);
        if (ev.pack_id === selectedLogPack) {
          const box = container.querySelector('#live-log-box');
          if (box) {
            box.textContent = logsByPack[ev.pack_id].join('\n');
            box.scrollTop = box.scrollHeight;
          }
        }
      } else if (ev.type === 'run_complete') {
        es.close();
        const fresh = await api.getRun(runId);
        run = fresh.run;
        for (const [pid, pr] of Object.entries(run.pack_results || {})) {
          logsByPack[pid] = [...(pr.logs || [])];
        }
        await refreshGlobalState();
        draw();
        toast(`Run finished — verdict: ${run.verdict}`, run.verdict === 'PASS' ? 'success' : 'error');
      }
    } catch {}
  };

  return () => {
    try {
      es.close();
    } catch {}
  };
}
