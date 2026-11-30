/** Screen 6: Issue Detail — explanation, rich evidence/diff, location, reproduction, suggested fix, optional AI assist. */
import { api } from '../api.js';
import {
  esc,
  fmtTime,
  issueStatusBadge,
  openModal,
  renderEvidence,
  severityBadge,
  toast,
} from '../utils.js';

export async function renderIssueDetail(container, issueId, { state, navigate, refreshGlobalState }) {
  const data = await api.getIssue(issueId);
  const iss = data.issue;
  const project = data.project;
  const ai = data.ai_assist || {};
  const packMeta = (state.meta?.packs || []).find((p) => p.id === iss.pack) || { name: iss.pack };

  container.innerHTML = `
    <div class="page-header">
      <div>
        <div class="muted" style="font-size:12px;"><a href="#/issues">← Issue Inbox</a></div>
        <h1 class="page-title">${esc(iss.title)}</h1>
        <div class="row" style="margin-top:8px;">
          ${severityBadge(iss.severity)}
          ${issueStatusBadge(iss.status)}
          <span class="badge badge-info">${esc(packMeta.name)}</span>
          <span class="badge badge-unverified">${esc(iss.category)}</span>
          ${iss.is_regression ? '<span class="badge badge-regression">REOPENED REGRESSION</span>' : ''}
        </div>
      </div>
      <div class="header-actions">
        ${iss.status === 'open' ? `<button class="btn" id="id-ack-btn" type="button">Acknowledge</button>` : ''}
        ${iss.status !== 'resolved' ? `<button class="btn btn-primary" id="id-resolve-btn" type="button">Mark Resolved</button>` : `<button class="btn" id="id-reopen-btn" type="button">Reopen</button>`}
        ${iss.status !== 'ignored' ? `<button class="btn" id="id-ignore-btn" type="button">Ignore with Reason</button>` : ''}
      </div>
    </div>

    <div class="stack-lg">
      <div class="grid-3">
        <div class="metric-card">
          <div class="metric-label">Exact Location</div>
          <div class="mono" style="font-size:13px;font-weight:650;margin-top:6px;word-break:break-all;">${esc(iss.location)}</div>
          <div class="metric-sub">Project: ${esc(project?.name || iss.project_id)}</div>
        </div>
        <div class="metric-card">
          <div class="metric-label">Tracking Across Runs</div>
          <div style="font-size:18px;font-weight:700;margin-top:4px;">Seen ${esc(iss.times_seen)} time${iss.times_seen === 1 ? '' : 's'}</div>
          <div class="metric-sub">First: ${fmtTime(iss.first_seen_at)} · Last: ${fmtTime(iss.last_seen_at)}</div>
        </div>
        <div class="metric-card">
          <div class="metric-label">Fingerprint &amp; Runs</div>
          <div class="mono" style="font-size:12.5px;margin-top:6px;">${esc(iss.fingerprint)}</div>
          <div class="metric-sub">
            Latest run: <a href="#/runs/${esc(iss.last_run_id)}" style="text-decoration:underline;">${esc(iss.last_run_id)}</a>
          </div>
        </div>
      </div>

      ${
        iss.ignore_reason
          ? `<div class="card" style="background:var(--surface-subtle);"><strong>Ignore Reason:</strong> ${esc(iss.ignore_reason)}</div>`
          : ''
      }

      <div class="card stack-sm">
        <h2 class="card-title" style="margin:0;">What Is Wrong &amp; Why It Matters</h2>
        <p style="margin:0;font-size:14px;">${esc(iss.explanation)}</p>
      </div>

      <div class="card stack-sm">
        <h2 class="card-title" style="margin:0;">Deterministic Evidence</h2>
        ${renderEvidence(iss)}
      </div>

      <div class="grid-2">
        <div class="card stack-sm">
          <div class="row-between">
            <h2 class="card-title" style="margin:0;">Reproduction Steps</h2>
            ${iss.reproduction ? `<button class="btn btn-sm" id="copy-repro-btn" type="button">Copy</button>` : ''}
          </div>
          <pre class="code-block">${esc(iss.reproduction || 'Re-run the check pack in Crucible to reproduce.')}</pre>
        </div>

        <div class="card stack-sm">
          <h2 class="card-title" style="margin:0;">Suggested Fix (Deterministic)</h2>
          <p style="margin:0;font-size:13.5px;">${esc(iss.suggested_fix || 'Inspect the evidence above and update the target implementation.')}</p>
        </div>
      </div>

      <div class="ai-panel stack-sm">
        <div class="row-between">
          <strong>Optional AI Assist</strong>
          <span class="badge badge-warn">Informational Only — Never Decides Pass/Fail</span>
        </div>
        ${
          ai.enabled
            ? `
          <div class="help-text">${esc(ai.provider)}</div>
          <p style="margin:4px 0 0;font-size:13.5px;">${esc(ai.recommended_action_plan)}</p>
          <div class="help-text"><strong>Verify:</strong> ${esc(ai.verification_step)}</div>`
            : `
          <p class="muted" style="margin:0;font-size:13px;">${esc(ai.note || 'AI Assist is currently turned off.')}</p>
          <div><a href="#/settings" class="btn btn-sm">Configure in Settings</a></div>`
        }
      </div>
    </div>
  `;

  const setStatus = async (status, reason = '') => {
    await api.updateIssueStatus(iss.id, status, reason);
    await refreshGlobalState();
    toast(`Issue marked as ${status}.`, 'success');
    renderIssueDetail(container, iss.id, { state, navigate, refreshGlobalState });
  };

  container.querySelector('#id-ack-btn')?.addEventListener('click', () => setStatus('acknowledged'));
  container.querySelector('#id-resolve-btn')?.addEventListener('click', () => setStatus('resolved'));
  container.querySelector('#id-reopen-btn')?.addEventListener('click', () => setStatus('open'));
  container.querySelector('#id-ignore-btn')?.addEventListener('click', () => {
    openModal({
      title: 'Ignore Issue',
      bodyHtml: `
        <div class="field">
          <label for="id-ign-reason">Reason for ignoring</label>
          <input id="id-ign-reason" class="input" placeholder="Explain why this finding is accepted or out of scope" />
        </div>
      `,
      footerHtml: `
        <button type="button" class="btn" id="id-ign-cancel">Cancel</button>
        <button type="button" class="btn btn-primary" id="id-ign-confirm">Confirm Ignore</button>
      `,
      onMount(root, close) {
        root.querySelector('#id-ign-cancel').addEventListener('click', close);
        root.querySelector('#id-ign-confirm').addEventListener('click', async () => {
          const reason = root.querySelector('#id-ign-reason').value.trim();
          if (!reason) {
            toast('Please enter a reason.', 'error');
            return;
          }
          close();
          await setStatus('ignored', reason);
        });
      },
    });
  });

  container.querySelector('#copy-repro-btn')?.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(iss.reproduction || '');
      toast('Reproduction command copied.', 'success');
    } catch {
      toast('Copy failed — select text manually.', 'error');
    }
  });
}
