// The explorer's engine worker: Relate's WebAssembly build in a dedicated module worker with an
// in-memory store holding a copy of the run's graph.json. Every statement runs against that copy only.
//
// Messages in:  {type: "load"}                         load explorer-queries.json and graph.json
//               {type: "run", id, statement, params}   run one statement
// Messages out: {type: "progress", text}
//               {type: "loaded", nodes, relationships, skipped, queries}
//               {type: "unavailable", error}           the engine or the data could not be loaded
//               {type: "result", id, envelope}         the statement's envelope (error string inside on failure)
//               {type: "trap", id, error}              the engine crashed; the page starts a new worker
"use strict";

const ENGINE_DIR = "vendor/relate/";
const QUERIES_URL = "explorer-queries.json";
const GRAPH_URL = "graph.json";

const at = (path) => new URL(path, self.location.href).href;

let isWasmTrap = () => false;

const engine = (async () => {
  const relate = await import(at(ENGINE_DIR + "relate.js"));
  await relate.default({ module_or_path: at(ENGINE_DIR + "relate_bg.wasm") });
  const trap = await import(at(ENGINE_DIR + "trap.js"));
  isWasmTrap = trap.isWasmTrap;
  return new relate.RelateDb();
})();
engine.catch(() => {});  // reported when the page asks to load

function execute(db, statement, params) {
  return JSON.parse(db.execute(statement, params == null ? null : JSON.stringify(params)));
}

function batches(rows, size) {
  const out = [];
  for (let i = 0; i < rows.length; i += size) out.push(rows.slice(i, i + size));
  return out;
}

async function fetchJson(url) {
  const response = await fetch(at(url), { cache: "no-cache" });
  if (!response.ok) throw new Error(`${url}: ${response.status} ${response.statusText}`);
  return response.json();
}

// The same grouping as tracehound/report/explorer.py: one loading statement per (start label, end label).
function loadGraph(db, bundle, graph) {
  const size = bundle.batch_size || 500;
  for (const item of bundle.schema) {
    const envelope = execute(db, item.text, null);
    if (envelope.error) throw new Error(`${item.name}: ${envelope.error}`);
  }
  const nodeRows = (graph.nodes || []).map((n) => ({ label: n.label, properties: n.properties || {} }));
  let nodes = 0;
  for (const rows of batches(nodeRows, size)) {
    const envelope = execute(db, bundle.nodes.text, { rows });
    if (envelope.error) throw new Error(`${bundle.nodes.name}: ${envelope.error}`);
    nodes += envelope.stats.nodes_created || 0;
    self.postMessage({ type: "progress", text: `Loaded ${nodes} of ${nodeRows.length} nodes` });
  }
  const loaders = new Map(bundle.relationships.map((r) => [`${r.from}\u0000${r.to}`, r]));
  const groups = new Map();
  let skipped = 0;
  for (const rel of graph.relationships || []) {
    const loader = loaders.get(`${rel.from_label}\u0000${rel.to_label}`);
    if (!loader) { skipped += 1; continue; }
    if (!groups.has(loader.name)) groups.set(loader.name, { loader, rows: [] });
    groups.get(loader.name).rows.push({ type: rel.type, from_key: rel.from_key, to_key: rel.to_key,
                                        properties: rel.properties || {} });
  }
  let relationships = 0;
  const names = [...groups.keys()].sort();
  for (const name of names) {
    const { loader, rows } = groups.get(name);
    for (const batch of batches(rows, size)) {
      const envelope = execute(db, loader.text, { rows: batch });
      if (envelope.error) throw new Error(`${loader.name}: ${envelope.error}`);
      const created = envelope.stats.relationships_created || 0;
      relationships += created;
      skipped += batch.length - created;
    }
    self.postMessage({ type: "progress", text: `Loaded ${relationships} relationships` });
  }
  return { nodes, relationships, skipped };
}

let ready = null;

self.onmessage = async (event) => {
  const message = event.data || {};
  if (message.type === "load") {
    ready = (async () => {
      let db;
      try {
        db = await engine;
      } catch (err) {
        self.postMessage({ type: "unavailable", error: `The Relate engine could not be loaded from ${ENGINE_DIR}: ${String(err && err.message || err)}` });
        return null;
      }
      try {
        self.postMessage({ type: "progress", text: "Reading graph.json" });
        const [bundle, graph] = await Promise.all([fetchJson(QUERIES_URL), fetchJson(GRAPH_URL)]);
        const counts = loadGraph(db, bundle, graph);
        self.postMessage({ type: "loaded", ...counts, queries: bundle.saved });
        return db;
      } catch (err) {
        if (isWasmTrap(err)) self.postMessage({ type: "trap", id: null, error: String(err && err.message || err) });
        else self.postMessage({ type: "unavailable", error: String(err && err.message || err) });
        return null;
      }
    })();
    return;
  }
  if (message.type === "run") {
    const db = ready ? await ready : null;
    if (!db) {
      self.postMessage({ type: "result", id: message.id,
                         envelope: { columns: [], rows: [], stats: {}, error: "The graph is not loaded." } });
      return;
    }
    try {
      const envelope = execute(db, String(message.statement || ""), message.params || null);
      self.postMessage({ type: "result", id: message.id, envelope });
    } catch (err) {
      if (isWasmTrap(err)) self.postMessage({ type: "trap", id: message.id, error: String(err && err.message || err) });
      else self.postMessage({ type: "result", id: message.id,
                              envelope: { columns: [], rows: [], stats: {}, error: String(err && err.message || err) } });
    }
  }
};
