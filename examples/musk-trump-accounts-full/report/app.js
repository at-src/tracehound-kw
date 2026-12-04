/*
 * tracehound report: builds the report sections from data.js (Requirements 28.1-28.11, 49.12-49.14).
 *
 * window.TRACEHOUND_DATA is report.json as exported; window.TRACEHOUND_VIEW
 * holds every section's number, title and sentences, filled from text.json
 * when the site was built, with the table layouts. Everything is inserted
 * with textContent; links are only http and https, with rel noopener
 * noreferrer, or the local saved copies under articles/. No network access.
 */
(function () {
  "use strict";

  var DATA = window.TRACEHOUND_DATA || {};
  var VIEW = window.TRACEHOUND_VIEW || { sections: [], labels: {} };
  var L = VIEW.labels || {};
  var DOCS = {};
  var SOURCE_NAMES = {};

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }

  function fill(template, values) {
    return String(template || "").replace(/\{(\w+)\}/g, function (all, name) {
      return Object.prototype.hasOwnProperty.call(values, name) ? String(values[name]) : all;
    });
  }

  function safeUrl(url) {
    if (typeof url !== "string" || !/^https?:\/\/[^\s\u0000-\u001f\u007f]+$/i.test(url)) { return null; }
    try {
      var parsed = new URL(url);
      return (parsed.protocol === "http:" || parsed.protocol === "https:") && parsed.host ? url : null;
    } catch (e) {
      return null;
    }
  }

  function safeReader(path) {
    return window.TRACEHOUND_READER === true && typeof path === "string" && /^articles\/[A-Za-z0-9_-]+\.html$/.test(path) ? path : null;
  }

  function externalLink(url, text) {
    var href = safeUrl(url);
    if (!href) { return null; }
    var a = el("a", "external", text);
    a.setAttribute("href", href);
    a.setAttribute("rel", "noopener noreferrer");
    return a;
  }

  function readerLink(path, text) {
    var href = safeReader(path);
    if (!href) { return null; }
    var a = el("a", "reader", text);
    a.setAttribute("href", href);
    return a;
  }

  function int(n) {
    return Number(n).toLocaleString("en-US");
  }

  // Whole percentage of two non-negative integers, rounded half up, as in report/findings.py.
  function percent(count, base) {
    return Math.floor((200 * count + base) / (2 * base));
  }

  // A score with two decimals, rounded half away from zero on its shortest decimal form.
  function score(value) {
    if (value === null || value === undefined || isNaN(Number(value))) { return L.not_measured; }
    var v = Number(value);
    var neg = v < 0;
    var text = Math.abs(v).toString();
    if (text.indexOf("e") >= 0) { text = Math.abs(v).toFixed(20); }
    var parts = text.split(".");
    var frac = (parts[1] || "") + "000";
    var digits = parseInt(parts[0] + frac.slice(0, 2), 10) + (frac.charAt(2) >= "5" ? 1 : 0);
    var out = String(digits);
    while (out.length < 3) { out = "0" + out; }
    out = out.slice(0, -2) + "." + out.slice(-2);
    return neg && digits !== 0 ? "-" + out : out;
  }

  function share(count, base) {
    if (count === null || count === undefined || base === null || base === undefined) { return L.empty; }
    if (!base) { return fill(L.share_no_base, { count: int(count), base: int(base) }); }
    return fill(L.share, { count: int(count), base: int(base), percent: percent(count, base) });
  }

  function plain(value) {
    if (value === null || value === undefined || value === "") { return L.empty; }
    if (value === true) { return L.yes; }
    if (value === false) { return L.no; }
    if (Array.isArray(value)) { return value.map(plain).join(", "); }
    return String(value);
  }

  function sourceName(key) {
    return SOURCE_NAMES[key] || key || L.unknown;
  }

  function openInGraph(id) {
    var graph = window.TracehoundGraph;
    if (!graph || typeof graph.openDocument !== "function" || !id) { return null; }
    var button = el("button", "open-graph", L.open_in_graph);
    button.type = "button";
    button.addEventListener("click", function () {
      graph.openDocument(id);
      var target = document.getElementById("s-citation_graph");
      if (target && target.scrollIntoView) { target.scrollIntoView(); }
    });
    return button;
  }

  // A document card: full headline, source and date, summary, saved copy, original and open-in-graph.
  function docCard(item) {
    var id = typeof item === "string" ? item : (item && item.id);
    var doc = (id && DOCS[id]) || (item && typeof item === "object" ? item : { id: id });
    var card = el("div", "doc");
    card.appendChild(el("p", "doc-headline", doc.headline || L.untitled));
    var meta = [sourceName(doc.source)];
    if (doc.date) { meta.push(doc.date + (doc.date_estimated || doc.estimated ? " (" + L.estimated + ")" : "")); }
    if (doc.access === "archived") { meta.push(L.archived); }
    card.appendChild(el("p", "doc-meta", meta.join(", ")));
    if (doc.summary) { card.appendChild(el("p", "doc-summary", doc.summary)); }
    var links = el("p", "doc-links");
    [readerLink(doc.reader, L.read_saved), externalLink(doc.url, L.original), openInGraph(id)].forEach(function (n) {
      if (n) { links.appendChild(n); links.appendChild(document.createTextNode(" ")); }
    });
    if (links.childNodes.length) { card.appendChild(links); }
    return card;
  }

  function cell(row, col) {
    var td = el("td", "k-" + col.kind);
    var value = row[col.field];
    switch (col.kind) {
      case "int":
        td.textContent = value === null || value === undefined ? L.empty : int(value);
        break;
      case "score":
        td.textContent = value === null || value === undefined ? L.not_measured : score(value);
        break;
      case "share":
        td.textContent = share(value, row[col.base]);
        break;
      case "quoted":
        td.textContent = value === null || value === undefined ? L.empty : "\"" + value + "\"";
        break;
      case "region":
        td.textContent = value === null || value === undefined || value === "" ? L.unknown : String(value);
        break;
      case "bool":
        td.textContent = plain(value);
        break;
      case "bar":
        var bar = el("span", "bar");
        bar.style.width = Math.max(1, Math.round(100 * Number(value || 0) / (col.max || 1))) + "%";
        td.appendChild(bar);
        td.appendChild(el("span", "bar-value", int(value || 0)));
        break;
      case "doc":
        td.appendChild(docCard(value));
        break;
      default:
        td.textContent = plain(value);
    }
    return td;
  }

  function tableRows(key, spec) {
    if (spec.rows) { return spec.rows; }
    var section = (DATA.sections || {})[key] || {};
    if (!spec.part || spec.part === section.part) { return section.rows || []; }
    return ((section.parts || {})[spec.part] || {}).rows || [];
  }

  function renderTable(key, spec) {
    var rows = tableRows(key, spec);
    var wrap = el("div", "table-wrap");
    if (!rows.length) { return wrap; }
    var columns = spec.columns.map(function (c) {
      if (c.kind !== "bar") { return c; }
      var max = 0;
      rows.forEach(function (r) { max = Math.max(max, Number(r[c.field] || 0)); });
      return { field: c.field, kind: c.kind, label: c.label, max: max };
    });
    var tableEl = el("table");
    var head = el("tr");
    columns.forEach(function (c) { head.appendChild(el("th", null, c.label)); });
    var thead = el("thead");
    thead.appendChild(head);
    tableEl.appendChild(thead);
    var body = el("tbody");
    rows.forEach(function (r) {
      var tr = el("tr");
      columns.forEach(function (c) { tr.appendChild(cell(r, c)); });
      body.appendChild(tr);
    });
    tableEl.appendChild(body);
    wrap.appendChild(tableEl);
    return wrap;
  }

  function renderGraph(box, b) {
    var holder = el("div", "graph-holder");
    box.appendChild(holder);
    var graph = window.TracehoundGraph;
    if (graph && typeof graph.render === "function") {
      graph.render(holder, DATA, {});
    } else {
      holder.appendChild(el("p", "note", b.missing));
    }
  }

  function renderBlock(key, b) {
    var box = el("div", "block");
    if (b.heading) { box.appendChild(el("h3", null, b.heading)); }
    (b.sentences || []).forEach(function (s) { box.appendChild(el("p", null, s)); });
    if (b.kind === "findings") {
      (b.findings || []).forEach(function (f) {
        var item = el("div", "finding");
        item.appendChild(el("h4", null, f.title));
        (f.details || []).forEach(function (d) { item.appendChild(el("p", null, d)); });
        box.appendChild(item);
      });
    }
    if (b.items && b.items.length) {
      var list = el("ul");
      b.items.forEach(function (i) { list.appendChild(el("li", null, i)); });
      box.appendChild(list);
    }
    if (b.kind === "graph") { renderGraph(box, b); }
    if (b.docs && b.docs.length) {
      var docs = el("div", "docs");
      b.docs.forEach(function (d) { docs.appendChild(docCard(d)); });
      box.appendChild(docs);
    }
    if (b.table) { box.appendChild(renderTable(key, b.table)); }
    if (b.kind === "documents") {
      var holder = el("div", "documents-holder");
      box.appendChild(holder);
      if (window.TracehoundDocuments && typeof window.TracehoundDocuments.render === "function") {
        window.TracehoundDocuments.render(holder, DATA, b, api);
      }
    }
    return box;
  }

  function build() {
    var rows = ((DATA.sections || {}).documents || {}).rows || [];
    rows.forEach(function (r) {
      if (r.id) { DOCS[r.id] = r; }
      if (r.source) { SOURCE_NAMES[r.source] = r.source_name || r.source; }
    });
    var sections = (DATA.sections || {});
    document.title = VIEW.title || document.title;
    var title = document.getElementById("page-title");
    if (title) { title.textContent = VIEW.title || ""; }
    var runLine = document.getElementById("page-run");
    if (runLine) { runLine.textContent = VIEW.run_line || ""; }
    var main = document.getElementById("report");
    var toc = document.getElementById("toc");
    var tocList = el("ul", "toc-list");
    if (toc) { toc.appendChild(el("h2", null, L.contents)); toc.appendChild(tocList); }
    (VIEW.sections || []).forEach(function (sec) {
      if (!Object.prototype.hasOwnProperty.call(sections, sec.key)) { return; }
      var section = el("section", "section");
      section.id = "s-" + sec.key;
      section.appendChild(el("h2", null, sec.number + ". " + sec.title));
      (sec.blocks || []).forEach(function (b) { section.appendChild(renderBlock(sec.key, b)); });
      main.appendChild(section);
      var li = el("li");
      var a = el("a", null, sec.number + ". " + sec.title);
      a.setAttribute("href", "#s-" + sec.key);
      li.appendChild(a);
      tocList.appendChild(li);
    });
  }

  var api = {
    el: el, fill: fill, safeUrl: safeUrl, safeReader: safeReader, externalLink: externalLink,
    readerLink: readerLink, openInGraph: openInGraph, int: int, percent: percent, score: score,
    sourceName: sourceName, labels: L
  };
  window.TracehoundApp = api;

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", build);
  } else {
    build();
  }
})();
