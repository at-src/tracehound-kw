/*
 * tracehound report: the interactive citation graph (Requirements 28.5, 40.1-40.9).
 *
 * window.TracehoundGraph.render(container, data, options) draws the source view
 * from data.graph_view (positions precomputed by report/layout.py), and
 * window.TracehoundGraph.openDocument(docId) draws the document view of one
 * document from data.sections.documents rows and the document-level citation
 * edges (data.sections.citation_graph rows, or data.citation_edges).
 *
 * Every element is built with createElement/createElementNS and every piece of
 * data is set through textContent or setAttribute; nothing is parsed as HTML
 * and nothing is loaded from the network.
 */
(function () {
  "use strict";

  var SVG_NS = "http://www.w3.org/2000/svg";
  var MAX_HOPS = 6;
  var PAD = 30;
  var uid = 0;

  var WORDS = {
    arrows: "Arrows",
    ties: "Ties",
    pick: "Select a node to list its ties.",
    cites: "Cites {label} in {count} {noun}",
    citedBy: "Cited by {label} in {count} {noun}",
    unnamedOut: "Unnamed sources in {count} {noun}",
    unnamedIn: "{label} in {count} {noun}",
    noGraph: "This report has no citation graph.",
    noDocument: "This document is not in the report.",
    back: "Source view",
    upstream: "Upstream, {hops} {hopNoun}",
    downstream: "Downstream, {hops} {hopNoun}",
    selected: "Selected",
    hop: ["hop", "hops"],
    direct: "Cited directly by {count} of {others} other {documents}",
    total: "Reached along citations by {count} of {others} other {documents}",
    readSaved: "Read saved copy",
    original: "Original",
    noun: ["document", "documents"]
  };

  var SHAPES = { in_corpus: "circle", outside: "square", primary: "diamond", unnamed: "triangle" };
  var FILLS = { outside: "#bbbbbb", primary: "#e0e0e0", unnamed: "#ffffff" };

  var state = { container: null, data: null, options: {}, words: WORDS };

  function fmt(template, values) {
    return String(template).replace(/\{(\w+)\}/g, function (all, key) {
      return Object.prototype.hasOwnProperty.call(values, key) ? String(values[key]) : all;
    });
  }

  function words(options, data) {
    var out = {};
    var key;
    for (key in WORDS) { out[key] = WORDS[key]; }
    var nouns = data && data.run && data.run.nouns && data.run.nouns.document;
    if (nouns && nouns.length === 2) { out.noun = [String(nouns[0]), String(nouns[1])]; }
    var given = (options && options.text) || {};
    for (key in given) { if (Object.prototype.hasOwnProperty.call(out, key)) { out[key] = given[key]; } }
    return out;
  }

  function plural(pair, count) { return count === 1 ? pair[0] : pair[1]; }

  function html(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }

  function svg(tag, attrs) {
    var node = document.createElementNS(SVG_NS, tag);
    for (var key in attrs) { node.setAttribute(key, String(attrs[key])); }
    return node;
  }

  function clear(node) { while (node.firstChild) { node.removeChild(node.firstChild); } }

  function radius(node) {
    return Math.min(6 + 2 * Math.sqrt(Math.max(node.documents || 0, 0)), 24);
  }

  function shape(node, colour) {
    var r = radius(node);
    var x = node.x;
    var y = node.y;
    var kind = SHAPES[node.kind] || "circle";
    var fill = node.kind === "in_corpus" ? colour : (FILLS[node.kind] || "#cccccc");
    var attrs = { fill: fill, stroke: "#333333", "stroke-width": 1.5, "class": "th-shape th-" + kind };
    var el;
    if (kind === "circle") {
      attrs.cx = x; attrs.cy = y; attrs.r = r;
      el = svg("circle", attrs);
    } else if (kind === "square") {
      attrs.x = x - r; attrs.y = y - r; attrs.width = 2 * r; attrs.height = 2 * r;
      el = svg("rect", attrs);
    } else if (kind === "diamond") {
      attrs.points = [x, y - r, x + r, y, x, y + r, x - r, y].join(" ");
      el = svg("polygon", attrs);
    } else {
      attrs.points = [x, y - r, x + r, y + r * 0.8, x - r, y + r * 0.8].join(" ");
      el = svg("polygon", attrs);
    }
    return el;
  }

  function regionColours(view) {
    var map = {};
    var regions = (view.legend && view.legend.regions) || [];
    for (var i = 0; i < regions.length; i++) {
      map[regions[i].region === null ? "\u0000" : String(regions[i].region)] = regions[i].colour;
    }
    return map;
  }

  function colourOf(map, region) {
    var key = region === null || region === undefined ? "\u0000" : String(region);
    return map[key] || "#999999";
  }

  function legend(view, colours, w) {
    var box = html("div", "th-legend");
    var kinds = (view.legend && view.legend.kinds) || [];
    var regions = (view.legend && view.legend.regions) || [];
    var list = html("ul", "th-legend-kinds");
    kinds.forEach(function (entry) {
      var item = html("li");
      var icon = svg("svg", { width: 18, height: 18, viewBox: "0 0 18 18", "aria-hidden": "true" });
      icon.appendChild(shape({ kind: entry.kind, x: 9, y: 9, documents: 0 }, "#ffffff"));
      item.appendChild(icon);
      item.appendChild(html("span", null, entry.label || entry.kind));
      list.appendChild(item);
    });
    box.appendChild(list);
    var rlist = html("ul", "th-legend-regions");
    regions.forEach(function (entry) {
      var item = html("li");
      var icon = svg("svg", { width: 18, height: 18, viewBox: "0 0 18 18", "aria-hidden": "true" });
      icon.appendChild(svg("circle", { cx: 9, cy: 9, r: 7, fill: colourOf(colours, entry.region),
        stroke: "#333333" }));
      item.appendChild(icon);
      item.appendChild(html("span", null, entry.region === null ? "\u2014" : entry.region));
      rlist.appendChild(item);
    });
    box.appendChild(rlist);
    return box;
  }

  function render(container, data, options) {
    state.container = container;
    state.data = data;
    state.options = options || {};
    state.words = words(state.options, data);
    var w = state.words;
    clear(container);
    var view = data && data.graph_view;
    if (!view || !view.nodes || !view.nodes.length) {
      container.appendChild(html("p", "th-graph-empty", w.noGraph));
      return null;
    }
    uid += 1;
    var markerId = "th-arrow-" + uid;
    var colours = regionColours(view);
    var byId = {};
    view.nodes.forEach(function (n) { byId[n.id] = n; });

    var root = html("div", "th-graph");
    var controls = html("div", "th-graph-controls");
    var toggleLabel = html("label", "th-arrows");
    var toggle = html("input");
    toggle.type = "checkbox";
    toggle.checked = true;
    toggleLabel.appendChild(toggle);
    toggleLabel.appendChild(document.createTextNode(" " + w.arrows));
    controls.appendChild(toggleLabel);
    root.appendChild(controls);

    var body = html("div", "th-graph-body");
    var width = Number(view.width) || 1000;
    var height = Number(view.height) || 700;
    var canvas = svg("svg", {
      viewBox: [-PAD, -PAD, width + 2 * PAD, height + 2 * PAD].join(" "),
      "class": "th-graph-svg", role: "group"
    });
    var defs = svg("defs", {});
    var marker = svg("marker", { id: markerId, viewBox: "0 0 10 10", refX: 10, refY: 5,
      markerWidth: 6, markerHeight: 6, orient: "auto-start-reverse", markerUnits: "strokeWidth" });
    marker.appendChild(svg("path", { d: "M0,0 L10,5 L0,10 z", fill: "#555555" }));
    defs.appendChild(marker);
    canvas.appendChild(defs);

    var edgeLayer = svg("g", { "class": "th-edges" });
    var nodeLayer = svg("g", { "class": "th-nodes" });
    canvas.appendChild(edgeLayer);
    canvas.appendChild(nodeLayer);

    var edgeEls = [];
    (view.edges || []).forEach(function (e) {
      var a = byId[e.from];
      var b = byId[e.to];
      if (!a || !b || e.from === e.to) { edgeEls.push({ edge: e, el: null }); return; }
      var dx = b.x - a.x;
      var dy = b.y - a.y;
      var len = Math.sqrt(dx * dx + dy * dy) || 1;
      var ra = radius(a);
      var rb = radius(b) + 2;
      var line = svg("line", {
        x1: a.x + dx * ra / len, y1: a.y + dy * ra / len,
        x2: b.x - dx * rb / len, y2: b.y - dy * rb / len,
        stroke: "#777777", "stroke-width": e.width || 1, "stroke-opacity": 0.7, "class": "th-edge",
        "marker-end": "url(#" + markerId + ")"
      });
      var tip = svg("title", {});
      tip.textContent = (a.label || a.id) + " \u2192 " + (b.label || b.id) + ": " + e.documents;
      line.appendChild(tip);
      edgeLayer.appendChild(line);
      edgeEls.push({ edge: e, el: line });
    });

    toggle.addEventListener("change", function () {
      edgeEls.forEach(function (item) {
        if (!item.el) { return; }
        if (toggle.checked) { item.el.setAttribute("marker-end", "url(#" + markerId + ")"); }
        else { item.el.removeAttribute("marker-end"); }
      });
    });

    var panel = html("aside", "th-graph-panel");
    panel.setAttribute("aria-live", "polite");
    var selected = null;
    var nodeEls = {};

    function tiesOf(id) {
      var node = byId[id];
      var out = [];
      edgeEls.forEach(function (item) {
        var e = item.edge;
        var count = e.documents;
        var noun = plural(w.noun, count);
        if (e.from === id) {
          var to = byId[e.to];
          var label = to ? (to.label || to.id) : e.to;
          out.push(to && to.kind === "unnamed"
            ? fmt(w.unnamedOut, { label: label, count: count, noun: noun })
            : fmt(w.cites, { label: label, count: count, noun: noun }));
        }
        if (e.to === id && e.from !== id) {
          var from = byId[e.from];
          var flabel = from ? (from.label || from.id) : e.from;
          out.push(node && node.kind === "unnamed"
            ? fmt(w.unnamedIn, { label: flabel, count: count, noun: noun })
            : fmt(w.citedBy, { label: flabel, count: count, noun: noun }));
        }
      });
      return out;
    }

    function showPanel(id) {
      clear(panel);
      if (id === null || !byId[id]) {
        panel.appendChild(html("p", "th-graph-hint", w.pick));
        return;
      }
      var node = byId[id];
      panel.appendChild(html("h3", null, node.label || node.id));
      panel.appendChild(html("p", "th-graph-ties-title", w.ties));
      var list = html("ul", "th-graph-ties");
      tiesOf(id).forEach(function (text) { list.appendChild(html("li", null, text)); });
      panel.appendChild(list);
    }

    function highlight(id) {
      edgeEls.forEach(function (item) {
        if (!item.el) { return; }
        var on = id !== null && (item.edge.from === id || item.edge.to === id);
        item.el.setAttribute("class", "th-edge" + (on ? " th-on" : (id !== null ? " th-dim" : "")));
        item.el.setAttribute("stroke", on ? "#222222" : "#777777");
        item.el.setAttribute("stroke-opacity", on ? 1 : (id !== null ? 0.2 : 0.7));
      });
      for (var key in nodeEls) {
        nodeEls[key].setAttribute("class", "th-node" + (key === selected ? " th-selected" : "")
          + (key === id ? " th-active" : ""));
      }
      showPanel(id);
    }

    function toggleSelect(id) {
      selected = selected === id ? null : id;
      for (var key in nodeEls) { nodeEls[key].setAttribute("aria-pressed", key === selected ? "true" : "false"); }
      highlight(selected);
    }

    view.nodes.forEach(function (n) {
      var g = svg("g", { "class": "th-node", tabindex: 0, role: "button", "aria-pressed": "false" });
      g.setAttribute("aria-label", n.label || n.id);
      g.appendChild(shape(n, colourOf(colours, n.region)));
      var tip = svg("title", {});
      tip.textContent = n.label || n.id;
      g.appendChild(tip);
      var text = svg("text", { x: n.x, y: n.y + radius(n) + 12, "text-anchor": "middle", "font-size": 11,
        "class": "th-node-label" });
      text.textContent = n.label || n.id;
      g.appendChild(text);
      g.addEventListener("mouseenter", function () { highlight(n.id); });
      g.addEventListener("mouseleave", function () { highlight(selected); });
      g.addEventListener("focus", function () { highlight(n.id); });
      g.addEventListener("blur", function () { highlight(selected); });
      g.addEventListener("click", function () { toggleSelect(n.id); });
      g.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter" || ev.key === " " || ev.key === "Spacebar") {
          ev.preventDefault();
          toggleSelect(n.id);
        }
      });
      nodeEls[n.id] = g;
      nodeLayer.appendChild(g);
    });

    body.appendChild(canvas);
    body.appendChild(panel);
    root.appendChild(body);
    root.appendChild(legend(view, colours, w));
    container.appendChild(root);
    showPanel(null);
    return root;
  }

  /* ---------------------------------------------------------------- document view */

  function rowsOf(data, key) {
    var section = data && data.sections && data.sections[key];
    return (section && section.rows) || [];
  }

  function citationEdges(data) {
    var rows = rowsOf(data, "citation_graph");
    if (rows.length && rows[0].from !== undefined) { return rows; }
    return (data && data.citation_edges) || [];
  }

  function hops(start, next) {
    var seen = {};
    seen[start] = 0;
    var frontier = [start];
    var columns = [];
    for (var hop = 1; hop <= MAX_HOPS && frontier.length; hop++) {
      var found = [];
      frontier.forEach(function (id) {
        (next[id] || []).forEach(function (other) {
          if (!Object.prototype.hasOwnProperty.call(seen, other)) {
            seen[other] = hop;
            found.push(other);
          }
        });
      });
      columns.push(found);
      frontier = found;
    }
    return columns;
  }

  function byDateThenId(docs) {
    return function (a, b) {
      var da = (docs[a] && docs[a].date) || "";
      var db = (docs[b] && docs[b].date) || "";
      if (da !== db) {
        if (!da) { return 1; }
        if (!db) { return -1; }
        return da < db ? -1 : 1;
      }
      return a < b ? -1 : (a > b ? 1 : 0);
    };
  }

  function safeReader(path) {
    return window.TRACEHOUND_READER === true && typeof path === "string" && /^articles\/[A-Za-z0-9_-]+\.html$/.test(path);
  }

  function safeOriginal(url) {
    if (typeof url !== "string" || !/^https?:\/\/[^\s\u0000-\u001f\u007f]+$/i.test(url)) { return false; }
    try {
      var parsed = new URL(url);
      return (parsed.protocol === "http:" || parsed.protocol === "https:") && !!parsed.host;
    } catch (e) {
      return false;
    }
  }

  // The base of a document's reach: the other counted documents. Reach rows carry it; a document that is not
  // counted is compared with every counted document.
  function reachBase(r, row, reach) {
    if (r.others !== undefined && r.others !== null) { return Number(r.others); }
    for (var key in reach) {
      if (Object.prototype.hasOwnProperty.call(reach, key) && reach[key].others !== undefined
          && reach[key].others !== null) {
        return Number(reach[key].others) + (row.counted === false ? 1 : 0);
      }
    }
    return null;
  }

  function docBox(id, docs, reach, w, isCentre) {
    var row = docs[id] || { id: id };
    var box = html("article", "th-doc" + (isCentre ? " th-doc-centre" : ""));
    var head = html("h4", "th-doc-headline");
    if (isCentre) {
      head.textContent = row.headline || id;
    } else {
      var open = html("button", "th-doc-open", row.headline || id);
      open.type = "button";
      open.addEventListener("click", function () { openDocument(id); });
      head.appendChild(open);
    }
    box.appendChild(head);
    var meta = [row.source_name || row.source, row.date].filter(function (v) { return v; }).join(", ");
    if (meta) { box.appendChild(html("p", "th-doc-meta", meta)); }
    if (row.summary) { box.appendChild(html("p", "th-doc-summary", row.summary)); }
    var r = reach[id] || row;
    var others = reachBase(r, row, reach);
    if (r.direct !== undefined && r.direct !== null && others !== null) {
      var noun = plural(w.noun, others);
      box.appendChild(html("p", "th-doc-reach",
        fmt(w.direct, { count: r.direct, others: others, documents: noun }) + "; "
        + fmt(w.total, { count: r.total, others: others, documents: noun })));
    }
    var links = html("p", "th-doc-links");
    if (safeReader(row.reader)) {
      var saved = html("a", null, w.readSaved);
      saved.setAttribute("href", row.reader);
      links.appendChild(saved);
    }
    if (safeOriginal(row.url)) {
      if (links.firstChild) { links.appendChild(document.createTextNode(" \u00b7 ")); }
      var orig = html("a", null, w.original);
      orig.setAttribute("href", row.url);
      orig.setAttribute("rel", "noopener noreferrer");
      orig.setAttribute("target", "_blank");
      links.appendChild(orig);
    }
    if (links.firstChild) { box.appendChild(links); }
    return box;
  }

  function column(title, ids, docs, reach, w, className) {
    var col = html("section", "th-doc-column " + className);
    col.appendChild(html("h3", null, title));
    ids.forEach(function (id) { col.appendChild(docBox(id, docs, reach, w, false)); });
    return col;
  }

  function openDocument(docId) {
    var data = state.data;
    var target = (state.options && state.options.documentContainer) || state.container;
    if (!data || !target) { return null; }
    var w = state.words;
    var docs = {};
    rowsOf(data, "documents").forEach(function (row) { docs[row.id] = row; });
    var reach = {};
    rowsOf(data, "reach").forEach(function (row) { reach[row.id] = row; });
    clear(target);
    var root = html("div", "th-docview");
    if (target === state.container) {
      var back = html("button", "th-docview-back", w.back);
      back.type = "button";
      back.addEventListener("click", function () { render(state.container, state.data, state.options); });
      root.appendChild(back);
    }
    if (!Object.prototype.hasOwnProperty.call(docs, docId)) {
      root.appendChild(html("p", "th-graph-empty", w.noDocument));
      target.appendChild(root);
      return root;
    }
    var cites = {};
    var citedBy = {};
    citationEdges(data).forEach(function (e) {
      if (e.from === e.to) { return; }
      (cites[e.from] = cites[e.from] || []).push(e.to);
      (citedBy[e.to] = citedBy[e.to] || []).push(e.from);
    });
    var order = byDateThenId(docs);
    var up = hops(docId, cites);
    var down = hops(docId, citedBy);
    var columns = html("div", "th-doc-columns");
    for (var i = up.length - 1; i >= 0; i--) {
      if (!up[i].length) { continue; }
      columns.appendChild(column(fmt(w.upstream, { hops: i + 1, hopNoun: plural(w.hop, i + 1) }),
        up[i].slice().sort(order), docs, reach, w, "th-upstream"));
    }
    var centre = html("section", "th-doc-column th-centre");
    centre.appendChild(html("h3", null, w.selected));
    centre.appendChild(docBox(docId, docs, reach, w, true));
    columns.appendChild(centre);
    for (var j = 0; j < down.length; j++) {
      if (!down[j].length) { continue; }
      columns.appendChild(column(fmt(w.downstream, { hops: j + 1, hopNoun: plural(w.hop, j + 1) }),
        down[j].slice().sort(order), docs, reach, w, "th-downstream"));
    }
    root.appendChild(columns);
    target.appendChild(root);
    return root;
  }

  window.TracehoundGraph = { render: render, openDocument: openDocument };
})();
