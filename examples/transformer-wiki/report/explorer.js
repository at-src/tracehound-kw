// The graph explorer page. The engine runs in worker.js; this page sends statements and shows results.
// Every value from the graph is shown with textContent, never as HTML.
"use strict";

(function () {
  const $ = (id) => document.getElementById(id);
  const INTEGER_PARAMS = new Set(["limit", "min_n", "k"]);
  const DEFAULT_LIMIT = 100;

  let worker = null;
  let queries = [];
  let pending = null;   // id of the statement that is running
  let nextId = 1;

  function status(text) { $("status").textContent = text; }

  function setRunning(running) {
    $("running").hidden = !running;
    $("run-saved").disabled = running;
    $("run-free").disabled = running;
  }

  function show(id, visible) { $(id).hidden = !visible; }

  function cellText(value) {
    if (value === null || value === undefined) return "";
    if (typeof value === "object") return JSON.stringify(value);
    return String(value);
  }

  function renderEnvelope(envelope) {
    show("result-section", true);
    const table = $("result-table");
    table.replaceChildren();
    $("result-error").textContent = "";
    $("result-summary").textContent = "";
    if (envelope.error) {
      $("result-error").textContent = envelope.error;
      return;
    }
    const columns = envelope.columns || [];
    const rows = envelope.rows || [];
    $("result-summary").textContent = rows.length === 1 ? "1 row" : `${rows.length} rows`;
    if (!columns.length) return;
    const t = document.createElement("table");
    const head = t.createTHead().insertRow();
    for (const column of columns) {
      const th = document.createElement("th");
      th.scope = "col";
      th.textContent = column;
      head.appendChild(th);
    }
    const body = t.createTBody();
    for (const row of rows) {
      const tr = body.insertRow();
      for (const column of columns) tr.insertCell().textContent = cellText(row[column]);
    }
    table.appendChild(t);
  }

  function renderParams(query) {
    const box = $("params");
    box.replaceChildren();
    for (const name of query.params) {
      const label = document.createElement("label");
      label.htmlFor = `param-${name}`;
      label.textContent = `$${name}`;
      const input = document.createElement("input");
      input.id = `param-${name}`;
      input.dataset.param = name;
      input.type = INTEGER_PARAMS.has(name) ? "number" : "text";
      if (name === "limit") input.value = String(DEFAULT_LIMIT);
      box.append(label, input);
    }
    $("saved-header").textContent = query.header;
    $("saved-text").textContent = query.text;
  }

  function readParams() {
    const params = {};
    for (const input of $("params").querySelectorAll("input[data-param]")) {
      const name = input.dataset.param;
      const raw = input.value.trim();
      if (raw === "") params[name] = null;
      else if (INTEGER_PARAMS.has(name)) params[name] = Number.parseInt(raw, 10);
      else params[name] = raw;
    }
    return params;
  }

  function run(statement, params) {
    if (!worker || pending !== null) return;
    pending = nextId++;
    setRunning(true);
    status("Running.");
    worker.postMessage({ type: "run", id: pending, statement, params });
  }

  function startWorker(reason) {
    if (worker) worker.terminate();
    pending = null;
    setRunning(false);
    show("saved-section", false);
    show("free-section", false);
    status(reason || "Starting the engine.");
    try {
      worker = new Worker("worker.js", { type: "module" });
    } catch (err) {
      status(`The engine worker could not start: ${String(err && err.message || err)}`);
      return;
    }
    worker.onmessage = (event) => onMessage(event.data || {});
    worker.onerror = (event) => {
      status(`The engine worker failed: ${event.message || "unknown error"}`);
    };
    worker.postMessage({ type: "load" });
  }

  function onMessage(message) {
    switch (message.type) {
      case "progress":
        status(message.text);
        break;
      case "loaded":
        queries = message.queries || [];
        fillSaved();
        show("saved-section", queries.length > 0);
        show("free-section", true);
        status(`Loaded ${message.nodes} nodes and ${message.relationships} relationships from graph.json` +
               (message.skipped ? `; ${message.skipped} relationships could not be placed.` : "."));
        break;
      case "unavailable":
        status(message.error);
        break;
      case "result":
        if (message.id !== pending) break;
        pending = null;
        setRunning(false);
        status("Done.");
        renderEnvelope(message.envelope || {});
        break;
      case "trap":
        renderEnvelope({ error: `The engine stopped with an internal error: ${message.error}` });
        startWorker("The engine stopped with an internal error. Starting a new engine and loading the graph again.");
        break;
      default:
        break;
    }
  }

  function fillSaved() {
    const select = $("saved");
    select.replaceChildren();
    queries.forEach((query, index) => {
      const option = document.createElement("option");
      option.value = String(index);
      option.textContent = query.name;
      select.appendChild(option);
    });
    if (queries.length) renderParams(queries[0]);
  }

  function init() {
    if (window.location.protocol === "file:") {
      status("This page was opened from disk. Run tracehound serve <run> and open the address it prints.");
      return;
    }
    $("saved").addEventListener("change", () => renderParams(queries[Number($("saved").value)]));
    $("run-saved").addEventListener("click", () => {
      const query = queries[Number($("saved").value)];
      if (query) run(query.text, readParams());
    });
    $("run-free").addEventListener("click", () => {
      const raw = $("cypher-params").value.trim();
      let params = null;
      if (raw) {
        try {
          params = JSON.parse(raw);
        } catch (err) {
          renderEnvelope({ error: `The parameters are not valid JSON: ${String(err && err.message || err)}` });
          return;
        }
      }
      run($("cypher").value, params);
    });
    $("stop").addEventListener("click", () => {
      renderEnvelope({ error: "The statement was stopped." });
      startWorker("The statement was stopped. Starting a new engine and loading the graph again.");
    });
    startWorker();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
