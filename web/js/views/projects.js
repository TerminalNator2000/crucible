/** Screen 2: Projects list, Add Project (GitHub URL / ZIP drag-and-drop / API Base URL), and Per-Project Settings + Baseline Manager. */
import { api } from '../api.js';
import { setActiveProject } from '../app.js';
import { esc, fmtTime, openModal, toast } from '../utils.js';

function openAddProjectModal({ navigate, refreshGlobalState }) {
  let selectedSource = 'github';
  let zipBase64 = '';
  let zipFileName = '';

  const bodyHtml = `
    <div class="stack-md">
      <div class="tabs" id="add-proj-tabs" style="margin-bottom:4px;">
        <button type="button" class="tab-btn active" data-src="github">GitHub Repo URL</button>
        <button type="button" class="tab-btn" data-src="zip">ZIP Upload</button>
        <button type="button" class="tab-btn" data-src="api">API Base URL</button>
      </div>

      <div class="field">
        <label for="add-proj-name">Project Name</label>
        <input id="add-proj-name" class="input" placeholder="e.g. Payments API or Contractor Build" required />
      </div>

      <div id="src-panel-github" class="stack-sm">
        <div class="field">
          <label for="add-proj-gh">GitHub Repository URL</label>
          <input id="add-proj-gh" class="input mono" placeholder="https://github.com/owner/repo" />
          <span class="help-text">Cloned into a managed read-only workspace folder (falls back to archive download if git is unavailable).</span>
        </div>
      </div>

      <div id="src-panel-zip" class="stack-sm hidden">
        <div class="dropzone" id="zip-dropzone">
          <div style="font-weight:600;margin-bottom:4px;">Drag &amp; drop a .zip archive here, or click to choose</div>
          <div class="muted" id="zip-drop-status" style="font-size:12.5px;">Extracted safely into Crucible's managed workspace</div>
          <input type="file" id="zip-file-input" accept=".zip" class="hidden" />
        </div>
      </div>

      <div id="src-panel-api" class="stack-sm hidden">
        <div class="field">
          <label for="add-proj-api">API Base URL</label>
          <input id="add-proj-api" class="input mono" placeholder="http://127.0.0.1:8000" />
          <span class="help-text">Validate outputs of a running HTTP service without attaching source code.</span>
        </div>
      </div>

      <div class="field" id="optional-api-row">
        <label for="add-proj-opt-api">Optional API Base URL (for code projects exposing an HTTP API)</label>
        <input id="add-proj-opt-api" class="input mono" placeholder="http://127.0.0.1:8080 (optional)" />
      </div>
    </div>
  `;

  const footerHtml = `
    <button type="button" class="btn" id="modal-cancel-btn">Cancel</button>
    <button type="button" class="btn btn-accent" id="modal-create-btn">Create Project</button>
  `;

  openModal({
    title: 'Add Project to Crucible',
    bodyHtml,
    footerHtml,
    onMount(root, close) {
      const switchTab = (src) => {
        selectedSource = src;
        root.querySelectorAll('#add-proj-tabs .tab-btn').forEach((b) => b.classList.toggle('active', b.dataset.src === src));
        root.querySelector('#src-panel-github').classList.toggle('hidden', src !== 'github');
        root.querySelector('#src-panel-zip').classList.toggle('hidden', src !== 'zip');
        root.querySelector('#src-panel-api').classList.toggle('hidden', src !== 'api');
        root.querySelector('#optional-api-row').classList.toggle('hidden', src === 'api');
      };

      root.querySelectorAll('#add-proj-tabs .tab-btn').forEach((b) =>
        b.addEventListener('click', () => switchTab(b.dataset.src))
      );

      const dz = root.querySelector('#zip-dropzone');
      const fileInput = root.querySelector('#zip-file-input');
      const statusEl = root.querySelector('#zip-drop-status');

      const handleFile = (file) => {
        if (!file) return;
        zipFileName = file.name;
        statusEl.textContent = `Reading ${file.name} (${(file.size / 1024).toFixed(1)} KB)...`;
        const reader = new FileReader();
        reader.onload = () => {
          const dataUrl = String(reader.result || '');
          zipBase64 = dataUrl.includes(',') ? dataUrl.split(',')[1] : dataUrl;
          statusEl.textContent = `Ready: ${file.name} (${(file.size / 1024).toFixed(1)} KB)`;
          const nameInput = root.querySelector('#add-proj-name');
          if (!nameInput.value.trim()) {
            nameInput.value = file.name.replace(/\.zip$/i, '');
          }
        };
        reader.readAsDataURL(file);
      };

      dz.addEventListener('click', () => fileInput.click());
      fileInput.addEventListener('change', (e) => handleFile(e.target.files[0]));
      dz.addEventListener('dragover', (e) => {
        e.preventDefault();
        dz.classList.add('dragover');
      });
      dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
      dz.addEventListener('drop', (e) => {
        e.preventDefault();
        dz.classList.remove('dragover');
        if (e.dataTransfer.files[0]) handleFile(e.dataTransfer.files[0]);
      });

      root.querySelector('#modal-cancel-btn').addEventListener('click', close);
      root.querySelector('#modal-create-btn').addEventListener('click', async (e) => {
        const btn = e.currentTarget;
        const name = root.querySelector('#add-proj-name').value.trim();
        if (!name) {
          toast('Please enter a project name.', 'error');
          return;
        }
        const payload = { name, source_type: selectedSource };
        if (selectedSource === 'github') {
          payload.source_ref = root.querySelector('#add-proj-gh').value.trim();
          payload.api_base_url = root.querySelector('#add-proj-opt-api').value.trim();
        } else if (selectedSource === 'zip') {
          if (!zipBase64) {
            toast('Please select or drop a .zip file first.', 'error');
            return;
          }
          payload.source_ref = zipFileName;
          payload.zip_base64 = zipBase64;
          payload.api_base_url = root.querySelector('#add-proj-opt-api').value.trim();
        } else {
          payload.api_base_url = root.querySelector('#add-proj-api').value.trim();
          payload.source_ref = payload.api_base_url;
        }

        btn.disabled = true;
        btn.textContent = 'Importing...';
        try {
          const res = await api.createProject(payload);
          setActiveProject(res.project.id);
          await refreshGlobalState();
          close();
          toast(`Project "${res.project.name}" added (stack: ${res.project.detected_stack}).`, 'success');
          navigate(`#/projects/${res.project.id}`);
        } catch (err) {
          toast(err.message, 'error');
          btn.disabled = false;
          btn.textContent = 'Create Project';
        }
      });
    },
  });
}

export async function renderProjects(container, { state, navigate, refreshGlobalState }) {
  const res = await api.listProjects();
  const projects = res.projects || [];

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Projects</h1>
        <p class="page-subtitle">Import via GitHub URL, ZIP upload, or API Base URL. Configure commands, check packs, and test baselines.</p>
      </div>
      <div class="header-actions">
        <button class="btn" id="proj-load-demo-btn" type="button">Load Demo Project</button>
        <button class="btn btn-accent" id="proj-add-btn" type="button">+ Add Project</button>
      </div>
    </div>

    ${
      projects.length === 0
        ? `
      <div class="empty-state">
        <h3>No projects configured yet</h3>
        <p>Import a GitHub repository, upload a ZIP build, register a live API base URL, or load the bundled Demo Target to see every check pack in action.</p>
        <div class="row" style="justify-content:center;">
          <button class="btn btn-accent" id="proj-empty-add" type="button">+ Add Project</button>
          <button class="btn" id="proj-empty-demo" type="button">Load Demo Project</button>
        </div>
      </div>`
        : `
      <div class="card" style="padding:0;overflow:hidden;">
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Project</th>
                <th>Source</th>
                <th>Detected Stack</th>
                <th>Enabled Packs</th>
                <th>Last Run</th>
                <th style="text-align:right;">Actions</th>
              </tr>
            </thead>
            <tbody>
              ${projects
                .map(
                  (p) => `
                <tr>
                  <td>
                    <a href="#/projects/${esc(p.id)}" style="font-weight:700;">${esc(p.name)}</a>
                    <div class="muted mono" style="font-size:11.5px;">${esc(p.source_ref || p.api_base_url || '')}</div>
                  </td>
                  <td><span class="badge badge-info">${esc(p.source_type.toUpperCase())}</span></td>
                  <td><code class="mono">${esc(p.detected_stack)}</code></td>
                  <td>${esc((p.enabled_packs || []).length)} / 9 packs</td>
                  <td>${fmtTime(p.last_run_at)}</td>
                  <td style="text-align:right;">
                    <div class="row" style="justify-content:flex-end;">
                      <button class="btn btn-sm" data-configure="${esc(p.id)}" type="button">Configure</button>
                      <button class="btn btn-sm btn-primary" data-run="${esc(p.id)}" type="button">▶ Run</button>
                      <button class="btn btn-sm" data-delete="${esc(p.id)}" style="color:var(--fail);" type="button">Delete</button>
                    </div>
                  </td>
                </tr>`
                )
                .join('')}
            </tbody>
          </table>
        </div>
      </div>`
    }
  `;

  const onDemo = async (btn) => {
    btn.disabled = true;
    btn.textContent = 'Importing Demo...';
    try {
      const r = await api.loadDemoProject();
      setActiveProject(r.project.id);
      await refreshGlobalState();
      toast('Demo Target imported!', 'success');
      navigate(`#/projects/${r.project.id}`);
    } catch (err) {
      toast(err.message, 'error');
      btn.disabled = false;
      btn.textContent = 'Load Demo Project';
    }
  };

  container.querySelector('#proj-add-btn')?.addEventListener('click', () => openAddProjectModal({ navigate, refreshGlobalState }));
  container.querySelector('#proj-empty-add')?.addEventListener('click', () => openAddProjectModal({ navigate, refreshGlobalState }));
  container.querySelector('#proj-load-demo-btn')?.addEventListener('click', (e) => onDemo(e.currentTarget));
  container.querySelector('#proj-empty-demo')?.addEventListener('click', (e) => onDemo(e.currentTarget));

  container.querySelectorAll('button[data-configure]').forEach((b) =>
    b.addEventListener('click', () => {
      setActiveProject(b.dataset.configure);
      navigate(`#/projects/${b.dataset.configure}`);
    })
  );
  container.querySelectorAll('button[data-run]').forEach((b) =>
    b.addEventListener('click', () => {
      setActiveProject(b.dataset.run);
      navigate(`#/run?project_id=${encodeURIComponent(b.dataset.run)}`);
    })
  );
  container.querySelectorAll('button[data-delete]').forEach((b) =>
    b.addEventListener('click', async () => {
      if (!confirm('Delete this project and all its runs, issues, and expectations?')) return;
      try {
        await api.deleteProject(b.dataset.delete);
        await refreshGlobalState();
        toast('Project deleted.', 'info');
        renderProjects(container, { state, navigate, refreshGlobalState });
      } catch (err) {
        toast(err.message, 'error');
      }
    })
  );

  if (window.location.hash.includes('add=1')) {
    openAddProjectModal({ navigate, refreshGlobalState });
  }
}

export async function renderProjectSettings(container, projectId, { state, navigate, refreshGlobalState }) {
  const data = await api.getProject(projectId);
  const proj = data.project;
  const baseline = data.active_baseline;
  const baselines = data.baselines || [];
  const allPacks = state.meta?.packs || [];
  setActiveProject(proj.id);

  const cmds = proj.commands || {};
  const enabled = new Set(proj.enabled_packs || []);

  container.innerHTML = `
    <div class="page-header">
      <div>
        <div class="muted" style="font-size:12px;"><a href="#/projects">← All Projects</a></div>
        <h1 class="page-title">${esc(proj.name)}</h1>
        <p class="page-subtitle">Source: <span class="mono">${esc(proj.source_type)}</span> · Stack: <strong>${esc(proj.detected_stack)}</strong> · Workspace: <span class="mono">${esc(proj.workspace_path || 'API-only')}</span></p>
      </div>
      <div class="header-actions">
        <a href="#/expectations" class="btn">Manage Expectations</a>
        <a href="#/run?project_id=${esc(proj.id)}" class="btn btn-accent">▶ Configure &amp; Run</a>
      </div>
    </div>

    <div class="stack-lg">
      <div class="card stack-md">
        <div class="card-header" style="margin-bottom:0;">
          <h2 class="card-title">Build, Test, Static &amp; Service Commands</h2>
          <span class="badge badge-info">Stack: ${esc(proj.detected_stack)}</span>
        </div>
        <div class="grid-2">
          <div class="field">
            <label>Project Name</label>
            <input id="ps-name" class="input" value="${esc(proj.name)}" />
          </div>
          <div class="field">
            <label>Detected Stack</label>
            <select id="ps-stack" class="input">
              <option value="python" ${proj.detected_stack === 'python' ? 'selected' : ''}>python</option>
              <option value="node" ${proj.detected_stack === 'node' ? 'selected' : ''}>node</option>
              <option value="unknown" ${proj.detected_stack === 'unknown' ? 'selected' : ''}>unknown</option>
            </select>
          </div>
          <div class="field">
            <label>Install Command</label>
            <input id="ps-install" class="input mono" value="${esc(cmds.install || '')}" placeholder="e.g. npm ci or pip install -r requirements.txt" />
          </div>
          <div class="field">
            <label>Build Command</label>
            <input id="ps-build" class="input mono" value="${esc(cmds.build || '')}" placeholder="e.g. npm run build or python -m compileall ." />
          </div>
          <div class="field">
            <label>Test Command</label>
            <input id="ps-test" class="input mono" value="${esc(cmds.test || '')}" placeholder="e.g. python -m unittest discover -s tests -v" />
          </div>
          <div class="field">
            <label>Linter Command</label>
            <input id="ps-lint" class="input mono" value="${esc(cmds.lint || '')}" placeholder="e.g. ruff check . or npm run lint (blank uses built-in Python AST)" />
          </div>
          <div class="field">
            <label>Type Checker Command</label>
            <input id="ps-typecheck" class="input mono" value="${esc(cmds.typecheck || '')}" placeholder="e.g. mypy . or npx tsc --noEmit" />
          </div>
          <div class="field">
            <label>API Base URL</label>
            <input id="ps-api-url" class="input mono" value="${esc(proj.api_base_url || '')}" placeholder="http://127.0.0.1:8787" />
          </div>
          <div class="field">
            <label>Optional Ephemeral API Start Command</label>
            <input id="ps-api-start" class="input mono" value="${esc(proj.api_start_cmd || '')}" placeholder="e.g. python -m app.server --port {PORT}" />
            <span class="help-text">If set, Crucible starts the service in a scratch copy during API/Golden/Rule runs and tears it down automatically.</span>
          </div>
          <div class="field">
            <label>CLI Output Capture Targets (JSON array of {name, command})</label>
            <textarea id="ps-cli-targets" class="input mono" rows="2">${esc(JSON.stringify(proj.cli_targets || []))}</textarea>
          </div>
        </div>
      </div>

      <div class="card stack-md">
        <h2 class="card-title" style="margin:0;">Enabled Check Packs</h2>
        <div class="grid-3">
          ${allPacks
            .map(
              (pk) => `
            <label class="pack-card ${enabled.has(pk.id) ? 'selected' : ''}" style="cursor:pointer;">
              <div class="row-between">
                <strong>${esc(pk.name)}</strong>
                <input type="checkbox" class="ps-pack-cb" value="${esc(pk.id)}" ${enabled.has(pk.id) ? 'checked' : ''} />
              </div>
              <span class="help-text">${esc(pk.description)}</span>
            </label>`
            )
            .join('')}
        </div>
        <div class="row" style="justify-content:flex-end;">
          <button class="btn btn-primary" id="ps-save-btn" type="button">Save Project Settings</button>
        </div>
      </div>

      <div class="card stack-md">
        <div class="row-between">
          <div>
            <h2 class="card-title" style="margin:0;">Test Integrity Baseline Lock</h2>
            <p class="help-text" style="margin:3px 0 0;">Test files, fixtures, snapshots, and runner configs are fingerprinted. Updating a baseline requires explicit approval.</p>
          </div>
          ${
            proj.workspace_path
              ? `<button class="btn btn-accent" id="ps-update-baseline-btn" type="button">Lock / Update Test Baseline</button>`
              : ''
          }
        </div>
        ${
          baseline
            ? `
          <div class="row">
            <span class="badge badge-pass">ACTIVE: ${esc(baseline.id)}</span>
            <span class="muted">Locked ${fmtTime(baseline.set_at)}</span>
            <span class="muted">· ${Object.keys(baseline.hashes || {}).length} file(s) fingerprinted</span>
            ${baseline.coverage?.line_pct != null ? `<span class="badge badge-info">Baseline coverage: ${esc(baseline.coverage.line_pct)}%</span>` : ''}
          </div>
          <div class="help-text">Note: ${esc(baseline.note || '—')}</div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Fingerprinted File</th><th>SHA-256</th></tr></thead>
              <tbody>
                ${Object.entries(baseline.hashes || {})
                  .map(([f, h]) => `<tr><td class="mono">${esc(f)}</td><td class="mono muted">${esc(h.slice(0, 24))}…</td></tr>`)
                  .join('')}
              </tbody>
            </table>
          </div>
          ${
            baselines.length > 1
              ? `<details><summary style="cursor:pointer;font-weight:600;">Baseline audit history (${baselines.length} entries)</summary>
                 <ul style="margin:8px 0 0;padding-left:18px;font-size:12.5px;">
                   ${baselines.map((b) => `<li><code>${esc(b.id)}</code> — ${fmtTime(b.set_at)} — ${esc(b.note)}</li>`).join('')}
                 </ul></details>`
              : ''
          }`
            : `<div class="muted">No test baseline locked yet. Click "Lock / Update Test Baseline" to fingerprint current tests.</div>`
        }
      </div>
    </div>
  `;

  container.querySelectorAll('.ps-pack-cb').forEach((cb) => {
    cb.addEventListener('change', () => {
      cb.closest('.pack-card').classList.toggle('selected', cb.checked);
    });
  });

  container.querySelector('#ps-save-btn')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    let cliTargets = [];
    try {
      cliTargets = JSON.parse(container.querySelector('#ps-cli-targets').value || '[]');
    } catch {
      toast('CLI Output Capture Targets must be valid JSON.', 'error');
      return;
    }
    const selectedPacks = [...container.querySelectorAll('.ps-pack-cb:checked')].map((c) => c.value);
    btn.disabled = true;
    try {
      await api.updateProject(proj.id, {
        name: container.querySelector('#ps-name').value.trim(),
        detected_stack: container.querySelector('#ps-stack').value,
        commands: {
          install: container.querySelector('#ps-install').value.trim(),
          build: container.querySelector('#ps-build').value.trim(),
          test: container.querySelector('#ps-test').value.trim(),
          lint: container.querySelector('#ps-lint').value.trim(),
          typecheck: container.querySelector('#ps-typecheck').value.trim(),
        },
        api_base_url: container.querySelector('#ps-api-url').value.trim(),
        api_start_cmd: container.querySelector('#ps-api-start').value.trim(),
        cli_targets: cliTargets,
        enabled_packs: selectedPacks,
      });
      await refreshGlobalState();
      toast('Project settings saved.', 'success');
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      btn.disabled = false;
    }
  });

  container.querySelector('#ps-update-baseline-btn')?.addEventListener('click', () => {
    openModal({
      title: 'Explicitly Update Test Baseline',
      bodyHtml: `
        <div class="stack-sm">
          <p style="margin:0;">Updating the locked test baseline accepts the <strong>current</strong> test files, fixtures, snapshots, and configs as the new pristine reference.</p>
          <div class="field">
            <label for="bl-note">Reason / Approval Note</label>
            <input id="bl-note" class="input" placeholder="e.g. Approved intentional spec change in PR #42" />
          </div>
        </div>
      `,
      footerHtml: `
        <button type="button" class="btn" id="bl-cancel">Cancel</button>
        <button type="button" class="btn btn-accent" id="bl-confirm">Approve &amp; Lock New Baseline</button>
      `,
      onMount(root, close) {
        root.querySelector('#bl-cancel').addEventListener('click', close);
        root.querySelector('#bl-confirm').addEventListener('click', async (e) => {
          const btn = e.currentTarget;
          btn.disabled = true;
          btn.textContent = 'Locking...';
          try {
            const note = root.querySelector('#bl-note').value.trim() || 'Explicitly approved by user';
            await api.updateBaseline(proj.id, note);
            close();
            toast('New test baseline locked.', 'success');
            renderProjectSettings(container, proj.id, { state, navigate, refreshGlobalState });
          } catch (err) {
            toast(err.message, 'error');
            btn.disabled = false;
            btn.textContent = 'Approve & Lock New Baseline';
          }
        });
      },
    });
  });
}
