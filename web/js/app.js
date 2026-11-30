/** Main SPA router and shared application state for Crucible. */
import { api } from './api.js';
import { esc, toast } from './utils.js';
import { renderDashboard } from './views/dashboard.js';
import { renderProjects, renderProjectSettings } from './views/projects.js';
import { renderLiveRun } from './views/live_run.js';
import { renderRunDetail } from './views/run_detail.js';
import { renderIssueInbox } from './views/issue_inbox.js';
import { renderIssueDetail } from './views/issue_detail.js';
import { renderExpectations } from './views/expectations.js';
import { renderHistoryCompare } from './views/history_compare.js';
import { renderSettings } from './views/settings.js';

export const state = {
  meta: null,
  projects: [],
  activeProjectId: localStorage.getItem('crucible_active_project') || '',
  activeCleanup: null,
};

export function setActiveProject(projectId) {
  state.activeProjectId = projectId || '';
  localStorage.setItem('crucible_active_project', state.activeProjectId);
  const sel = document.getElementById('global-project-select');
  if (sel && sel.value !== state.activeProjectId) {
    sel.value = state.activeProjectId;
  }
}

export function navigate(hashPath) {
  if (window.location.hash === hashPath) {
    renderRoute();
  } else {
    window.location.hash = hashPath;
  }
}

export async function refreshGlobalState() {
  const [meta, projRes, dashRes] = await Promise.all([
    api.getMeta(),
    api.listProjects(),
    api.getDashboard(),
  ]);
  state.meta = meta;
  state.projects = projRes.projects || [];

  // Keep activeProjectId valid
  if (state.activeProjectId && !state.projects.some((p) => p.id === state.activeProjectId)) {
    state.activeProjectId = state.projects[0]?.id || '';
    localStorage.setItem('crucible_active_project', state.activeProjectId);
  }

  // Populate sidebar project dropdown
  const sel = document.getElementById('global-project-select');
  if (sel) {
    sel.innerHTML =
      `<option value="">All Projects</option>` +
      state.projects
        .map((p) => `<option value="${esc(p.id)}" ${p.id === state.activeProjectId ? 'selected' : ''}>${esc(p.name)}</option>`)
        .join('');
  }

  // Update open issue count badge
  const badge = document.getElementById('nav-open-issues-badge');
  if (badge) {
    const openTotal = dashRes.totals?.open_total || 0;
    badge.textContent = String(openTotal);
    badge.classList.toggle('hidden', openTotal === 0);
  }

  // Sandbox indicator & warning banner
  const pill = document.getElementById('sidebar-sandbox-pill');
  const pillText = document.getElementById('sidebar-sandbox-text');
  const banner = document.getElementById('sandbox-warning-bar');
  const bannerText = document.getElementById('sandbox-warning-text');

  if (meta.docker_available) {
    pill?.classList.add('docker');
    if (pillText) pillText.textContent = 'Docker Sandbox Active';
    banner?.classList.add('hidden');
  } else {
    pill?.classList.remove('docker');
    if (pillText) pillText.textContent = 'Subprocess Sandbox';
    if (bannerText) bannerText.textContent = meta.docker_message || 'Docker not available; commands execute in a restricted local subprocess.';
    if (!sessionStorage.getItem('crucible_banner_dismissed')) {
      banner?.classList.remove('hidden');
    }
  }
}

function updateActiveNav(routeKey) {
  document.querySelectorAll('#sidebar-nav .nav-item').forEach((el) => {
    el.classList.toggle('active', el.dataset.route === routeKey);
  });
}

export async function renderRoute() {
  if (typeof state.activeCleanup === 'function') {
    try {
      state.activeCleanup();
    } catch {}
    state.activeCleanup = null;
  }

  const main = document.getElementById('app-main');
  const hash = (window.location.hash || '#/dashboard').replace(/^#/, '');
  const [pathPart, queryPart] = hash.split('?');
  const segments = pathPart.split('/').filter(Boolean);
  const query = new URLSearchParams(queryPart || '');

  main.innerHTML = `<div class="card muted">Loading...</div>`;

  try {
    if (!state.meta) {
      await refreshGlobalState();
    }

    const root = segments[0] || 'dashboard';
    if (root === 'dashboard') {
      updateActiveNav('dashboard');
      await renderDashboard(main, { state, navigate, refreshGlobalState });
    } else if (root === 'projects' && segments[1]) {
      updateActiveNav('projects');
      await renderProjectSettings(main, segments[1], { state, navigate, refreshGlobalState });
    } else if (root === 'projects') {
      updateActiveNav('projects');
      await renderProjects(main, { state, navigate, refreshGlobalState });
    } else if (root === 'run') {
      updateActiveNav('run');
      const cleanup = await renderLiveRun(main, segments[1] || null, { state, navigate, refreshGlobalState, query });
      state.activeCleanup = cleanup || null;
    } else if (root === 'runs' && segments[1]) {
      updateActiveNav('history');
      await renderRunDetail(main, segments[1], { state, navigate, refreshGlobalState });
    } else if (root === 'issues' && segments[1]) {
      updateActiveNav('issues');
      await renderIssueDetail(main, segments[1], { state, navigate, refreshGlobalState });
    } else if (root === 'issues') {
      updateActiveNav('issues');
      await renderIssueInbox(main, { state, navigate, refreshGlobalState, query });
    } else if (root === 'expectations') {
      updateActiveNav('expectations');
      await renderExpectations(main, { state, navigate, refreshGlobalState, query });
    } else if (root === 'history') {
      updateActiveNav('history');
      await renderHistoryCompare(main, { state, navigate, refreshGlobalState, query });
    } else if (root === 'settings') {
      updateActiveNav('settings');
      await renderSettings(main, { state, navigate, refreshGlobalState });
    } else {
      navigate('#/dashboard');
    }
  } catch (err) {
    console.error(err);
    toast(err.message || 'Failed to render view', 'error');
    main.innerHTML = `
      <div class="card">
        <h3 style="margin-top:0;color:var(--fail);">Unable to load view</h3>
        <p class="muted">${esc(err.message || String(err))}</p>
        <button class="btn" id="retry-route-btn">Retry</button>
      </div>
    `;
    main.querySelector('#retry-route-btn')?.addEventListener('click', () => renderRoute());
  }
}

async function boot() {
  document.getElementById('global-project-select')?.addEventListener('change', (e) => {
    setActiveProject(e.target.value);
    renderRoute();
  });

  document.getElementById('dismiss-sandbox-banner')?.addEventListener('click', () => {
    sessionStorage.setItem('crucible_banner_dismissed', '1');
    document.getElementById('sandbox-warning-bar')?.classList.add('hidden');
  });

  window.addEventListener('hashchange', renderRoute);
  await refreshGlobalState();
  await renderRoute();
}

boot();
