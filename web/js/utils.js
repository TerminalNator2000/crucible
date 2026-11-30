/** Shared formatting, HTML escaping, diff renderers, sparklines, and badge components. */

export function esc(val) {
  return String(val ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function fmtTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

export function fmtDuration(ms) {
  if (!ms || ms < 0) return '0.0s';
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(2)}s`;
}

export function verdictBadge(verdict) {
  const v = String(verdict || 'UNVERIFIED').toUpperCase();
  let cls = 'badge-unverified';
  if (v === 'PASS') cls = 'badge-pass';
  else if (v === 'FAIL') cls = 'badge-fail';
  else if (v === 'PASS WITH WARNINGS') cls = 'badge-warn';
  return `<span class="badge ${cls}">${esc(v)}</span>`;
}

export function verdictHeroClass(verdict) {
  const v = String(verdict || 'UNVERIFIED').toUpperCase();
  if (v === 'PASS') return 'verdict-pass';
  if (v === 'FAIL') return 'verdict-fail';
  if (v === 'PASS WITH WARNINGS') return 'verdict-warn';
  return 'verdict-unverified';
}

export function severityBadge(sev) {
  const s = String(sev || 'info').toLowerCase();
  return `<span class="badge badge-${esc(s)}">${esc(s.toUpperCase())}</span>`;
}

export function packStatusBadge(status) {
  const s = String(status || 'queued').toLowerCase();
  return `<span class="badge badge-${esc(s)}">${esc(s.toUpperCase())}</span>`;
}

export function issueStatusBadge(status) {
  const s = String(status || 'open').toLowerCase();
  const map = {
    open: 'badge-fail',
    acknowledged: 'badge-warn',
    resolved: 'badge-pass',
    ignored: 'badge-unverified',
  };
  return `<span class="badge ${map[s] || 'badge-info'}">${esc(s.toUpperCase())}</span>`;
}

export function renderSparkline(trend) {
  if (!trend || trend.length === 0) {
    return `<span class="muted" style="font-size:12px;">No run trend yet</span>`;
  }
  const w = 132;
  const h = 30;
  const maxVal = Math.max(1, ...trend.map((t) => t.issue_count || 0));
  const step = trend.length > 1 ? (w - 10) / (trend.length - 1) : 0;
  const pts = trend.map((t, idx) => {
    const x = 5 + idx * step;
    const y = h - 5 - ((t.issue_count || 0) / maxVal) * (h - 10);
    return { x, y, verdict: t.verdict, count: t.issue_count || 0 };
  });
  const poly = pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ');
  const dots = pts
    .map((p) => {
      const col = p.verdict === 'PASS' ? '#059669' : p.verdict === 'FAIL' ? '#dc2626' : '#d97706';
      return `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="2.8" fill="${col}"><title>${esc(p.verdict)} (${p.count} issues)</title></circle>`;
    })
    .join('');
  return `
    <svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-label="Run issue trend">
      ${pts.length > 1 ? `<polyline fill="none" stroke="#94a3b8" stroke-width="1.6" points="${poly}" />` : ''}
      ${dots}
    </svg>
  `;
}

export function renderSideBySideDiff(rows, leftLabel = 'Expected / Baseline', rightLabel = 'Actual / Current') {
  if (!rows || rows.length === 0) {
    return `<div class="muted">No line differences.</div>`;
  }
  const body = rows
    .map((r) => {
      const lCls = r.type === 'delete' || r.type === 'replace' ? 'diff-del' : '';
      const rCls = r.type === 'insert' || r.type === 'replace' ? 'diff-ins' : '';
      return `
        <tr>
          <td class="diff-ln">${r.left_no ?? ''}</td>
          <td class="${lCls}">${esc(r.left)}</td>
          <td class="diff-ln">${r.right_no ?? ''}</td>
          <td class="${rCls}">${esc(r.right)}</td>
        </tr>
      `;
    })
    .join('');
  return `
    <div class="table-wrap">
      <table class="diff-table">
        <thead>
          <tr>
            <th colspan="2">${esc(leftLabel)}</th>
            <th colspan="2">${esc(rightLabel)}</th>
          </tr>
        </thead>
        <tbody>${body}</tbody>
      </table>
    </div>
  `;
}

export function renderFieldDiffTable(diffs) {
  if (!diffs || diffs.length === 0) return '<div class="muted">No field diffs recorded.</div>';
  const rows = diffs
    .map(
      (d) => `
      <tr>
        <td class="mono">${esc(d.path)}</td>
        <td class="mono" style="color:#065f46;">${esc(typeof d.expected === 'object' ? JSON.stringify(d.expected) : d.expected)}</td>
        <td class="mono" style="color:#991b1b;">${esc(typeof d.actual === 'object' ? JSON.stringify(d.actual) : d.actual)}</td>
        <td>${esc(d.message)}</td>
      </tr>
    `
    )
    .join('');
  return `
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Field Path</th>
            <th>Expected</th>
            <th>Actual</th>
            <th>Detail</th>
          </tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
    </div>
  `;
}

export function renderEvidence(issue) {
  const ev = issue.evidence || {};
  const type = issue.evidence_type || 'text';

  if (type === 'secret_redacted') {
    return `
      <div class="card" style="background:#fef2f2;border-color:#fecaca;">
        <div class="row-between">
          <strong>Redacted Secret / PII Match</strong>
          <span class="badge badge-critical">${esc(ev.pattern_type || 'SECRET')}</span>
        </div>
        <div class="stack-sm" style="margin-top:10px;font-size:13px;">
          <div><strong>Source:</strong> <code class="mono">${esc(ev.file)}</code> (line <code>${esc(ev.line)}</code>)</div>
          <div><strong>Pattern Type:</strong> <code>${esc(ev.pattern_type)}</code></div>
          <div><strong>Value:</strong> <code>${esc(ev.redacted_marker || '[REDACTED]')}</code> — raw secret values are never stored or displayed.</div>
        </div>
      </div>
    `;
  }

  if (type === 'field_diff' && Array.isArray(ev.diffs)) {
    return `
      <div class="stack-md">
        ${renderFieldDiffTable(ev.diffs)}
        ${
          ev.sample_response !== undefined
            ? `<details><summary style="cursor:pointer;font-weight:600;">Inspect captured response payload</summary>
               <pre class="code-block" style="margin-top:8px;">${esc(JSON.stringify(ev.sample_response, null, 2))}</pre></details>`
            : ''
        }
      </div>
    `;
  }

  if (type === 'diff') {
    if (Array.isArray(ev.rows) && ev.rows.length > 0) {
      return renderSideBySideDiff(ev.rows, ev.golden_name ? `Golden v${ev.golden_version}` : 'Baseline', 'Current Output');
    }
    return `<pre class="code-block">${esc(ev.unified_diff || JSON.stringify(ev, null, 2))}</pre>`;
  }

  if (type === 'mutant') {
    return `
      <div class="stack-sm">
        <div class="row">
          <span class="badge badge-medium">Mutant ${esc(ev.mutant_id)}</span>
          <span class="badge badge-info">${esc(ev.kind)}</span>
          <code class="mono">${esc(ev.file)}:${esc(ev.line)}</code>
        </div>
        <pre class="code-block">${esc(ev.unified_diff || '')}</pre>
      </div>
    `;
  }

  if (type === 'log') {
    return `<div class="log-box">${esc(ev.excerpt || JSON.stringify(ev, null, 2))}</div>`;
  }

  if (type === 'json') {
    if (Array.isArray(ev.sample_locations)) {
      const locRows = ev.sample_locations
        .map((l) => `<tr><td class="mono">${esc(l.location)}</td><td>${esc(l.detail)}</td></tr>`)
        .join('');
      return `
        <div class="stack-sm">
          <div class="row">
            <span class="badge badge-info">Rule ${esc(ev.rule_code)}</span>
            <span class="muted">Total occurrences: <strong>${esc(ev.total_count)}</strong> (showing up to ${ev.sample_locations.length})</span>
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Location</th><th>Detail</th></tr></thead>
              <tbody>${locRows}</tbody>
            </table>
          </div>
        </div>
      `;
    }
    return `<pre class="code-block">${esc(JSON.stringify(ev, null, 2))}</pre>`;
  }

  return `<pre class="code-block">${esc(typeof ev === 'string' ? ev : JSON.stringify(ev, null, 2))}</pre>`;
}

export function toast(message, kind = 'info') {
  const root = document.getElementById('toast-root');
  if (!root) return;
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = message;
  root.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 3800);
}

export function openModal({ title, bodyHtml, footerHtml = '', onMount = null }) {
  const root = document.getElementById('modal-root');
  root.innerHTML = `
    <div class="modal" role="dialog" aria-modal="true">
      <div class="modal-header">
        <h3 style="margin:0;font-size:16px;">${esc(title)}</h3>
        <button type="button" class="btn btn-sm" id="modal-close-x">✕</button>
      </div>
      <div class="modal-body">${bodyHtml}</div>
      ${footerHtml ? `<div class="modal-footer">${footerHtml}</div>` : ''}
    </div>
  `;
  root.classList.remove('hidden');

  const close = () => {
    root.classList.add('hidden');
    root.innerHTML = '';
  };
  root.querySelector('#modal-close-x').addEventListener('click', close);
  root.addEventListener(
    'click',
    (e) => {
      if (e.target === root) close();
    },
    { once: true }
  );
  if (onMount) onMount(root, close);
  return close;
}
