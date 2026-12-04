"use strict";

const main = document.querySelector("main");
let meta, data, selectedRun = sessionStorage.getItem("realbench-run");
let activeView, tick, sequence = 0;
let source = "sql";
let docId = "";
let sqlName = "shipments";
let sqlOffset = 0;
const e = value => String(value ?? "—").replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
const badge = (value, css = "") => `<span class="tag ${css}">${e(value)}</span>`;

async function api(path, body) {
  const options = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const response = await fetch("/api/" + path, options);
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || `HTTP ${response.status}`);
  return payload;
}

function heading(title, description) {
  return `<div class="mast"><span>REALBENCH / CRONUS</span><span class="mono">${e(meta.version)}</span></div>
    <h1>${e(title)}</h1><p class="lead">${e(description)}</p>`;
}

function table(columns, rows) {
  return `<div class="scroller"><table><thead><tr>${columns.map(value => `<th scope="col">${e(value)}</th>`).join("")}</tr></thead>
  <tbody>${rows.map(row => `<tr>${row.map(value => `<td>${value}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}

function metrics(items) {
  return `<div class="metrics">${items.map(([value, name]) => `<div class="metric"><strong>${e(value)}</strong><span>${e(name)}</span></div>`).join("")}</div>`;
}

function error(text) {
  const target = document.querySelector("#notice");
  if (target) target.textContent = text;
  else main.insertAdjacentHTML("beforeend", `<p class="notice" role="alert">${e(text)}</p>`);
}

function setRun(id) {
  selectedRun = id;
  sessionStorage.setItem("realbench-run", id);
}

function modelDropdown(provider, select, status, savedModel = "") {
  let loadId = 0;
  async function load(preferred = "") {
    const currentLoad = ++loadId;
    const providerId = provider.value;
    select.replaceChildren(new Option(providerId ? "Loading models…" : "Deterministic checks only", ""));
    select.disabled = true;
    select.required = Boolean(providerId);
    select.dispatchEvent(new Event("change"));
    status.textContent = "";
    if (!providerId) return;
    let message = "";
    let models = [];
    try {
      ({ models } = await api("models?provider=" + encodeURIComponent(providerId)));
    } catch (failure) {
      message = failure.message;
    }
    if (currentLoad !== loadId || !select.isConnected) return;
    if (preferred && !models.some(model => model.id === preferred)) {
      models = [{ id: preferred, label: preferred + " · saved selection" }, ...models];
    }
    select.replaceChildren(new Option(models.length ? "Select a model" : "No models available", ""),
      ...models.map(model => new Option(model.label, model.id)));
    select.disabled = models.length === 0;
    select.value = preferred || (providerId === "demo" ? "realbench-demo" : "");
    select.dispatchEvent(new Event("change"));
    status.textContent = message || (models.length ? "" : "This provider returned no compatible models.");
  }
  provider.addEventListener("change", () => { load(); });
  return load(savedModel);
}

function start() {
  main.innerHTML = heading("New model run", "Choose a provider and model, then run the full CRONUS test plan.") + `
    <div class="grid"><form class="panel" id="start-form"><h2>Model configuration</h2>
      <label>Provider<select name="provider"><option value="demo">Demo simulation</option><option value="local">Local model</option>
      <option value="openrouter">OpenRouter</option><option value="anthropic">Anthropic</option><option value="openai">OpenAI</option></select></label>
      <label>Model<select name="model" required disabled aria-describedby="model-status"></select></label>
      <p class="muted" id="model-status" role="status"></p>
      <button class="btn" type="submit" disabled>Start benchmark →</button><p id="notice" role="alert"></p>
    </form><section class="panel dark"><h2>CRONUS standard plan</h2>
      <p class="muted">${meta.cases} cases · ${meta.attempts} attempts per case</p>
      <ul class="lines">${Object.values(meta.tracks).map(track => `<li>${e(track)}</li>`).join("")}</ul>
    </section></div>`;
  const form = document.querySelector("#start-form");
  if (meta.preview) {
    document.querySelector("#notice").textContent = "Private preview · demo runs only";
    [...form.elements.provider.options].forEach(option => { option.disabled = option.value !== "demo"; });
  }
  const model = form.elements.model;
  const provider = form.elements.provider;
  const button = form.querySelector("button");
  let submitting = false;
  function updateButton() { button.disabled = submitting || !model.value; }
  model.addEventListener("change", updateButton);
  modelDropdown(provider, model, document.querySelector("#model-status"));
  form.onsubmit = async event => {
    event.preventDefault();
    if (submitting || !model.value) return;
    submitting = true;
    updateButton();
    try {
      const row = await api("runs", Object.fromEntries(new FormData(form)));
      setRun(row.id);
      location.hash = "live/" + row.id;
    } catch (failure) { error(failure.message); }
    finally { submitting = false; updateButton(); }
  };
}

async function live(token, id) {
  id ||= selectedRun;
  if (!id) {
    main.innerHTML = heading("Live progress", "Start a run or open one from run history.")
      + '<a href="#start" class="btn">New run →</a>';
    return;
  }
  const run = await api("runs/" + id);
  if (token !== sequence) return;
  setRun(run.id);
  const percent = Math.floor(run.done / run.total * 100);
  const finished = !["queued", "running"].includes(run.state);
  main.innerHTML = heading("Live progress", `${run.model} · ${run.provider} · ${run.id}`) + `
    <div class="grid"><section class="panel dark"><div class="hero-progress">
      <div><p class="muted">ATTEMPTS PROCESSED</p><div class="big">${percent}%</div></div>${badge(run.state, "ok")}</div>
      <progress value="${run.done}" max="${run.total}" aria-label="Processed attempts"></progress>
      <p class="muted">${run.done} of ${run.total} attempts</p>
      ${run.ontology ? `<p class="muted">Ontology build: ${e(run.ontology.state)} · ${e(run.ontology.detail || "Candidate snapshot recorded")}</p>` : ""}
      ${finished ? `<a class="btn" href="#report/${e(run.id)}">Open report →</a>` : ""}
    </section><section class="panel"><h2>Progress by test area</h2><ul class="lines">${run.summary.map(track => {
      const processed = track.pass + track.fail + track.blocked + track.skipped + track.error;
      return `<li>${e(track.label)} ${badge(`${processed} / ${track.planned * meta.attempts}`)}</li>`;
    }).join("")}</ul></section></div>`;
  if (!finished) tick = setTimeout(() => live(token, id).catch(failure => error(failure.message)), 750);
}

async function history(token) {
  const rows = await api("runs");
  if (token !== sequence) return;
  main.innerHTML = heading("Run history", "Open past runs and retrieve their individual result reports.") + `
    <section class="panel"><div class="toolbar"><a class="btn" href="#start">＋ New run</a></div>
    ${rows.length ? table(["Run", "Model", "Provider", "Created (UTC)", "Status", "Details"], rows.map(run => [
      e(run.id), e(run.model), e(run.provider), e(run.created), badge(run.state),
      `<a href="#${["running", "queued"].includes(run.state) ? "live" : "report"}/${e(run.id)}">Open →</a>`,
    ])) : "<p>There are no runs yet.</p>"}</section>`;
}

function score(track) {
  if (!track.eligible) return badge(track.skipped ? "Skipped" : track.blocked ? "Blocked" : "Pending");
  const percentage = Math.round(track.stable / track.eligible * 100);
  return badge(`${percentage}% · ${track.stable}/${track.eligible}`, percentage >= 90 ? "ok" : "warn");
}

function ontologyReport(run) {
  const build = run.ontology;
  if (!build) return "";
  const coverage = build.coverage || { found: [], missing: [] };
  return `<section class="panel top-gap"><h2>Candidate-built NVIDIA ontology</h2>
    ${metrics([[build.state, "Build status"], [build.terms?.length ?? "—", "Glossary terms"],
      [build.compile_seconds ?? "—", "Compilation seconds"], [coverage.found.length, "Required mappings found"]])}
    ${build.detail ? `<p>${e(build.detail)}</p>` : ""}${coverage.missing.length
      ? `<p><strong>Missing mappings:</strong> ${e(coverage.missing.map(pair => pair.join(".")).join(", "))}</p>` : ""}
    <a class="btn secondary" href="/api/runs/${e(run.id)}/ontology.json">Download ontology snapshot ↓</a></section>`;
}
async function report(token, id) {
  const run = await api("runs/" + id);
  if (token !== sequence) return;
  const times = run.results.filter(result => ["pass", "fail"].includes(result.status)).map(result => result.seconds).sort((a, b) => a - b);
  const p95 = times.length ? times[Math.ceil(times.length * 0.95) - 1] + " s" : "—";
  const costs = run.results.flatMap(row => row.usage).map(item => item.cost_usd).filter(value => typeof value === "number");
  const count = run.summary.reduce((sum, item) => sum + item.stable, 0);
  main.innerHTML = heading("Result report", `${run.model} · ${run.provider} · ${run.id}`) +
    (run.provider === "demo" ? '<p class="notice">Simulation. These model scores are illustrative.</p>' : "") +
    metrics([[count, "Stable cases"], [run.done + "/" + run.total, "Processed attempts"], [p95, "p95 scored attempt"], [costs.length ? "$" + costs.reduce((a, b) => a + b, 0).toFixed(4) : "—", "Reported API cost"]]) + `
    <section class="panel"><h2>Results by test area</h2>
      ${table(["Test area", "Stable rate", "Planned cases", "Failed attempts", "Skipped", "Blocked", "Errors"], run.summary.map(track => [
        e(track.label), score(track), track.planned, track.fail, track.skipped, track.blocked, track.error,
      ]))}
      <div class="toolbar top-gap"><a href="/api/runs/${e(id)}/report.md" class="btn">Download report ↓</a>
      <a href="#history" class="btn secondary">Run history</a></div>
    </section>${ontologyReport(run)}<section class="panel top-gap"><h2>Case evidence</h2>
      ${run.results.map(row => `<details class="case-detail"><summary>${e(row.id)} · attempt ${row.attempt} · ${e(row.status)}</summary>
      <p>${e(row.question)}</p><pre class="preview">${e(JSON.stringify({
        expected: row.expected, observed: row.actual, detail: row.detail, duration_seconds: row.seconds,
        tool_calls: row.tool_calls, review: row.review, model_usage: row.usage,
      }, null, 2))}</pre></details>`).join("")}
    </section>`;
}

async function compare(token) {
  const recent = (await api("runs")).filter(run => run.state === "completed" && run.plan === meta.version);
  const confirmed = await Promise.all(recent.slice(0, 6).map(run => api("runs/" + run.id)));
  if (token !== sequence) return;
  main.innerHTML = heading("Compare models", "Compare up to six recent completed runs on the same dataset.") +
    `<section class="panel"><h2>Stable cases by test area</h2>${confirmed.length
      ? table(["Test area", ...confirmed.map(run => `${run.model} · ${run.provider}`)], Object.keys(meta.tracks).map(key => [
        e(meta.tracks[key]), ...confirmed.map(run => score(run.summary.find(track => track.track === key))),
      ])) : "<p>Complete a benchmark run to compare results here.</p>"}</section>`;
}

async function testData(token) {
  data ||= await api("data");
  const sqlView = source === "sql" ? await api("data/sql/" + sqlName + "?offset=" + sqlOffset) : null;
  if (token !== sequence) return;
  main.innerHTML = heading("Test data", "Explore the synthetic warehouse, wiki originals and ERP fixtures for CRONUS.") + `
    <div class="tabs">${[["sql", "PostgreSQL"], ["docs", "Wiki documents"], ["erp", "Business Central fixtures"]].map(([key, title]) =>
      `<button data-source="${key}" aria-pressed="${source === key}">${title}</button>`).join("")}</div>`;
  if (source === "sql") {
    main.innerHTML += `<section class="panel"><h2>Warehouse tables</h2><label>Table
    <select id="table-name">${data.tables.map(name => `<option ${name === sqlName ? "selected" : ""}>${e(name)}</option>`).join("")}</select></label>
    ${table(sqlView.columns, sqlView.rows.map(row => row.map(e)))}
    <div class="toolbar top-gap"><button id="prev" class="btn secondary" ${sqlOffset === 0 ? "disabled" : ""}>Previous</button>
    <span>${sqlView.total ? sqlOffset + 1 : 0}–${sqlOffset + sqlView.rows.length} of ${sqlView.total}</span>
    <button id="next" class="btn secondary" ${sqlOffset + 30 >= sqlView.total ? "disabled" : ""}>Next</button></div></section>`;
    document.querySelector("#table-name").onchange = event => {
      sqlName = event.target.value; sqlOffset = 0; testData(token).catch(failure => error(failure.message));
    };
    document.querySelector("#prev").onclick = () => { sqlOffset -= 30; testData(token).catch(failure => error(failure.message)); };
    document.querySelector("#next").onclick = () => { sqlOffset += 30; testData(token).catch(failure => error(failure.message)); };
  } else if (source === "docs") {
    const doc = data.documents.find(item => item.id === docId) || data.documents[0];
    main.innerHTML += `<div class="grid"><section class="panel"><h2>Original documents</h2><label>Search documents
    <input id="doc-search" type="search" placeholder="SOP, invoice, or order reference"></label>
    <div id="catalog" class="catalog"></div></section><section class="panel"><h2>${e(doc.title)}</h2>
    <p class="mono muted">${e(doc.id)} · v${e(doc.version)} · effective ${e(doc.effective)}</p><pre class="preview">${e(doc.body)}</pre>
    </section></div>`;
    function catalog(query) {
      const matches = data.documents.filter(item => `${item.id} ${item.type} ${item.title} ${item.order}`.toLowerCase().includes(query.toLowerCase()));
      const container = document.querySelector("#catalog");
      container.innerHTML = matches.map(item => `<button class="btn secondary" data-doc="${e(item.id)}">${e(item.type)} · ${e(item.id)}</button>`).join("");
      container.querySelectorAll("button").forEach(button => button.onclick = () => {
        docId = button.dataset.doc; testData(token).catch(failure => error(failure.message));
      });
    }
    catalog("");
    document.querySelector("#doc-search").oninput = event => catalog(event.target.value);
  } else {
    main.innerHTML += `<section class="panel"><h2>ERP fixture records</h2><label>Search records
    <input id="erp-search" type="search" placeholder="Order, customer, or invoice number"></label><div id="erp-list"></div></section>`;
    function records(query) {
      const matches = data.erp.filter(item => `${item.id} ${item.order} ${item.customer} ${item.type}`.toLowerCase().includes(query.toLowerCase()));
      document.querySelector("#erp-list").innerHTML = table(["Record", "Type", "Order", "Customer", "Item", "Quantity", "Net EUR"],
        matches.slice(0, 50).map(item => [item.id, item.type, item.order, item.customer, item.item, item.quantity, item.net].map(e)))
        + `<p class="muted">Showing ${Math.min(50, matches.length)} of ${matches.length} records</p>`;
    }
    records("");
    document.querySelector("#erp-search").oninput = event => records(event.target.value);
  }
  main.querySelectorAll("[data-source]").forEach(button => button.onclick = () => {
    source = button.dataset.source;
    testData(token).catch(failure => error(failure.message));
  });
}

async function integrations(token) {
  const [settings, infra] = await Promise.all([api("settings"), api("infrastructure")]);
  if (token !== sequence) return;
  main.innerHTML = heading("Integrations", "Configure optional read-only MCP connections for benchmark runs.") +
    `<form id="integrations" class="stack"><div class="grid">${[["bc", "Business Central", "BC_MCP_TOKEN"], ["ao", "NVIDIA Auto Ontology", "AO_MCP_TOKEN"]].map(([key, title, env]) => `
    <section class="panel"><h2>${title}</h2><label class="toggle"><input type="checkbox" name="${key}_enabled"
    ${settings[key + "_enabled"] ? "checked" : ""}> Enable integration</label>
    ${key === "ao" ? "<p>The selected candidate builds a fresh ontology during each benchmark run.</p>" : `<label>MCP endpoint<input type="url" name="${key}_url" value="${e(settings[key + "_url"])}" placeholder="https://example.com/mcp"></label>
    <label>Read tool names, comma-separated<input name="${key}_tools" value="${e(settings[key + "_tools"])}"></label>
    <p class="muted">The optional bearer token uses <code>${env}</code> below.</p>
    <button type="button" class="btn secondary" data-check="${key}">Check saved connection</button>`}
    </section>`).join("")}</div>
    <div class="grid"><section class="panel"><h2>API keys and tokens</h2>
      ${Object.entries(settings.credentials).map(([name, configured]) => `<label>${e(name)}
      <input type="password" data-credential="${e(name)}" autocomplete="new-password" placeholder="${configured ? "Configured · enter to replace" : "Not configured"}"></label>
      ${configured ? `<label class="toggle"><input type="checkbox" data-clear="${e(name)}"> Remove saved value</label>` : ""}`).join("")}
    </section><section class="panel"><h2>Review model</h2>
      <label>Review provider<select name="review_provider">${[["", "Deterministic checks"], ["local", "Local model"], ["openai", "OpenAI"],
        ["anthropic", "Anthropic"], ["openrouter", "OpenRouter"]].map(([value, name]) =>
          `<option value="${value}" ${settings.review_provider === value ? "selected" : ""}>${name}</option>`).join("")}</select></label>
      <label>Review model<select name="review_model" disabled aria-describedby="review-model-status"></select></label>
      <p class="muted" id="review-model-status" role="status"></p>
      <p class="muted">The selected model adds an evidence review to deterministic scoring on live runs.</p>
    </section></div><section class="panel"><h2>Bundled model runtime and ontology</h2>
      <label>Ollama model to install<select id="ollama-name">
      <option value="qwen3:4b">Qwen3 4B · qwen3:4b</option>
      <option value="qwen2.5:1.5b">Qwen2.5 1.5B · qwen2.5:1.5b</option>
      <option value="llama3.2:3b">Llama 3.2 3B · llama3.2:3b</option>
      <option value="gemma3:4b">Gemma 3 4B · gemma3:4b</option></select></label>
      <div class="settings-actions"><button type="button" class="btn secondary" id="pull-model">Install local model</button>
      <button type="button" class="btn secondary" id="prepare-ontology">Prepare embedding model</button>
      <button type="button" class="btn secondary" id="refresh-infra">Refresh status</button></div>
      <p class="muted">All ontology builds use the same local embedding model. The selected candidate model creates the glossary.</p>
      <p id="infra-status" class="notice" role="status"></p></section><div class="settings-actions"><button class="btn" type="submit">Save integration settings</button></div>
    <p id="notice" class="notice" role="status">Disabling Business Central skips the Business Central and combined tracks on live runs.</p></form>`;
  const form = document.querySelector("#integrations");
  modelDropdown(form.elements.review_provider, form.elements.review_model,
    document.querySelector("#review-model-status"), settings.review_model);
  function infrastructureStatus(value) {
    document.querySelector("#infra-status").textContent = [
      value.ontology?.unreachable ? "NVIDIA service is starting or unreachable." : "The benchmark builds an isolated ontology during each live run.",
      value.detail,
    ].filter(Boolean).join(" ");
  }
  async function refreshInfrastructure() {
    try {
      const current = await api("infrastructure");
      if (token !== sequence) return;
      clearTimeout(tick);
      infrastructureStatus(current);
      if (current.state === "running" || current.ontology?.running) tick = setTimeout(refreshInfrastructure, 2500);
    } catch (failure) { error(failure.message); }
  }
  async function setup(action, model) {
    try { await api("infrastructure", { action, model }); await refreshInfrastructure(); }
    catch (failure) { error(failure.message); }
  }
  infrastructureStatus(infra);
  if (meta.preview) {
    form.querySelectorAll("[data-credential], [data-clear], [data-check], #pull-model, #prepare-ontology").forEach(control => {
      control.disabled = true;
    });
    error("Private preview · credentials, model downloads and live connections are disabled.");
  }
  document.querySelector("#pull-model").onclick = () => setup("pull", document.querySelector("#ollama-name").value);
  document.querySelector("#prepare-ontology").onclick = () => setup("ontology");
  document.querySelector("#refresh-infra").onclick = refreshInfrastructure;
  if (infra.state === "running" || infra.ontology?.running) tick = setTimeout(refreshInfrastructure, 2500);

  form.onsubmit = async event => {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(form));
    values.review_model = form.elements.review_model.value;
    const reviewerChanged = values.review_provider !== settings.review_provider;
    if (values.review_provider && !values.review_model) {
      if (reviewerChanged) {
        error("Select a review model, or keep deterministic checks enabled.");
        return;
      }
      values.review_model = settings.review_model;
    }
    for (const key of ["bc", "ao"]) values[key + "_enabled"] = form.elements[key + "_enabled"].checked;
    values.credentials = Object.fromEntries([...form.querySelectorAll("[data-credential]")].filter(input => input.value)
      .map(input => [input.dataset.credential, input.value]));
    form.querySelectorAll("[data-clear]:checked").forEach(input => { values.credentials[input.dataset.clear] = null; });
    try { await api("settings", values); await integrations(token); error("Settings saved."); }
    catch (failure) { error(failure.message); }
  };
  form.querySelectorAll("[data-check]").forEach(button => button.onclick = async () => {
    try {
      const result = await api("integrations/check", { integration: button.dataset.check });
      error("Tools found: " + result.tools.map(tool => tool.name).join(", "));
    } catch (failure) { error(failure.message); }
  });
}

const routes = { start, live, history, report, compare, data: testData, settings: integrations };
async function navigate() {
  clearTimeout(tick);
  const token = ++sequence;
  const [route, id] = location.hash.slice(1).split("/");
  activeView = Object.hasOwn(routes, route) ? route : "start";
  document.querySelectorAll("nav a").forEach(link => {
    if (link.hash === "#" + (activeView === "report" ? "history" : activeView)) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  try {
    meta ||= await api("meta");
    if (token === sequence) await routes[activeView](token, id);
  } catch (failure) { if (token === sequence) error(failure.message); }
}
window.addEventListener("hashchange", navigate);
navigate();
