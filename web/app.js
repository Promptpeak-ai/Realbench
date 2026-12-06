"use strict";

const main = document.querySelector("main");
let meta, data, selectedRun = sessionStorage.getItem("realbench-run");
let activeView, tick, sequence = 0;
let source = "sql";
let docId = "";
let documentQuery = "";
let sqlName = "shipments";
let sqlOffset = 0;
const e = value => String(value ?? "—").replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
const badge = (value, css = "") => `<span class="tag ${css}">${e(value)}</span>`;
const states = { completed: "ok", running: "active", queued: "warn", evaluating: "active", interrupted: "bad",
  pass: "ok", fail: "bad", blocked: "warn", skipped: "", error: "bad", pending: "", unavailable: "" };
const stateBadge = value => badge(value, states[value] || "");
const phases = { preparing: "Preparing input", candidate: "Waiting for candidate", tool: "Running a tool",
  expectation: "Preparing expected result", expected_ready: "Expected result ready", judge: "Waiting for judge", observer_queue: "Awaiting observation", observer: "Observer reviewing" };
const liveStates = ["queued", "running", "evaluating"];
const caseFilters = new Map();

async function api(path, body) {
  const options = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const response = await fetch("/api/" + path, options);
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || `HTTP ${response.status}`);
  return payload;
}

function heading(title, description) {
  return `<header class="page-heading"><div class="mast"><span class="mono">${e(meta.version)}</span></div>
    <h1>${e(title)}</h1><p class="lead">${e(description)}</p></header>`;
}

function table(label, columns, rows) {
  return `<div class="scroller" role="region" aria-label="${e(label)}" tabindex="0"><table><thead><tr>${columns.map(value => `<th scope="col">${e(value)}</th>`).join("")}</tr></thead>
  <tbody>${rows.map(row => `<tr>${row.map(value => `<td>${value}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}

function metrics(items) {
  return `<dl class="metrics">${items.map(([value, name]) => `<div class="metric"><dt>${e(name)}</dt><dd>${e(value)}</dd></div>`).join("")}</dl>`;
}

function error(text) {
  const target = document.querySelector("#notice");
  if (target) {
    target.hidden = false;
    target.textContent = text;
  }
  else main.insertAdjacentHTML("beforeend", `<p class="notice" role="alert">${e(text)}</p>`);
}

function setRun(id) {
  selectedRun = id;
  sessionStorage.setItem("realbench-run", id);
}

function modelDropdown(provider, select, status, initialModel = "") {
  let loadId = 0;
  async function load(preferredModel = "") {
    const currentLoad = ++loadId;
    const providerId = provider.value;
    select.replaceChildren(new Option(providerId ? "Loading models…" : "Select a provider first", ""));
    select.disabled = true;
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
    select.replaceChildren(new Option(models.length ? "Select a model" : "No models available", ""),
      ...models.map(model => new Option(model.label, model.id)));
    select.disabled = models.length === 0;
    select.value = models.some(model => model.id === preferredModel) ? preferredModel : "";
    select.dispatchEvent(new Event("change"));
    status.textContent = message || (models.length ? "" : "This provider returned no compatible models.");
  }
  provider.addEventListener("change", () => { load(); });
  return load(initialModel);
}

const providerLabels = { local: "Local model", openrouter: "OpenRouter", anthropic: "Anthropic", openai: "OpenAI" };
function providerOptions() {
  return (meta.configured_providers || []).map(provider =>
    `<option value="${e(provider)}">${e(providerLabels[provider])}</option>`).join("");
}

function start() {
  const available = meta.configured_providers || [];
  const providers = providerOptions();
  const tracks = Object.entries(meta.tracks);
  main.innerHTML = `
    <header class="launch-hero">
      <div class="launch-copy">
        <p class="eyebrow">CRONUS <span aria-hidden="true">/</span> ${e(meta.version)}</p>
        <h1>New benchmark<span>.</span></h1>
        <p>Measure how models handle real business workflows, from email replies to warehouse queries and wiki updates.</p>
      </div>
      <dl class="launch-facts">
        <div><dt>Selected areas</dt><dd id="selected-areas">${tracks.length}</dd></div>
        <div><dt>Cases</dt><dd id="selected-cases">${meta.cases}</dd></div>
        <div><dt>Attempts per case</dt><dd>${meta.attempts}</dd></div>
      </dl>
    </header>
    <form class="panel run-setup" id="start-form">
      <div class="section-head"><h2>Run configuration</h2><a href="#settings" class="quiet-link">Provider settings <span aria-hidden="true">↗</span></a></div>
      <div class="run-roles">
        <fieldset><legend><span class="role-symbol" aria-hidden="true">↗</span> Candidate</legend>
          <label for="candidate-provider">Provider</label>
          <select id="candidate-provider" name="provider" required>
            <option value="">Select a provider</option>${providers}
          </select>
          <label for="candidate-model">Model</label>
          <select id="candidate-model" name="model" required disabled aria-describedby="model-status"></select>
          <div class="muted model-status" id="model-status" role="status"></div>
        </fieldset>
        <fieldset id="judge-setup"><legend><span class="role-symbol judge-symbol" aria-hidden="true">✓</span> Judge</legend>
          <label for="judge-provider">Judge provider</label>
          <select id="judge-provider" name="judge_provider" required><option value="">Select a provider</option>${providers}</select>
          <label for="judge-model">Judge model</label>
          <select id="judge-model" name="judge_model" required disabled aria-describedby="judge-status"></select>
          <div class="muted model-status" id="judge-status" role="status"></div>
        </fieldset>
      </div>
      <details class="run-plan">
        <summary>Choose test areas ${meta.parallelism ? `<span class="muted">· ${meta.parallelism} parallel workers</span>` : ""}</summary>
        <ul class="plan-list">${tracks.map(([key, label]) => `<li><label><input type="checkbox" name="area" value="${e(key)}" checked> ${e(label)}</label></li>`).join("")}</ul>
      </details>
      <div class="run-action"><p id="run-readiness" class="muted" aria-live="polite"></p>
        <button class="btn" type="submit" disabled>Start benchmark <span aria-hidden="true">→</span></button>
      </div>
      <p class="muted model-status" id="notice" role="alert"></p>
    </form>`;
  const form = document.querySelector("#start-form");
  const { model, provider, judge_model: judge, judge_provider: judgeProvider } = form.elements;
  const button = form.querySelector("button");
  const readiness = form.querySelector("#run-readiness");
  const selected = () => [...form.querySelectorAll('[name="area"]:checked')].map(input => input.value);
  form.querySelectorAll('[name="area"]').forEach(input => input.addEventListener("change", updateButton));
  let submitting = false;
  function updateButton() {
    const areas = selected();
    document.querySelector("#selected-areas").textContent = areas.length;
    const cases = areas.reduce((sum, area) => sum + meta.case_counts[area], 0);
    document.querySelector("#selected-cases").textContent = cases;
    button.disabled = submitting || !cases || !model.value || !judge.value;
    const message = submitting ? "Queuing benchmark…" : !available.length ? "Configure a provider to get started."
      : !cases ? "Choose a test area." : model.value && judge.value ? `${cases} cases · ${cases * meta.attempts} attempts` : !model.value && !judge.value ? "Choose a candidate and a judge."
      : model.value ? "Choose a judge." : "Choose a candidate.";
    if (readiness.textContent !== message) readiness.textContent = message;
  }
  model.addEventListener("change", updateButton);
  judge.addEventListener("change", updateButton);
  if (available.length === 1) provider.value = available[0];
  modelDropdown(provider, model, document.querySelector("#model-status"));
  judgeProvider.value = available.includes(meta.default_judge_provider) ? meta.default_judge_provider : "";
  modelDropdown(judgeProvider, judge, document.querySelector("#judge-status"), meta.default_judge_model);
  form.onsubmit = async event => {
    event.preventDefault();
    if (button.disabled) return;
    submitting = true;
    updateButton();
    try {
      const row = await api("runs", {provider: provider.value, model: model.value, judge_provider: judgeProvider.value, judge_model: judge.value, track_plan: selected()});
      setRun(row.id);
      location.hash = "live/" + row.id;
    } catch (failure) { error(failure.message); }
    finally { submitting = false; updateButton(); }
  };
}

function attemptLink(runId, caseId, number, origin) {
  return "#" + ["attempt", runId, caseId, number, origin].map(encodeURIComponent).join("/");
}

function caseExplorer(run, origin) {
  const panel = document.createElement("section");
  panel.className = "panel top-gap case-explorer";
  panel.innerHTML = `<h2>Test cases</h2><div class="case-filters">
      <label>Find a case<input type="search" placeholder="Case ID or task"></label>
      <label>Test area<select name="track"><option value="">All areas</option>
        ${run.summary.map(track => `<option value="${e(track.track)}">${e(track.label)}</option>`).join("")}</select></label>
      <label>Attempt status<select name="status"><option value="">All statuses</option>
        ${["running", "pending", "evaluating", "pass", "fail", "error", "blocked", "skipped", "unavailable"].map(status =>
          `<option value="${status}">${e(status === "unavailable" ? "No result" : status)}</option>`).join("")}</select></label>
    </div><p class="muted case-count"></p><ul class="case-rows"></ul>`;
  const filters = panel.querySelector(".case-filters");
  const controls = [...filters.querySelectorAll("input, select")];
  const list = panel.querySelector(".case-rows");
  const count = panel.querySelector(".case-count");
  const key = origin + "/" + run.id;
  const previous = caseFilters.get(key);
  if (previous) controls.forEach((control, index) => { control.value = previous[index]; });
  let attempts = [];
  let snapshot = "";
  function display() {
    const values = controls.map(control => control.value);
    caseFilters.set(key, values);
    const [query, track, status] = values;
    const search = query.trim().toLowerCase();
    const groups = new Map();
    for (const attempt of attempts) {
      if ((track && track !== attempt.track) || (status && status !== attempt.status) ||
        (search && ![attempt.id, attempt.question].join(" ").toLowerCase().includes(search))) continue;
      if (!groups.has(attempt.id)) groups.set(attempt.id, []);
      groups.get(attempt.id).push(attempt);
    }
    const focused = list.contains(document.activeElement) ? document.activeElement.getAttribute("href") : null;
    count.textContent = groups.size ? `${groups.size} test cases` : "No matching test cases.";
    list.innerHTML = Array.from(groups.values(), group => {
      const first = group[0];
      return `<li><div class="case-task"><strong class="mono">${e(first.id)}</strong>
        <span>${e(first.question || "Test case")}</span></div>
        <div class="attempt-links">${group.map(attempt => {
          const label = phases[attempt.phase] && liveStates.includes(attempt.status) ? phases[attempt.phase]
            : attempt.status === "unavailable" ? "No result" : attempt.status;
          return `<a href="${e(attemptLink(run.id, first.id, attempt.attempt, origin))}" class="attempt-link"
            aria-label="${e(first.id)} attempt ${attempt.attempt}: ${e(label)}">
            <span class="mono">Attempt ${attempt.attempt}</span>${badge(label, states[attempt.status] || "")}</a>`;
        }).join("")}</div></li>`;
    }).join("");
    if (focused) list.querySelector(`a[href="${CSS.escape(focused)}"]`)?.focus({preventScroll:true});
  }
  filters.addEventListener("input", display);
  panel.updateAttempts = next => {
    const changed = JSON.stringify(next);
    if (changed === snapshot) return;
    snapshot = changed;
    attempts = next;
    display();
  };
  panel.updateAttempts(run.attempts || []);
  return panel;
}

function displayValue(value) {
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

function sourceList(values) {
  return Array.isArray(values) && values.length
    ? `<ul class="source-list" aria-label="Source IDs">${values.map(value => `<li>${e(value)}</li>`).join("")}</ul>` : "";
}

function attemptStages(row, title) {
  const expected = row.expected || {};
  const actual = row.actual || {};
  const expectedValue = row.preparation_error ? null : expected.outcome ?? expected.value;
  const preparation = row.preparation;
  const actualValue = actual.email_draft ?? actual.value ?? actual.raw_answer ?? actual.protocol_note ??
    (Object.keys(actual).length ? actual : "Awaiting an answer.");
  const answerAvailable = ["pending", "running"].includes(row.status);
  const status = liveStates.includes(row.status) ? (phases[row.phase] || row.status) :
    row.status === "unavailable" ? "No result" : row.status;
  const traces = row.tool_calls || [];
  const expectedText = expectedValue ?? (row.preparation_error ? "Preparation failed." : "Awaiting the expected result.");
  const observedText = actual.wiki_page ? "Saved wiki revision " + row.wiki_revision :
    row.actual ? displayValue(actualValue) : answerAvailable ? "Awaiting an answer." : "No candidate answer recorded.";
  const wikiExcerpt = actual.wiki_page?.split("\n").map(line => line.trim())
    .find(line => line && !/^(?:#|```|---$)/.test(line))?.replace(/[*`]/g, "");
  const verdictReason = row.judge?.reason || row.detail || "Awaiting comparison.";
  return `<article class="panel attempt-task"><div class="section-head"><h2 tabindex="-1">${e(title)}</h2>${badge(status, states[row.status] || "")}</div>
    <p class="attempt-question">${e(row.question)}</p>
    <div class="answer-grid">
      <div class="attempt-answer"><h3>Expected result</h3><p>${e(displayValue(expectedText))}</p></div>
      <div class="attempt-answer observed"><h3>Actual result${wikiExcerpt ? ' <span class="muted">· wiki excerpt</span>' : ""}</h3>
        <p>${e(wikiExcerpt || observedText)}</p></div>
    </div>
    <section id="comparison" class="attempt-verdict" aria-labelledby="verdict-heading">
      <h3 id="verdict-heading">Observer verdict</h3>
      <p class="attempt-reason">${e(verdictReason)}</p>
      ${row.judge_prompt ? `<p class="muted">The Observer compared the expected result with the actual output and the recorded evidence.</p>
        <details id="observer-prompt" class="fold"><summary id="observer-prompt-toggle">How it was checked · exact prompt and evidence</summary>
          <p class="muted">${e(row.judge_provider)} · ${e(row.judge_model)}</p>
          <pre class="preview">${e(row.judge_prompt)}</pre></details>` : ""}
      ${row.judge_response != null ? `<details id="observer-response" class="fold"><summary id="observer-response-toggle">Raw Observer response</summary>
        <pre class="preview">${e(row.judge_response)}</pre></details>` : ""}
      ${row.usage?.length ? `<details id="model-usage" class="fold"><summary id="model-usage-toggle">Model usage</summary><pre class="preview">${e(displayValue(row.usage))}</pre></details>` : ""}
    </section>
    <details id="case-analysis" class="fold"><summary id="case-analysis-toggle">Case analysis</summary>
      ${preparation ? `<p>${e(preparation.analysis)}</p>
        <details id="reference-inputs" class="fold"><summary id="reference-inputs-toggle">Observer input and source data</summary>
          <pre class="preview">${e(displayValue(preparation.inputs))}</pre></details>`
        : `<p class="muted">${e(row.preparation_error || (liveStates.includes(row.status) || row.status === "pending"
          ? "Waiting for Observer analysis." : "No separate case analysis was recorded."))}</p>`}
    </details>
    <details id="expected-result" class="fold"><summary id="expected-result-toggle">Full expected result and sources</summary>
      <p class="answer-value">${e(displayValue(expectedText))}</p>
      ${sourceList(expected.sources)}
      ${expected.accepted_values?.length ? `<p class="muted">Accepted variants: ${e(expected.accepted_values.join(", "))}</p>` : ""}
      ${preparation ? `<p class="muted">${row.reused ? "Reused reference" : "Prepared before execution"} · ${e(preparation.model)}</p>` : ""}
    </details>
    <details id="test-execution" class="fold"><summary id="test-execution-toggle">Full actual result and tool calls</summary>
      <p class="answer-value">${e(observedText)}</p>
      ${row.execution_status ? `<p class="report-meta">Execution ${stateBadge(row.execution_status)} · Observer ${stateBadge(row.observer_status)}</p>` : ""}
      ${sourceList(actual.sources)}
      ${actual.wiki_page ? `<details id="wiki-page" class="fold"><summary>Saved wiki page</summary><pre class="preview">${e(actual.wiki_page)}</pre></details>` : ""}
      ${row.wiki_before ? `<details id="wiki-before" class="fold"><summary>Previous revision</summary><pre class="preview">${e(row.wiki_before)}</pre></details>` : ""}
      ${typeof row.seconds === "number" ? `<p class="mono muted">${e(row.seconds)} s execution · ${traces.length} tool calls</p>` : ""}
      ${row.current_tool ? `<p class="mono muted">${e(row.current_tool)}</p>` : ""}
      <details id="model-input" class="fold"><summary>Candidate input · first request</summary>
        ${row.input ? `<pre class="preview">${e(row.input)}</pre>` : '<p class="muted">No request captured for this attempt.</p>'}</details>
      ${traces.map((call, index) => `<details id="tool-${index}" class="fold"><summary>${index + 1}. ${e(call.tool)}</summary>
        <h3>Arguments</h3><pre class="preview">${e(displayValue(call.arguments))}</pre>
        <h3>Tool response</h3><pre class="preview">${e(displayValue(call.result))}</pre></details>`).join("")}
    </details>
  </article>
`;
}

async function attemptDetail(token, runId, caseId, number, origin) {
  const scope = "runs/" + [runId, "attempts", caseId, number].map(encodeURIComponent).join("/");
  const back = "#" + (origin === "live" ? "live" : "report") + "/" + encodeURIComponent(runId) + "/cases";
  let snapshot = "";
  async function refresh() {
    try {
      const row = await api(scope);
      if (token !== sequence) return;
      const next = JSON.stringify(row);
      if (next !== snapshot) {
        const open = new Set([...main.querySelectorAll("details[open]")].map(detail => detail.id));
        const active = document.activeElement?.id;
        snapshot = next;
        main.innerHTML = heading(row.id + " · Attempt " + row.attempt, `${row.track_label} · ${row.model} · ${runId}`) + `
          <div class="attempt-navigation"><a class="quiet-link" href="${e(back)}">← Back to test cases</a>
            <nav aria-label="Attempts for this case" class="attempt-switch">${Array.from({ length: meta.attempts }, (_, index) => {
              const i = index + 1;
              return `<a href="${e(attemptLink(runId, caseId, i, origin || "report"))}"
                ${i === row.attempt ? 'aria-current="page"' : ""}>Attempt ${i}</a>`;
            }).join("")}</nav>
          </div>
          ${attemptStages(row, "Case progress")}<p id="notice" class="notice" role="status" hidden></p>`;
        for (const id of open) {
          const detail = document.getElementById(id);
          if (detail) detail.open = true;
        }
        if (active) document.getElementById(active)?.focus({preventScroll:true});
      }
      const notice = main.querySelector("#notice");
      if (notice) notice.hidden = true;
      if (row.status === "pending" || liveStates.includes(row.status)) tick = setTimeout(refresh, 1250);
    } catch (failure) {
      if (token !== sequence) return;
      error(failure.message);
      if (snapshot) tick = setTimeout(refresh, 2500);
    }
  }
  await refresh();
}

const attemptGlyphs = {pass: "✓", fail: "×", error: "!", blocked: "!", skipped: "–", running: "●", evaluating: "●"};

function attemptMatrix(run, origin) {
  const panel = document.createElement("section");
  panel.className = "panel top-gap instrument-matrix";
  panel.innerHTML = `<div class="section-head"><h2>Attempt map</h2><p class="matrix-legend">
    <span><i class="led ok">✓</i> Passed</span><span><i class="led bad">×</i> Failed</span>
    <span><i class="led active">●</i> In progress</span><span><i class="led">·</i> Pending</span>
    <span><i class="led warn">!</i> Needs attention</span></p></div>
    ${run.summary.map(track => `<section class="matrix-track" data-matrix-track="${e(track.track)}">
      <div class="matrix-track-label"><h3>${e(track.label)}</h3><span data-track-count></span></div><div class="run-matrix" role="group" aria-label="${e(track.label)} attempts"></div></section>`).join("")}
    <p class="notice" role="status" hidden></p>`;
  const detail = document.createElement("div");
  detail.className = "top-gap inline-attempt";
  detail.hidden = true;
  const notice = panel.querySelector(".notice");
  let previous = "", selected = "", displayed = "", latestRow = null, busy = false, request = 0;

  async function inspect(link, focus) {
    const target = link.hash;
    if (!focus && (busy || (latestRow && latestRow.status !== "pending" && !liveStates.includes(latestRow.status)))) return;
    if (target !== selected) {
      selected = target;
      latestRow = null;
      displayed = "";
      detail.hidden = true;
      notice.textContent = "Loading attempt…";
      notice.hidden = false;
    }
    panel.querySelector("[aria-current=true]")?.removeAttribute("aria-current");
    link.setAttribute("aria-current", "true");
    busy = true;
    const requestId = ++request;
    try {
      const row = await api("runs/" + encodeURIComponent(run.id) + "/attempts/" + [link.dataset.case, link.dataset.attempt].map(encodeURIComponent).join("/"));
      if (!panel.isConnected || requestId !== request) return;
      latestRow = row;
      const snapshot = JSON.stringify(row);
      if (snapshot !== displayed || focus) {
        const open = focus ? [] : [...detail.querySelectorAll("details[open]")].map(el => el.id);
        const active = detail.contains(document.activeElement) ? document.activeElement.id : "";
        detail.innerHTML = attemptStages(row, `${row.id} · Attempt ${row.attempt}`);
        detail.hidden = false;
        for (const id of open) detail.querySelector("#" + CSS.escape(id))?.setAttribute("open", "");
        if (focus) {
          detail.querySelector("h2").focus({preventScroll:true});
          detail.scrollIntoView({block:"start"});
        } else if (active) detail.querySelector("#" + CSS.escape(active))?.focus({preventScroll:true});
        displayed = snapshot;
      }
      notice.hidden = true;
    } catch (failure) {
      if (requestId !== request) return;
      notice.textContent = failure.message;
      notice.hidden = false;
    } finally { if (requestId === request) busy = false; }
  }

  panel.addEventListener("click", event => {
    const link = event.target.closest(".matrix-cell");
    if (!link || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    inspect(link, true);
  });
  panel.addEventListener("keydown", event => {
    const link = event.target.closest(".matrix-cell");
    if (!link || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    const links = [...link.closest(".run-matrix").querySelectorAll(".matrix-cell")];
    const index = links.indexOf(link);
    const next = event.key === "Home" ? 0 : event.key === "End" ? links.length - 1
      : Math.max(0, Math.min(links.length - 1, index + (event.key === "ArrowRight" ? 1 : -1)));
    event.preventDefault();
    link.tabIndex = -1;
    links[next].tabIndex = 0;
    links[next].focus();
  });
  panel.updateMatrix = (attempts, summary) => {
    for (const track of summary) {
      const row = panel.querySelector(`[data-matrix-track="${CSS.escape(track.track)}"]`);
      const done = track.pass + track.fail + track.blocked + track.skipped + track.error;
      row.querySelector("[data-track-count]").textContent = `${done} / ${track.planned * meta.attempts}`;
    }
    const snapshot = attempts.map(({id, attempt, status}) => `${id}:${attempt}:${status}`).join("|");
    if (previous !== snapshot) {
      previous = snapshot;
      const focused = panel.contains(document.activeElement) ? document.activeElement.getAttribute("href") : null;
      for (const track of run.summary) {
        const row = panel.querySelector(`[data-matrix-track="${CSS.escape(track.track)}"]`);
        const strip = row.querySelector(".run-matrix");
        const tabStop = strip.querySelector("a[tabindex='0']")?.hash;
        const items = attempts.filter(item => item.track === track.track).sort((a, b) => a.id.localeCompare(b.id) || a.attempt - b.attempt);
        row.hidden = items.length === 0;
        strip.innerHTML = items.map((item, index) => {
          const label = `${item.id} · Attempt ${item.attempt} · ${item.status}`;
          const href = attemptLink(run.id, item.id, item.attempt, origin);
          return `<a href="${e(href)}" title="${e(label)}" aria-label="${e(label)}" tabindex="${(tabStop ? href === tabStop : index === 0) ? 0 : -1}"
            ${href === selected ? 'aria-current="true"' : ""} data-case="${e(item.id)}" data-attempt="${item.attempt}"
            class="matrix-cell led ${e(states[item.status] || "")}">${e(attemptGlyphs[item.status] || "·")}</a>`;
        }).join("");
      }
      if (focused) panel.querySelector(`a[href="${CSS.escape(focused)}"]`)?.focus({preventScroll:true});
    }
    const current = panel.querySelector("[aria-current=true]");
    if (current) inspect(current, false);
  };
  return {panel, detail};
}

async function live(token, id) {
  id ||= selectedRun;
  if (!id) {
    main.innerHTML = heading("Live progress", "Start a run or open one from run history.")
      + '<section class="panel empty"><h2>No run selected</h2><a href="#start" class="btn">New run →</a> <a class="btn secondary" href="#history">Run history</a></section>';
    return;
  }
  const run = await api("runs/" + encodeURIComponent(id) + "?detail=summary&attempts=1");
  if (token !== sequence) return;
  setRun(run.id);
  const finished = !liveStates.includes(run.state);
  let board = main.querySelector("#live-board");
  if (board?.dataset.run !== run.id) {
    main.innerHTML = `<section class="panel dark run-instrument" id="live-board" data-run="${e(run.id)}">
      <div class="run-display">
        <div class="run-identity"><h1>Live run</h1><p>${e(run.model)} <span class="muted">· ${e(run.provider)}</span></p></div>
        <div class="run-readout"><p class="eyebrow">Attempts finalized</p><div class="big" id="live-percent"></div>
          <progress id="live-total" max="${run.total}" aria-label="Processed attempts"></progress></div>
        <div class="run-controls"><span id="live-status" role="status"></span>
          <a class="btn" id="live-report" href="#report/${e(run.id)}" hidden>Open report →</a></div>
      </div>
      <p class="muted" id="live-count"></p><p class="muted" id="live-ontology" hidden></p>
    </section><p id="notice" class="notice" role="status" hidden></p>`;
    board = main.querySelector("#live-board");
    const {panel, detail} = attemptMatrix(run, "live");
    board.after(panel, detail, caseExplorer(run, "live"));
  }
  main.querySelector(".instrument-matrix").updateMatrix(run.attempts || [], run.summary);
  main.querySelector(".case-explorer").updateAttempts(run.attempts || []);
  board.querySelector("#live-percent").textContent = run.done + " / " + run.total;
  const status = board.querySelector("#live-status");
  if (status.textContent !== run.state) status.innerHTML = stateBadge(run.state);
  board.querySelector("#live-total").value = run.done;
  board.querySelector("#live-count").textContent = `Executed ${run.execution_done ?? run.done} of ${run.total} · Finalized ${run.done} · Observer pending ${run.observer_pending ?? 0}`;
  const ontology = board.querySelector("#live-ontology");
  ontology.hidden = !run.ontology;
  if (run.ontology) ontology.textContent = `Ontology ${run.ontology.state} · ${run.ontology.detail || "Candidate snapshot recorded"}`;
  board.querySelector("#live-report").hidden = !finished;
  const notice = main.querySelector("#notice");
  notice.hidden = true;
  if (!finished) tick = setTimeout(refresh, 750);
  async function refresh() {
    try { await live(token, id); }
    catch (failure) {
      if (token !== sequence) return;
      error(failure.message);
      tick = setTimeout(refresh, 2000);
    }
  }
}

async function history(token) {
  const rows = await api("runs");
  if (token !== sequence) return;
  main.innerHTML = heading("Run history", "Find past benchmarks and open their reports.") + `
    <section class="panel"><div class="section-head"><h2>Runs <span class="count">${rows.length}</span></h2><a class="btn" href="#start">＋ New run</a></div>
    ${rows.length ? '<label for="run-search">Find a run</label><input id="run-search" type="search" placeholder="Model, provider, status, or run ID"><ul class="history-list"></ul><p class="muted" id="no-runs" hidden>No matching runs.</p>' : "<p>There are no runs yet.</p>"}</section>`;
  if (!rows.length) return;
  const search = main.querySelector("#run-search");
  function display() {
    const query = search.value.trim().toLowerCase();
    const matches = rows.filter(run => [run.model, run.provider, run.state, run.id, run.judge_model].join(" ").toLowerCase().includes(query));
    main.querySelector("#no-runs").hidden = Boolean(matches.length);
    main.querySelector(".history-list").innerHTML = matches.map(run => `
      <li><a href="#${liveStates.includes(run.state) ? "live" : "report"}/${e(run.id)}">
        <div class="history-model"><strong>${e(run.model)}</strong><span>${e(providerLabels[run.provider] || run.provider)} · ${e(run.id)}</span></div>
        <span class="history-date mono">${e(run.created)} UTC</span>
        ${stateBadge(run.state)}<span class="history-arrow" aria-hidden="true">→</span>
      </a></li>`).join("");
  }
  search.addEventListener("input", display);
  display();
}

function score(track) {
  if (!track) return "—";
  const percentage = Math.round(track.stable / track.planned * 100);
  const coverage = track.eligible === track.planned ? "" :
    `<span class="muted">${track.eligible}/${track.planned} scored</span>`;
  return `<div class="score"><strong>${percentage}%</strong> <span class="muted">${track.stable}/${track.planned} stable</span>
    <meter min="0" max="100" value="${percentage}" aria-label="${e(track.label)} stable rate"></meter>${coverage}</div>`;
}

function ontologyReport(run) {
  const build = run.ontology;
  if (!build) return "";
  const coverage = build.coverage || { found: [], missing: [] };
  return `<section class="panel top-gap"><h2>Candidate-built NVIDIA ontology</h2>
    ${metrics([[build.state, "Build status"], [build.terms?.length ?? "—", "Glossary terms"],
      [build.compile_seconds ?? "—", "Compilation seconds"], [coverage.found.length, "Required mappings found"],
      [coverage.relationships_found?.length ?? "—", "Expected relationships found"]])}
    ${build.detail ? `<p>${e(build.detail)}</p>` : ""}${coverage.missing.length
      ? `<p><strong>Missing mappings:</strong> ${e(coverage.missing.map(pair => pair.join(".")).join(", "))}</p>` : ""}
    ${coverage.relationships_missing?.length
      ? `<p><strong>Missing relationships:</strong> ${e(coverage.relationships_missing.map(pair => pair.join(" ↔ ")).join(", "))}</p>` : ""}
    <a class="btn secondary" href="/api/runs/${e(run.id)}/ontology.json">Download ontology snapshot ↓</a></section>`;
}
async function report(token, id) {
  const run = await api("runs/" + encodeURIComponent(id) + "?attempts=1");
  if (token !== sequence) return;
  const times = run.results.filter(result => ["pass", "fail"].includes(result.status)).map(result => result.seconds).sort((a, b) => a - b);
  const p95 = times.length ? times[Math.ceil(times.length * 0.95) - 1] + " s" : "—";
  const candidateCalls = run.results.flatMap(row => row.usage).filter(item => item.role !== "judge");
  const costs = candidateCalls.map(item => item.cost_usd).filter(value => typeof value === "number");
  const count = run.summary.reduce((sum, item) => sum + item.stable, 0);
  main.innerHTML = heading("Result report", `${run.model} · ${run.provider} · ${run.id} · ${run.scoring}`) +
    `<div class="report-meta">${stateBadge(run.state)}
      ${run.judge_model ? `<span><strong>Judge</strong> ${e(run.judge_model)} · ${e(run.judge_provider)}</span>` : ""}
      ${run.parallelism ? `<span>${run.parallelism} parallel workers</span>` : ""}
    </div>` +
    metrics([[count, "Stable cases"], [run.done + "/" + run.total, "Processed attempts"], [p95, "p95 candidate execution"], [costs.length && costs.length === candidateCalls.length ? "$" + costs.reduce((a, b) => a + b, 0).toFixed(4) : "—", "Candidate API cost (attempts)"]]) + `
    <section class="panel"><div class="section-head"><h2>Results by test area</h2><a href="/api/runs/${e(id)}/report.md" class="btn secondary">Download Markdown ↓</a></div>
      ${table("Benchmark results", ["Test area", "Stable rate", "Planned cases", "Failed attempts", "Skipped", "Blocked", "Errors"], run.summary.map(track => [
        e(track.label), score(track), track.planned, track.fail, track.skipped, track.blocked, track.error,
      ]))}
    </section>${ontologyReport(run)}`;
  if (run.attempts?.length) {
    const {panel, detail} = attemptMatrix(run, "report");
    main.append(panel, detail);
    panel.updateMatrix(run.attempts, run.summary);
  }
  main.append(caseExplorer(run, "report"));
}

async function compare(token) {
  const recent = (await api("runs")).filter(run => run.state === "completed" &&
    run.plan === meta.version && run.scoring === meta.scoring);
  if (token !== sequence) return;
  const groups = new Map();
  for (const run of recent) {
    if (!run.judge_model) continue;
    const areas = (run.track_plan || []).map(track => meta.tracks[track] || track).join(", ");
    const judge = `${run.judge_model} · ${run.judge_provider} · ${areas}`;
    if (!groups.has(judge)) groups.set(judge, []);
    const candidates = groups.get(judge);
    if (!candidates.some(other => other.provider === run.provider && other.model === run.model)) candidates.push(run);
  }
  main.innerHTML = heading("Compare models", "Stable rates use all planned cases. Use the scored count to spot incomplete runs.") +
    `<section class="panel"><h2>Stable cases by test area</h2>${groups.size
      ? '<label for="compare-judge">Judge and test areas</label><select id="compare-judge"></select><div id="comparison-results"></div>'
      : '<div class="empty"><p>Complete a benchmark run to compare results here.</p><a href="#start" class="btn">New run →</a></div>'}</section>`;
  if (!groups.size) return;
  const picker = document.querySelector("#compare-judge");
  picker.replaceChildren(...[...groups.keys()].map(judge => new Option(judge, judge)));
  let requestId = 0;
  async function display() {
    const currentRequest = ++requestId;
    const target = document.querySelector("#comparison-results");
    target.textContent = "Loading results…";
    try {
      const confirmed = await Promise.all(groups.get(picker.value).map(run => api("runs/" + encodeURIComponent(run.id) + "?detail=summary")));
      if (token !== sequence || currentRequest !== requestId) return;
      const areas = new Map(confirmed.flatMap(run => run.summary.map(track => [track.track, track.label])));
      target.innerHTML = table("Model comparison", ["Test area", ...confirmed.map(run => `${run.model} · ${run.provider}`)], Array.from(areas, ([key, label]) => [
        e(label), ...confirmed.map(run => score(run.summary.find(track => track.track === key))),
      ]));
    } catch (failure) {
      if (token === sequence && currentRequest === requestId) target.textContent = failure.message;
    }
  }
  picker.onchange = display;
  await display();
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
    ${table(sqlName, sqlView.columns, sqlView.rows.map(row => row.map(e)))}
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
    const header = doc.type === "Email" ? [
      ["From", doc.sender], ["To", doc.recipients.join(", ")], ["Cc", doc.cc.join(", ")],
      ["Sent", doc.sent_at], ["In reply to", doc.in_reply_to],
    ].filter(([, value]) => value).map(([label, value]) => `${label}: ${value}`).join("\n") + "\n\n" : "";
    main.innerHTML += `<div class="grid document-grid"><section class="panel"><h2>Original documents</h2><label>Search documents
    <input id="doc-search" type="search" value="${e(documentQuery)}" placeholder="Email, SOP, or order reference"></label>
    <div id="catalog" class="catalog"></div></section><section class="panel document-reader" id="document-reader" tabindex="-1">
    <span class="document-type">${e(doc.type)}</span><h2>${e(doc.title)}</h2>
    <p class="mono muted">${e(doc.id)} · v${e(doc.version)} · effective ${e(doc.effective)}</p><pre class="preview">${e(header + doc.body)}</pre>
    </section></div>`;
    function catalog(query) {
      const matches = data.documents.filter(item => [
        item.id, item.type, item.title, item.order, item.sender, ...(item.recipients || []), ...(item.cc || []),
      ].join(" ").toLowerCase().includes(query.toLowerCase()));
      const container = document.querySelector("#catalog");
      container.innerHTML = matches.map(item => `<button class="document-link" data-doc="${e(item.id)}" ${item.id === doc.id ? 'aria-current="true"' : ""}>
        <strong>${e(item.title)}</strong><span>${e(item.type)} · ${e(item.id)}</span></button>`).join("") || '<p class="muted">No matching documents.</p>';
      container.querySelectorAll("button").forEach(button => button.onclick = async () => {
        docId = button.dataset.doc;
        const scroll = container.scrollTop;
        try {
          await testData(token);
          if (token !== sequence) return;
          main.querySelector("#catalog").scrollTop = scroll;
          main.querySelector("#document-reader").focus();
        } catch (failure) { error(failure.message); }
      });
    }
    catalog(documentQuery);
    document.querySelector("#doc-search").oninput = event => {
      documentQuery = event.target.value;
      catalog(documentQuery.trim());
    };
  } else {
    main.innerHTML += `<section class="panel"><h2>ERP fixture records</h2><label>Search records
    <input id="erp-search" type="search" placeholder="Order, customer, or invoice number"></label><div id="erp-list"></div></section>`;
    function records(query) {
      const matches = data.erp.filter(item => `${item.id} ${item.order} ${item.customer} ${item.type}`.toLowerCase().includes(query.toLowerCase()));
      document.querySelector("#erp-list").innerHTML = table("Business Central fixture records", ["Record", "Type", "Order", "Customer", "Item", "Quantity", "Net EUR"],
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
  main.innerHTML = heading("Settings", "Manage the default judge, provider keys and integrations.") +
    `<form id="integrations" class="stack"><details class="panel fold"><summary>Data integrations</summary><div class="run-roles">${[["bc", "Business Central", "BC_MCP_TOKEN"], ["ao", "NVIDIA Auto Ontology", ""]].map(([key, title, env]) => `
    <section><h2>${title}</h2><label class="toggle"><input type="checkbox" name="${key}_enabled"
    ${settings[key + "_enabled"] ? "checked" : ""}> Enable integration</label>
    ${key === "ao" ? "<p>The selected candidate builds a fresh ontology during each benchmark run.</p>" : `<label>MCP endpoint<input type="url" name="${key}_url" value="${e(settings[key + "_url"])}" placeholder="https://example.com/mcp"></label>
    <label>Read tool names, comma-separated<input name="${key}_tools" value="${e(settings[key + "_tools"])}"></label>
    <p class="muted">The optional bearer token uses <code>${env}</code> below.</p>
    <button type="button" class="btn secondary" data-check="${key}">Check saved connection</button>`}
    </section>`).join("")}</div></details>
    <details class="panel fold"><summary>Default judge</summary>
      <label for="default-judge-provider">Provider</label>
      <select id="default-judge-provider" name="default_judge_provider"><option value="">No default</option>${providerOptions()}</select>
      <label for="default-judge-model">Model</label>
      <select id="default-judge-model" name="default_judge_model" disabled aria-describedby="default-judge-status"></select>
      <p class="muted model-status" id="default-judge-status" role="status"></p>
    </details>
    <details class="panel fold" open><summary>API keys and tokens</summary>
      ${Object.entries(settings.credentials).map(([name, configured]) => `<label>${e(name)}
      <input type="password" data-credential="${e(name)}" autocomplete="new-password" placeholder="${configured ? "Configured · enter to replace" : "Not configured"}"></label>
      ${configured ? `<label class="toggle"><input type="checkbox" data-clear="${e(name)}"> Remove saved value</label>` : ""}`).join("")}
    </details><details class="panel fold"><summary>Local model runtime</summary>
      <label>Ollama model to install<select id="ollama-name">
      <option value="qwen3:4b">Qwen3 4B · 2025-04-29</option>
      <option value="gemma3:4b">Gemma 3 4B · 2025-03-12</option>
      <option value="llama3.2:3b">Llama 3.2 3B · 2024-09-25</option>
      <option value="qwen2.5:1.5b">Qwen2.5 1.5B · 2024-09-19</option></select></label>
      <div class="settings-actions"><button type="button" class="btn secondary" id="pull-model">Install local model</button>
      <button type="button" class="btn secondary" id="prepare-ontology">Prepare embedding model</button>
      <button type="button" class="btn secondary" id="refresh-infra">Refresh status</button></div>
      <p class="muted">All ontology builds use the same local embedding model. The selected candidate model creates the glossary.</p>
      <p id="infra-status" class="notice" role="status"></p></details><div class="settings-actions"><button class="btn" type="submit">Save settings</button></div>
    <p id="notice" class="notice" role="status" hidden></p></form>`;
  const form = document.querySelector("#integrations");
  const { default_judge_provider: defaultProvider, default_judge_model: defaultModel } = form.elements;
  const savedProvider = settings.default_judge_provider;
  defaultProvider.value = (meta.configured_providers || []).includes(savedProvider) ? savedProvider : "";
  let editedDefault = false;
  defaultProvider.addEventListener("change", () => { editedDefault = true; });
  defaultModel.addEventListener("input", () => { editedDefault = true; });
  modelDropdown(defaultProvider, defaultModel, document.querySelector("#default-judge-status"), settings.default_judge_model);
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
    if (editedDefault) {
      if (defaultProvider.value && !defaultModel.value) return error("Choose a model for the default judge.");
      values.default_judge_model = defaultModel.value;
    } else {
      delete values.default_judge_provider;
      delete values.default_judge_model;
    }
    for (const key of ["bc", "ao"]) values[key + "_enabled"] = form.elements[key + "_enabled"].checked;
    values.credentials = Object.fromEntries([...form.querySelectorAll("[data-credential]")].filter(input => input.value)
      .map(input => [input.dataset.credential, input.value]));
    form.querySelectorAll("[data-clear]:checked").forEach(input => { values.credentials[input.dataset.clear] = null; });
    try { await api("settings", values); meta = await api("meta"); await integrations(token); if (token === sequence) error("Settings saved."); }
    catch (failure) { error(failure.message); }
  };
  form.querySelectorAll("[data-check]").forEach(button => button.onclick = async () => {
    try {
      const result = await api("integrations/check", { integration: button.dataset.check });
      error("Tools found: " + result.tools.map(tool => tool.name).join(", "));
    } catch (failure) { error(failure.message); }
  });
}

const routes = { start, live, history, report, attempt: attemptDetail, compare, data: testData, settings: integrations };
async function navigate(event) {
  clearTimeout(tick);
  const token = ++sequence;
  const [route, id, ...args] = location.hash.slice(1).split("/");
  activeView = Object.hasOwn(routes, route) ? route : "start";
  const navSection = activeView === "attempt" ? (args[2] === "live" ? "live" : "history")
    : activeView === "report" ? "history" : activeView;
  document.querySelectorAll("aside nav a").forEach(link => {
    if (link.hash === "#" + navSection) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  try {
    meta ||= await api("meta");
    if (token !== sequence) return;
    await routes[activeView](token, id, ...args);
    if (token === sequence && (event || args[0] === "cases")) {
      const cases = (activeView === "live" || activeView === "report") && args[0] === "cases"
        ? main.querySelector(".case-explorer") : null;
      if (cases) {
        cases.tabIndex = -1;
        cases.focus();
        cases.scrollIntoView({block: "start"});
      } else {
        main.focus({ preventScroll: true });
        window.scrollTo(0, 0);
      }
    }
  } catch (failure) { if (token === sequence) error(failure.message); }
}
document.querySelector(".skip-link").addEventListener("click", event => {
  event.preventDefault();
  main.focus();
});
window.addEventListener("hashchange", navigate);
navigate();
