/** Screen 9: Settings — workspace path, timeouts, Docker limits, coverage/mutation thresholds, AI-assist toggle. */
import { api } from '../api.js';
import { esc, toast } from '../utils.js';

export async function renderSettings(container, { refreshGlobalState }) {
  const s = await api.getSettings();

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">Settings</h1>
        <p class="page-subtitle">Configure Crucible's managed workspace, execution safety limits, Test Integrity thresholds, and optional AI Assist.</p>
      </div>
    </div>

    <div class="stack-lg">
      <div class="card stack-md">
        <div class="row-between">
          <h2 class="card-title" style="margin:0;">Execution Sandbox &amp; Workspace</h2>
          <span class="badge ${s.docker_available ? 'badge-pass' : 'badge-warn'}">${s.docker_available ? 'DOCKER AVAILABLE' : 'SUBPROCESS FALLBACK'}</span>
        </div>
        <div class="help-text">${esc(s.docker_message || '')}</div>
        <div class="grid-2">
          <div class="field">
            <label>Managed Workspace Directory</label>
            <input id="set-ws" class="input mono" value="${esc(s.workspace_dir || '')}" />
            <span class="help-text">Cloned repos, extracted ZIP builds, locked baselines, and run artifacts live here.</span>
          </div>
          <div class="field">
            <label>Default Command Timeout (seconds)</label>
            <input id="set-timeout" class="input" type="number" min="10" max="3600" value="${esc(s.default_timeout_sec || 600)}" />
            <span class="help-text">Hard per-command timeout (default: 600s / 10 minutes).</span>
          </div>
          <div class="field">
            <label>Docker CPU Limit</label>
            <input id="set-cpu" class="input mono" value="${esc(s.docker_cpu_limit || '1.5')}" />
          </div>
          <div class="field">
            <label>Docker Memory Limit</label>
            <input id="set-mem" class="input mono" value="${esc(s.docker_memory_limit || '1g')}" />
          </div>
        </div>
      </div>

      <div class="card stack-md">
        <h2 class="card-title" style="margin:0;">Test Integrity Thresholds</h2>
        <div class="grid-3">
          <div class="field">
            <label>Coverage Drop Threshold (%)</label>
            <input id="set-cov" class="input" type="number" step="0.5" min="0" max="100" value="${esc(s.coverage_drop_threshold_pct ?? 5)}" />
            <span class="help-text">Flag an issue if coverage drops beyond this percentage vs baseline.</span>
          </div>
          <div class="field">
            <label>Mutation Spot-Check Limit</label>
            <input id="set-mut-max" class="input" type="number" min="1" max="50" value="${esc(s.mutation_max_mutants ?? 8)}" />
            <span class="help-text">Maximum deliberate mutants applied per run for fast feedback.</span>
          </div>
          <div class="field">
            <label>Per-Mutant Timeout (seconds)</label>
            <input id="set-mut-to" class="input" type="number" min="5" max="120" value="${esc(s.mutation_timeout_sec ?? 20)}" />
          </div>
        </div>
      </div>

      <div class="card stack-md">
        <div class="row-between">
          <div>
            <h2 class="card-title" style="margin:0;">Optional AI Assist</h2>
            <p class="help-text" style="margin:3px 0 0;">Pass/fail verdicts are ALWAYS decided strictly by deterministic checks. AI Assist only provides optional plain-language coaching in Issue Detail.</p>
          </div>
          <label class="row" style="cursor:pointer;font-weight:600;">
            <input type="checkbox" id="set-ai-on" ${s.ai_assist_enabled ? 'checked' : ''} /> Enable AI Assist
          </label>
        </div>
      </div>

      <div class="row" style="justify-content:flex-end;">
        <button type="button" class="btn btn-primary" id="set-save-btn">Save Settings</button>
      </div>
    </div>
  `;

  container.querySelector('#set-save-btn')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      await api.updateSettings({
        workspace_dir: container.querySelector('#set-ws').value.trim(),
        default_timeout_sec: Number(container.querySelector('#set-timeout').value || 600),
        docker_cpu_limit: container.querySelector('#set-cpu').value.trim() || '1.5',
        docker_memory_limit: container.querySelector('#set-mem').value.trim() || '1g',
        coverage_drop_threshold_pct: Number(container.querySelector('#set-cov').value || 5),
        mutation_max_mutants: Number(container.querySelector('#set-mut-max').value || 8),
        mutation_timeout_sec: Number(container.querySelector('#set-mut-to').value || 20),
        ai_assist_enabled: container.querySelector('#set-ai-on').checked,
      });
      await refreshGlobalState();
      toast('Settings saved.', 'success');
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      btn.disabled = false;
    }
  });
}
