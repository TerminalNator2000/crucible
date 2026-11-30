/** REST & SSE client for the Crucible backend API. */

async function request(method, path, body = undefined) {
  const opts = {
    method,
    headers: { Accept: 'application/json' },
  };
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { raw: text };
  }
  if (!res.ok) {
    throw new Error((data && data.error) || `HTTP ${res.status}`);
  }
  return data;
}

export const api = {
  getMeta: () => request('GET', '/api/meta'),
  getDashboard: () => request('GET', '/api/dashboard'),
  getSettings: () => request('GET', '/api/settings'),
  updateSettings: (updates) => request('PATCH', '/api/settings', updates),

  listProjects: () => request('GET', '/api/projects'),
  getProject: (id) => request('GET', `/api/projects/${encodeURIComponent(id)}`),
  createProject: (payload) => request('POST', '/api/projects', payload),
  updateProject: (id, updates) => request('PATCH', `/api/projects/${encodeURIComponent(id)}`, updates),
  deleteProject: (id) => request('DELETE', `/api/projects/${encodeURIComponent(id)}`),
  loadDemoProject: () => request('POST', '/api/demo/load', {}),
  updateBaseline: (projectId, note) => request('POST', `/api/projects/${encodeURIComponent(projectId)}/baseline`, { note }),

  startRun: (projectId, payload) => request('POST', `/api/projects/${encodeURIComponent(projectId)}/runs`, payload),
  listRuns: (projectId = '') => request('GET', projectId ? `/api/runs?project_id=${encodeURIComponent(projectId)}` : '/api/runs'),
  getRun: (runId) => request('GET', `/api/runs/${encodeURIComponent(runId)}`),
  compareRuns: (baseId, targetId) =>
    request('GET', `/api/runs/compare?base=${encodeURIComponent(baseId)}&target=${encodeURIComponent(targetId)}`),

  listIssues: (params = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v));
    });
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request('GET', `/api/issues${suffix}`);
  },
  getIssue: (issueId) => request('GET', `/api/issues/${encodeURIComponent(issueId)}`),
  updateIssueStatus: (issueId, status, ignore_reason = '') =>
    request('PATCH', `/api/issues/${encodeURIComponent(issueId)}`, { status, ignore_reason }),

  listExpectations: (projectId, type = '') =>
    request('GET', `/api/projects/${encodeURIComponent(projectId)}/expectations${type ? `?type=${encodeURIComponent(type)}` : ''}`),
  createExpectation: (projectId, payload) =>
    request('POST', `/api/projects/${encodeURIComponent(projectId)}/expectations`, payload),
  updateExpectation: (expId, payload) => request('PATCH', `/api/expectations/${encodeURIComponent(expId)}`, payload),
  deleteExpectation: (expId) => request('DELETE', `/api/expectations/${encodeURIComponent(expId)}`),
  markArtifactGolden: (artifactId, payload = {}) =>
    request('POST', `/api/artifacts/${encodeURIComponent(artifactId)}/mark-golden`, payload),
  approveGoldenLatest: (expId, note = '') =>
    request('POST', `/api/expectations/${encodeURIComponent(expId)}/approve-latest`, { note }),
  generateSchema: (payload) => request('POST', '/api/schema/generate', payload),
};
