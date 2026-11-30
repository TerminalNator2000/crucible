/** Screen 7: Expectations Manager — JSON Schemas (+ Generate from Sample), Golden Outputs (+ diff & Approve vNext), Rules (form builder + templates), Consistency Invariants. */
import { api } from '../api.js';
import { setActiveProject } from '../app.js';
import { esc, fmtTime, openModal, renderSideBySideDiff, severityBadge, toast } from '../utils.js';

export async function renderExpectations(container, { state, navigate, refreshGlobalState, query }) {
  const projects = state.projects || [];
  if (projects.length === 0) {
    container.innerHTML = `
      <div class="empty-state">
        <h3>No projects yet</h3>
        <p>Add a project or load the Demo Target to configure JSON Schemas, Golden Outputs, Rules, and Consistency Invariants.</p>
        <button class="btn btn-accent" id="exp-go-proj" type="button">Go to Projects</button>
      </div>
    `;
    container.querySelector('#exp-go-proj')?.addEventListener('click', () => navigate('#/projects'));
    return;
  }

  let projectId = state.activeProjectId || projects[0].id;
  setActiveProject(projectId);
  let activeTab = query?.get('tab') || 'schemas';

  const draw = async () => {
    const res = await api.listExpectations(projectId);
    const all = res.expectations || [];
    const schemas = all.filter((e) => e.type === 'schema');
    const goldens = all.filter((e) => e.type === 'golden');
    const rules = all.filter((e) => e.type === 'rule');
    const consistencies = all.filter((e) => e.type === 'consistency');

    container.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">Expectations Manager</h1>
          <p class="page-subtitle">Define what "correct output" means. Where no expectation exists, Crucible reports UNVERIFIED.</p>
        </div>
        <div class="header-actions">
          <select id="exp-project-sel" class="input" style="width:auto;min-width:220px;">
            ${projects.map((p) => `<option value="${esc(p.id)}" ${p.id === projectId ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}
          </select>
        </div>
      </div>

      <div class="tabs" id="exp-tabs">
        <button type="button" class="tab-btn ${activeTab === 'schemas' ? 'active' : ''}" data-tab="schemas">API Schemas (${schemas.length})</button>
        <button type="button" class="tab-btn ${activeTab === 'goldens' ? 'active' : ''}" data-tab="goldens">Golden Outputs (${goldens.length})</button>
        <button type="button" class="tab-btn ${activeTab === 'rules' ? 'active' : ''}" data-tab="rules">Rules (${rules.length})</button>
        <button type="button" class="tab-btn ${activeTab === 'consistency' ? 'active' : ''}" data-tab="consistency">Consistency Invariants (${consistencies.length})</button>
      </div>

      <div id="exp-tab-body"></div>
    `;

    container.querySelector('#exp-project-sel')?.addEventListener('change', (e) => {
      projectId = e.target.value;
      setActiveProject(projectId);
      draw();
    });
    container.querySelectorAll('#exp-tabs .tab-btn').forEach((b) =>
      b.addEventListener('click', () => {
        activeTab = b.dataset.tab;
        draw();
      })
    );

    const body = container.querySelector('#exp-tab-body');
    if (activeTab === 'schemas') renderSchemasTab(body, projectId, schemas, draw);
    else if (activeTab === 'goldens') renderGoldensTab(body, projectId, goldens, draw);
    else if (activeTab === 'rules') renderRulesTab(body, projectId, rules, state.meta?.rule_templates || [], draw);
    else renderConsistencyTab(body, projectId, consistencies, state.meta?.consistency_templates || [], draw);
  };

  await draw();
}

function renderSchemasTab(root, projectId, schemas, onReload) {
  root.innerHTML = `
    <div class="stack-md">
      <div class="row-between">
        <div>
          <strong>API Endpoint &amp; JSON Schema Expectations</strong>
          <div class="help-text">Paste a JSON Schema or generate one directly from a sample JSON response, then edit it.</div>
        </div>
        <button type="button" class="btn btn-accent" id="add-schema-btn">+ Add API Schema</button>
      </div>

      ${
        schemas.length === 0
          ? `<div class="empty-state"><h3>No API schemas defined</h3><p>Add an endpoint contract to catch silent wrong-output responses.</p></div>`
          : schemas
              .map((exp) => {
                const p = exp.payload || {};
                return `
                  <div class="card stack-sm">
                    <div class="row-between">
                      <div>
                        <strong>${esc(exp.name)}</strong>
                        <span class="badge badge-info" style="margin-left:6px;">${esc(p.method || 'GET')} ${esc(p.path || exp.target)}</span>
                        <span class="badge badge-pass">HTTP ${esc(p.expected_status || 200)}</span>
                      </div>
                      <div class="row">
                        <button type="button" class="btn btn-sm" data-edit-schema="${esc(exp.id)}">Edit</button>
                        <button type="button" class="btn btn-sm" data-del-exp="${esc(exp.id)}" style="color:var(--fail);">Delete</button>
                      </div>
                    </div>
                    <div class="row muted" style="font-size:12px;">
                      <span>Required fields: <code>${esc((p.required_fields || []).join(', ') || 'none')}</code></span>
                      <span>· Forbidden fields: <code>${esc((p.forbidden_fields || []).join(', ') || 'none')}</code></span>
                    </div>
                    <details>
                      <summary style="cursor:pointer;font-weight:600;font-size:12.5px;">View JSON Schema</summary>
                      <pre class="code-block" style="margin-top:8px;">${esc(JSON.stringify(p.schema || {}, null, 2))}</pre>
                    </details>
                  </div>`;
              })
              .join('')
      }
    </div>
  `;

  root.querySelector('#add-schema-btn')?.addEventListener('click', () => openSchemaModal(projectId, null, onReload));
  root.querySelectorAll('[data-edit-schema]').forEach((b) =>
    b.addEventListener('click', () => {
      const exp = schemas.find((x) => x.id === b.dataset.editSchema);
      if (exp) openSchemaModal(projectId, exp, onReload);
    })
  );
  root.querySelectorAll('[data-del-exp]').forEach((b) =>
    b.addEventListener('click', async () => {
      if (!confirm('Delete this expectation?')) return;
      await api.deleteExpectation(b.dataset.delExp);
      toast('Expectation deleted.', 'info');
      onReload();
    })
  );
}

function openSchemaModal(projectId, existing, onReload) {
  const p = existing?.payload || {};
  const bodyHtml = `
    <div class="stack-md">
      <div class="grid-2">
        <div class="field">
          <label>Expectation Name</label>
          <input id="sm-name" class="input" value="${esc(existing?.name || '')}" placeholder="e.g. Orders Endpoint Contract" />
        </div>
        <div class="field">
          <label>Expected HTTP Status</label>
          <input id="sm-status" class="input" type="number" value="${esc(p.expected_status || 200)}" />
        </div>
        <div class="field">
          <label>HTTP Method</label>
          <select id="sm-method" class="input">
            ${['GET', 'POST', 'PUT', 'PATCH', 'DELETE']
              .map((m) => `<option value="${m}" ${(p.method || 'GET') === m ? 'selected' : ''}>${m}</option>`)
              .join('')}
          </select>
        </div>
        <div class="field">
          <label>Endpoint Path</label>
          <input id="sm-path" class="input mono" value="${esc(p.path || '/api/...')}" placeholder="/api/invoices/summary" />
        </div>
      </div>

      <div class="grid-2">
        <div class="field">
          <label>Required Dot-Paths (comma separated)</label>
          <input id="sm-req" class="input mono" value="${esc((p.required_fields || []).join(', '))}" placeholder="currency, total, items" />
        </div>
        <div class="field">
          <label>Forbidden Dot-Paths (comma separated)</label>
          <input id="sm-forb" class="input mono" value="${esc((p.forbidden_fields || []).join(', '))}" placeholder="internal_debug_trace, password_hash" />
        </div>
      </div>

      <div class="card" style="background:var(--surface-subtle);padding:12px 14px;">
        <div class="row-between" style="margin-bottom:6px;">
          <strong style="font-size:13px;">Generate Schema from Sample Response</strong>
          <button type="button" class="btn btn-sm btn-accent" id="sm-gen-btn">Generate Schema ↓</button>
        </div>
        <textarea id="sm-sample" class="input mono" rows="3" placeholder='Paste a sample JSON response here, e.g. {"id": "INV-1", "total": 42.5, "items": []}'></textarea>
      </div>

      <div class="field">
        <label>JSON Schema (editable)</label>
        <textarea id="sm-schema" class="input mono" rows="9">${esc(JSON.stringify(p.schema || { type: 'object', required: [], properties: {} }, null, 2))}</textarea>
      </div>
    </div>
  `;

  openModal({
    title: existing ? 'Edit API Schema Expectation' : 'Add API Schema Expectation',
    bodyHtml,
    footerHtml: `
      <button type="button" class="btn" id="sm-cancel">Cancel</button>
      <button type="button" class="btn btn-primary" id="sm-save">Save Schema</button>
    `,
    onMount(modalRoot, close) {
      modalRoot.querySelector('#sm-cancel').addEventListener('click', close);
      modalRoot.querySelector('#sm-gen-btn').addEventListener('click', async () => {
        const sampleStr = modalRoot.querySelector('#sm-sample').value.trim();
        if (!sampleStr) {
          toast('Paste a sample JSON response first.', 'error');
          return;
        }
        try {
          const parsed = JSON.parse(sampleStr);
          const res = await api.generateSchema({ sample: parsed });
          modalRoot.querySelector('#sm-schema').value = JSON.stringify(res.schema, null, 2);
          toast('JSON Schema generated! You can edit it before saving.', 'success');
        } catch (err) {
          toast(`Invalid sample JSON: ${err.message}`, 'error');
        }
      });

      modalRoot.querySelector('#sm-save').addEventListener('click', async () => {
        const name = modalRoot.querySelector('#sm-name').value.trim();
        const method = modalRoot.querySelector('#sm-method').value;
        const path = modalRoot.querySelector('#sm-path').value.trim();
        if (!name || !path) {
          toast('Name and endpoint path are required.', 'error');
          return;
        }
        let schemaObj = {};
        try {
          schemaObj = JSON.parse(modalRoot.querySelector('#sm-schema').value || '{}');
        } catch {
          toast('JSON Schema must be valid JSON.', 'error');
          return;
        }
        const splitCsv = (v) => v.split(',').map((s) => s.trim()).filter(Boolean);
        const payload = {
          method,
          path,
          expected_status: Number(modalRoot.querySelector('#sm-status').value || 200),
          required_fields: splitCsv(modalRoot.querySelector('#sm-req').value),
          forbidden_fields: splitCsv(modalRoot.querySelector('#sm-forb').value),
          schema: schemaObj,
        };
        if (existing) {
          await api.updateExpectation(existing.id, { name, target: `${method} ${path}`, payload, bump_version: true });
        } else {
          await api.createExpectation(projectId, { type: 'schema', name, target: `${method} ${path}`, payload });
        }
        close();
        toast('API Schema expectation saved.', 'success');
        onReload();
      });
    },
  });
}

function renderGoldensTab(root, projectId, goldens, onReload) {
  root.innerHTML = `
    <div class="stack-md">
      <div class="row-between">
        <div>
          <strong>Versioned Golden Outputs</strong>
          <div class="help-text">Lock known-good API, CLI, or file outputs. Updating a golden always requires explicit user approval.</div>
        </div>
        <button type="button" class="btn btn-accent" id="add-golden-btn">+ Add Golden Manually</button>
      </div>

      ${
        goldens.length === 0
          ? `<div class="empty-state"><h3>No golden outputs locked yet</h3><p>Run a check and click "★ Mark Output as Golden" on any captured output in Run Detail, or add one manually.</p></div>`
          : goldens
              .map((g) => {
                const latest = g.latest_artifact;
                const drifted = latest && latest.changed;
                return `
                  <div class="card stack-sm">
                    <div class="row-between">
                      <div>
                        <strong>${esc(g.name)}</strong>
                        <span class="badge badge-info" style="margin-left:6px;">v${esc(g.version)}</span>
                        <code class="mono muted" style="font-size:12px;margin-left:6px;">${esc(g.target)}</code>
                        ${
                          latest
                            ? drifted
                              ? `<span class="badge badge-fail" style="margin-left:6px;">DRIFTED (+${latest.added_lines} / -${latest.removed_lines})</span>`
                              : `<span class="badge badge-pass" style="margin-left:6px;">MATCHES LATEST</span>`
                            : `<span class="badge badge-unverified" style="margin-left:6px;">NO RUN OUTPUT YET</span>`
                        }
                      </div>
                      <div class="row">
                        ${drifted ? `<button type="button" class="btn btn-sm btn-accent" data-approve-golden="${esc(g.id)}">Approve Latest as v${esc(g.version + 1)}</button>` : ''}
                        <button type="button" class="btn btn-sm" data-edit-golden="${esc(g.id)}">Edit</button>
                        <button type="button" class="btn btn-sm" data-del-golden="${esc(g.id)}" style="color:var(--fail);">Delete</button>
                      </div>
                    </div>
                    <div class="help-text">Last updated: ${fmtTime(g.updated_at)} · History: ${(g.history || []).length} version(s)</div>
                    ${
                      drifted
                        ? `<details open><summary style="cursor:pointer;font-weight:600;color:var(--fail);">Side-by-side diff vs latest run (${esc(latest.run_id)})</summary>
                           <div style="margin-top:8px;">${renderSideBySideDiff(latest.rows, `Golden v${g.version}`, `Latest (${latest.run_id})`)}</div></details>`
                        : `<details><summary style="cursor:pointer;font-weight:600;font-size:12.5px;">View locked golden payload</summary>
                           <pre class="code-block" style="margin-top:8px;">${esc(g.payload?.content || '')}</pre></details>`
                    }
                  </div>`;
              })
              .join('')
      }
    </div>
  `;

  root.querySelector('#add-golden-btn')?.addEventListener('click', () => openGoldenModal(projectId, null, onReload));
  root.querySelectorAll('[data-edit-golden]').forEach((b) =>
    b.addEventListener('click', () => {
      const g = goldens.find((x) => x.id === b.dataset.editGolden);
      if (g) openGoldenModal(projectId, g, onReload);
    })
  );
  root.querySelectorAll('[data-approve-golden]').forEach((b) =>
    b.addEventListener('click', () => {
      const gid = b.dataset.approveGolden;
      openModal({
        title: 'Approve New Golden Version',
        bodyHtml: `
          <div class="field">
            <label for="ga-note">Approval note (recorded in golden version history)</label>
            <input id="ga-note" class="input" placeholder="e.g. Intentional output change verified by QA" />
          </div>
        `,
        footerHtml: `
          <button type="button" class="btn" id="ga-cancel">Cancel</button>
          <button type="button" class="btn btn-accent" id="ga-ok">Approve &amp; Bump Version</button>
        `,
        onMount(mRoot, close) {
          mRoot.querySelector('#ga-cancel').addEventListener('click', close);
          mRoot.querySelector('#ga-ok').addEventListener('click', async () => {
            const note = mRoot.querySelector('#ga-note').value.trim() || 'Explicitly approved by user';
            const res = await api.approveGoldenLatest(gid, note);
            close();
            toast(`Golden updated to v${res.expectation.version}.`, 'success');
            onReload();
          });
        },
      });
    })
  );
  root.querySelectorAll('[data-del-golden]').forEach((b) =>
    b.addEventListener('click', async () => {
      if (!confirm('Delete this golden baseline?')) return;
      await api.deleteExpectation(b.dataset.delGolden);
      toast('Golden deleted.', 'info');
      onReload();
    })
  );
}

function openGoldenModal(projectId, existing, onReload) {
  openModal({
    title: existing ? `Edit Golden (v${existing.version})` : 'Create Golden Output Baseline',
    bodyHtml: `
      <div class="stack-md">
        <div class="field">
          <label>Name</label>
          <input id="gm-name" class="input" value="${esc(existing?.name || '')}" placeholder="e.g. CLI Invoice Report Golden" />
        </div>
        <div class="field">
          <label>Target Artifact Name</label>
          <input id="gm-target" class="input mono" value="${esc(existing?.target || 'cli:invoice_report')}" placeholder="cli:invoice_report or api:GET /api/invoices/summary" />
        </div>
        <div class="field">
          <label>Golden Expected Output Content</label>
          <textarea id="gm-content" class="input mono" rows="10">${esc(existing?.payload?.content || '')}</textarea>
        </div>
        <div class="field">
          <label>Version Note</label>
          <input id="gm-note" class="input" placeholder="Reason for setting/updating golden output" />
        </div>
      </div>
    `,
    footerHtml: `
      <button type="button" class="btn" id="gm-cancel">Cancel</button>
      <button type="button" class="btn btn-primary" id="gm-save">Save Golden</button>
    `,
    onMount(mRoot, close) {
      mRoot.querySelector('#gm-cancel').addEventListener('click', close);
      mRoot.querySelector('#gm-save').addEventListener('click', async () => {
        const name = mRoot.querySelector('#gm-name').value.trim();
        const target = mRoot.querySelector('#gm-target').value.trim();
        const content = mRoot.querySelector('#gm-content').value;
        const note = mRoot.querySelector('#gm-note').value.trim() || 'Manual edit';
        if (!name || !target) {
          toast('Name and target are required.', 'error');
          return;
        }
        if (existing) {
          await api.updateExpectation(existing.id, {
            name,
            target,
            payload: { ...(existing.payload || {}), content },
            bump_version: true,
            note,
          });
        } else {
          await api.createExpectation(projectId, {
            type: 'golden',
            name,
            target,
            payload: { content, content_type: 'application/json' },
            note,
          });
        }
        close();
        toast('Golden output saved.', 'success');
        onReload();
      });
    },
  });
}

function renderRulesTab(root, projectId, rules, templates, onReload) {
  root.innerHTML = `
    <div class="stack-lg">
      <div class="card stack-sm">
        <div class="row-between">
          <strong>Built-in Rule Templates (One-Click Add)</strong>
          <button type="button" class="btn btn-accent" id="add-rule-btn">+ Build Custom Rule</button>
        </div>
        <div class="grid-2">
          ${templates
            .map(
              (tpl) => `
            <div class="pack-card">
              <div class="row-between">
                <strong style="font-size:13px;">${esc(tpl.name)}</strong>
                <button type="button" class="btn btn-sm" data-add-tpl="${esc(tpl.template_id)}">+ Add</button>
              </div>
              <div class="help-text">${esc(tpl.description)}</div>
            </div>`
            )
            .join('')}
        </div>
      </div>

      <div class="stack-sm">
        <strong>Active Rules (${rules.length})</strong>
        ${
          rules.length === 0
            ? `<div class="empty-state"><h3>No rules configured</h3><p>Add a template above or use the no-code Rule Builder.</p></div>`
            : `
          <div class="card" style="padding:0;overflow:hidden;">
            <div class="table-wrap">
              <table>
                <thead><tr><th>Severity</th><th>Rule Name</th><th>Target</th><th>Field Path</th><th>Condition</th><th style="text-align:right;">Actions</th></tr></thead>
                <tbody>
                  ${rules
                    .map((r) => {
                      const p = r.payload || {};
                      return `
                        <tr>
                          <td>${severityBadge(p.severity || 'high')}</td>
                          <td><strong>${esc(r.name)}</strong></td>
                          <td class="mono">${esc(r.target || '*')}</td>
                          <td class="mono">${esc(p.field_path || '$')}</td>
                          <td class="mono">${esc(p.condition)} ${p.value ? `<code>${esc(p.value)}</code>` : ''}</td>
                          <td style="text-align:right;">
                            <button type="button" class="btn btn-sm" data-del-rule="${esc(r.id)}" style="color:var(--fail);">Delete</button>
                          </td>
                        </tr>`;
                    })
                    .join('')}
                </tbody>
              </table>
            </div>
          </div>`
        }
      </div>
    </div>
  `;

  root.querySelector('#add-rule-btn')?.addEventListener('click', () => openRuleBuilderModal(projectId, onReload));
  root.querySelectorAll('[data-add-tpl]').forEach((b) =>
    b.addEventListener('click', async () => {
      const tpl = templates.find((t) => t.template_id === b.dataset.addTpl);
      if (!tpl) return;
      await api.createExpectation(projectId, {
        type: 'rule',
        name: tpl.name,
        target: tpl.target || '*',
        payload: tpl.payload,
      });
      toast(`Added rule "${tpl.name}".`, 'success');
      onReload();
    })
  );
  root.querySelectorAll('[data-del-rule]').forEach((b) =>
    b.addEventListener('click', async () => {
      await api.deleteExpectation(b.dataset.delRule);
      toast('Rule deleted.', 'info');
      onReload();
    })
  );
}

function openRuleBuilderModal(projectId, onReload) {
  openModal({
    title: 'No-Code Rule Builder',
    bodyHtml: `
      <div class="stack-md">
        <div class="field">
          <label>Rule Name</label>
          <input id="rb-name" class="input" placeholder="e.g. All records must include citation" />
        </div>
        <div class="grid-2">
          <div class="field">
            <label>Target Output (* for all captured outputs)</label>
            <input id="rb-target" class="input mono" value="*" placeholder="* or api:GET /api/records" />
          </div>
          <div class="field">
            <label>Severity</label>
            <select id="rb-sev" class="input">
              <option value="high">High</option>
              <option value="critical">Critical</option>
              <option value="medium">Medium</option>
              <option value="low">Low</option>
            </select>
          </div>
          <div class="field">
            <label>Field / JSON Path (supports [*])</label>
            <input id="rb-path" class="input mono" value="records[*].citation" placeholder="records[*].citation or $" />
          </div>
          <div class="field">
            <label>Condition</label>
            <select id="rb-cond" class="input">
              <option value="exists">exists</option>
              <option value="non_empty">non_empty</option>
              <option value="equals">equals</option>
              <option value="not_equals">not_equals</option>
              <option value="contains">contains</option>
              <option value="not_contains">not_contains</option>
              <option value="matches_regex">matches_regex</option>
              <option value="not_matches_regex">not_matches_regex</option>
              <option value="numeric_range">numeric_range</option>
              <option value="list_length">list_length</option>
              <option value="valid_json">valid_json</option>
            </select>
          </div>
        </div>
        <div class="grid-3">
          <div class="field">
            <label>Value / Regex Pattern</label>
            <input id="rb-val" class="input mono" placeholder="Pattern or expected value" />
          </div>
          <div class="field">
            <label>Min (range/length)</label>
            <input id="rb-min" class="input mono" type="number" step="any" />
          </div>
          <div class="field">
            <label>Max (range/length)</label>
            <input id="rb-max" class="input mono" type="number" step="any" />
          </div>
        </div>
      </div>
    `,
    footerHtml: `
      <button type="button" class="btn" id="rb-cancel">Cancel</button>
      <button type="button" class="btn btn-primary" id="rb-save">Create Rule</button>
    `,
    onMount(mRoot, close) {
      mRoot.querySelector('#rb-cancel').addEventListener('click', close);
      mRoot.querySelector('#rb-save').addEventListener('click', async () => {
        const name = mRoot.querySelector('#rb-name').value.trim();
        if (!name) {
          toast('Rule name is required.', 'error');
          return;
        }
        await api.createExpectation(projectId, {
          type: 'rule',
          name,
          target: mRoot.querySelector('#rb-target').value.trim() || '*',
          payload: {
            field_path: mRoot.querySelector('#rb-path').value.trim() || '$',
            condition: mRoot.querySelector('#rb-cond').value,
            value: mRoot.querySelector('#rb-val').value,
            min: mRoot.querySelector('#rb-min').value,
            max: mRoot.querySelector('#rb-max').value,
            severity: mRoot.querySelector('#rb-sev').value,
          },
        });
        close();
        toast('Rule created.', 'success');
        onReload();
      });
    },
  });
}

function renderConsistencyTab(root, projectId, items, templates, onReload) {
  root.innerHTML = `
    <div class="stack-lg">
      <div class="card stack-sm">
        <div class="row-between">
          <strong>Consistency Invariant Templates</strong>
          <span class="help-text">Cross-field &amp; cross-record mathematical and referential checks</span>
        </div>
        <div class="grid-2">
          ${templates
            .map(
              (tpl) => `
            <div class="pack-card">
              <div class="row-between">
                <strong style="font-size:13px;">${esc(tpl.name)}</strong>
                <button type="button" class="btn btn-sm" data-add-ctpl="${esc(tpl.template_id)}">+ Configure</button>
              </div>
              <div class="help-text">${esc(tpl.description)}</div>
            </div>`
            )
            .join('')}
        </div>
      </div>

      <div class="stack-sm">
        <strong>Active Consistency Invariants (${items.length})</strong>
        ${
          items.length === 0
            ? `<div class="empty-state"><h3>No consistency checks configured</h3><p>Pick a template above (e.g., "Total equals sum of parts") to catch silent arithmetic or referential errors.</p></div>`
            : items
                .map(
                  (c) => `
                <div class="card row-between">
                  <div>
                    <strong>${esc(c.name)}</strong>
                    <span class="badge badge-info" style="margin-left:6px;">${esc(c.payload?.invariant_type)}</span>
                    <div class="help-text mono" style="margin-top:4px;">${esc(JSON.stringify(c.payload))}</div>
                  </div>
                  <button type="button" class="btn btn-sm" data-del-c="${esc(c.id)}" style="color:var(--fail);">Delete</button>
                </div>`
                )
                .join('')
        }
      </div>
    </div>
  `;

  root.querySelectorAll('[data-add-ctpl]').forEach((b) =>
    b.addEventListener('click', () => {
      const tpl = templates.find((t) => t.template_id === b.dataset.addCtpl);
      if (!tpl) return;
      openModal({
        title: `Configure Invariant: ${tpl.name}`,
        bodyHtml: `
          <div class="stack-md">
            <div class="field">
              <label>Invariant Name</label>
              <input id="ci-name" class="input" value="${esc(tpl.name)}" />
            </div>
            <div class="field">
              <label>Default Target Output</label>
              <input id="ci-target" class="input mono" value="api:GET /api/invoices/summary" />
            </div>
            <div class="field">
              <label>Invariant Configuration (JSON)</label>
              <textarea id="ci-payload" class="input mono" rows="8">${esc(JSON.stringify(tpl.payload, null, 2))}</textarea>
            </div>
          </div>
        `,
        footerHtml: `
          <button type="button" class="btn" id="ci-cancel">Cancel</button>
          <button type="button" class="btn btn-primary" id="ci-save">Save Invariant</button>
        `,
        onMount(mRoot, close) {
          mRoot.querySelector('#ci-cancel').addEventListener('click', close);
          mRoot.querySelector('#ci-save').addEventListener('click', async () => {
            try {
              const payload = JSON.parse(mRoot.querySelector('#ci-payload').value);
              await api.createExpectation(projectId, {
                type: 'consistency',
                name: mRoot.querySelector('#ci-name').value.trim() || tpl.name,
                target: mRoot.querySelector('#ci-target').value.trim(),
                payload,
              });
              close();
              toast('Consistency invariant added.', 'success');
              onReload();
            } catch (err) {
              toast(`Invalid JSON: ${err.message}`, 'error');
            }
          });
        },
      });
    })
  );

  root.querySelectorAll('[data-del-c]').forEach((b) =>
    b.addEventListener('click', async () => {
      await api.deleteExpectation(b.dataset.delC);
      toast('Consistency invariant deleted.', 'info');
      onReload();
    })
  );
}
