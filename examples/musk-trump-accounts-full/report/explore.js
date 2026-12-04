/* Citation graph: claim browser, spread tree, timeline, outlet network, rankings.
   Renders graph-data.json. No framework. All data text is written with textContent. */
(function () {
  "use strict";

  var SVGNS = "http://www.w3.org/2000/svg";
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var BEGIN = "2026-10-27", END = "2026-11-14";
  var G = null, ST = {}, SRC = {}, CL = {}, CIDX = [], CI = {}, CS = {}, OUT = {}, IN = {}, OF = {}, OT = {}, RANK = {}, SRANK = {};
  var state = { claim: null, view: "timeline", sel: null, selCluster: null, lines: "sel", net: "strong", netSel: null, netPinned: false, region: "all", rankKind: "all", expandAll: null, tlFrom: 0, tlTo: 0 };
  var TREE = null;
  var REDUCED = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Phases of the story. Every claim key in graph-data.json belongs to one; unknown keys fall into "Other".
  var REGN = ((window.TRACEHOUND_SITE || {}).data || {}).meta ? (window.TRACEHOUND_SITE.data.meta.regions || { US: "US", Europe: "Europe" }) : { US: "US", Europe: "Europe" };
  var PHASES = [];   // claim groups; the run gives none, so claims are listed by number of documents

  // ---------- helpers ----------
  function $(id) { return document.getElementById(id); }
  function el(tag, attrs, text) {
    var n = document.createElement(tag);
    if (attrs) for (var k in attrs) {
      if (attrs[k] == null || attrs[k] === false) continue;
      if (k === "class") n.className = attrs[k]; else n.setAttribute(k, attrs[k]);
    }
    if (text != null) n.textContent = String(text);
    return n;
  }
  function sv(tag, attrs, text) {
    var n = document.createElementNS(SVGNS, tag);
    if (attrs) for (var k in attrs) if (attrs[k] != null) n.setAttribute(k, attrs[k]);
    if (text != null) n.textContent = String(text);
    return n;
  }
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); return n; }
  function arr(x) { return Array.isArray(x) ? x : []; }
  function safeUrl(u) {
    if (typeof u !== "string") return null;
    try { var p = new URL(u, location.href); return (p.protocol === "https:" || p.protocol === "http:") ? p.href : null; }
    catch (e) { return null; }
  }
  function link(url, text, cls) {
    var href = safeUrl(url);
    if (!href) return el("span", cls ? { class: cls } : null, text);
    return el("a", { href: href, target: "_blank", rel: "noopener noreferrer", class: cls || null }, text);
  }
  function parseDate(s) { var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s || ""); return m ? { y: +m[1], m: +m[2], d: +m[3] } : null; }
  // Runs that span more than a year (papers, rulings) use years as the timeline's columns instead of days.
  var UNIT = "day";
  var ND = ["story", "stories"], NS = ["outlet", "outlets"];   // the run's nouns, set when the data loads
  function fmtDate(s, withYear) { var p = parseDate(s); if (!p) return s || ""; return p.d + " " + MONTHS[p.m - 1] + (withYear || UNIT === "year" ? " " + p.y : ""); }
  function dayIndex(a, b) { var pa = parseDate(a), pb = parseDate(b); if (UNIT === "year") return pb.y - pa.y; return Math.round((Date.UTC(pb.y, pb.m - 1, pb.d) - Date.UTC(pa.y, pa.m - 1, pa.d)) / 864e5); }
  function addDays(s, n) { var p = parseDate(s); if (UNIT === "year") return (p.y + n) + "-01-01"; var d = new Date(Date.UTC(p.y, p.m - 1, p.d + n)); return d.toISOString().slice(0, 10); }
  function cap(w) { w = String(w || ""); return w.charAt(0).toUpperCase() + w.slice(1); }
  function unitWord(n) { return UNIT === "year" ? (n === 1 ? "year" : "years") : (n === 1 ? "day" : "days"); }
  function fmtInt(v) { return (typeof v === "number" ? v : 0).toLocaleString("en-GB"); }
  function fmtScore(v) { if (typeof v !== "number" || !isFinite(v)) return "n/a"; return (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(2); }
  function fmtPr(v) { return v.toFixed(4); }
  function scoreClass(s) { return s <= -2 ? "neg2" : s < 0 ? "neg1" : ""; }
  function nm(k) { return SRC[k] ? SRC[k].name : String(k); }
  function byDate(a, b) { return a.d < b.d ? -1 : a.d > b.d ? 1 : a.id - b.id; }
  function smooth() { return REDUCED ? "auto" : "smooth"; }
  function plural(n, one, many) { return fmtInt(n) + " " + (n === 1 ? one : (many || one + "s")); }
  function shortName(k) {
    if (k === "person0") return "Person 0";
    var n = nm(k).replace(/\s*\(.*\)\s*$/, "").replace(/^The /, "");
    var map = { "Wall Street Journal": "WSJ", "New York Times": "NYT", "Financial Times": "FT", "Washington Post": "WaPo", "Times and The Sunday Times": "The Times",
      "Jensen's letter to staff": "Jensen's letter", "Nvidia and board statements": "Nvidia statements", "Congressional letters and statements": "Congress",
      "Trump's Truth Social posts": "Truth Social", "Posts on X": "X posts", "China's foreign ministry": "China MFA", "DOJ and court filings": "Court and DOJ",
      "Nvidia 8-K filing": "8-K filing", "Singapore government statements": "Singapore govt", "Culper Research short report": "Culper report",
      "White House statements": "White House", "Kress and Jones letter to staff": "Kress letter", "Deutsche Welle English": "DW", "Euronews English": "Euronews",
      "Daily Mail": "Daily Mail", "Associated Press": "AP", "Los Angeles Times": "LA Times", "Fox News / Fox Business": "Fox News", "Indian media": "Indian media", "Law360 / legal press": "Law360" };
    return map[n] || n;
  }
  function listMore(names, n) { n = n || 3; return names.length <= n ? names.join(", ") : names.slice(0, n).join(", ") + " and " + (names.length - n) + " more"; }
  function cut(t, n) { t = String(t || ""); return t.length <= n ? t : t.slice(0, n - 1).replace(/\s+$/, "") + "\u2026"; }
  // A shared item: a story id shows the story's short headline, a source key the source's name.
  function itemName(x) { return typeof x === "number" ? (ST[x] ? cut(ST[x].h, 60) : String(x)) : cut(nm(x), 60); }
  var PURPOSE = { background: "background", methodology: "method", result: "results" };
  function purposeWords(pu) { return arr(pu).map(function (x) { return PURPOSE[x] || x; }).join(", "); }
  // Reach and upstream along all citations and along citations for method or results: rl = [direct, total,
  // others, upstream, reliance_direct, reliance_total, reliance_upstream], from report.json "reliance".
  function relianceLines(rl) {
    if (!Array.isArray(rl)) return [];
    var out = [];
    if (rl[1]) out.push("Reached along citations by " + fmtInt(rl[1]) + " of " + plural(rl[2], "other " + ND[0], "other " + ND[1]) + "; " + fmtInt(rl[5]) + " of them for method or results.");
    if (rl[3]) out.push("Reaches " + plural(rl[3], "node", "nodes") + " upstream along citations; " + fmtInt(rl[6]) + " of them for method or results.");
    var pc = G.purpose;
    if (out.length && pc && pc.unknown > 0) out.push("Purpose unknown for " + fmtInt(pc.unknown) + " of " + plural(pc.base, "reference citation", "reference citations") + " in the run.");
    return out;
  }
  function textStatus(t) { return t === "f" ? "full text read" : t === "p" ? "partial text" : "no text"; }
  function kindLabel(k, r) {
    if (k === "first_credit") return "credited as first";
    if (k === "link") return "exact link";
    if (k === "source") return "placeholder source";
    return r === "claim" ? "credit, " + ND[0] + " inferred" : "credit";
  }
  function hashFor(key) { return "#claim-" + String(key).replace(/_/g, "-"); }
  function keyFromHash(h) {
    var m = /^#claim-([A-Za-z0-9-]+)$/.exec(h || "");
    if (!m) return null;
    var k = m[1].replace(/-/g, "_");
    return CL[k] ? k : null;
  }

  // ---------- tooltip ----------
  var tip = $("tip");
  function showTip(evt, title, rows) {
    clear(tip);
    tip.appendChild(el("b", null, title));
    rows.forEach(function (r) { var row = el("div", { class: "row" }); row.appendChild(el("span", null, r[0])); row.appendChild(el("span", null, r[1])); tip.appendChild(row); });
    tip.classList.add("on");
    var rect = evt.currentTarget && evt.currentTarget.getBoundingClientRect ? evt.currentTarget.getBoundingClientRect() : null;
    var x = evt.clientX || (rect ? rect.left + rect.width / 2 : 0), y = evt.clientY || (rect ? rect.top : 0);
    var w = tip.offsetWidth, h = tip.offsetHeight, left = x + 14, top = y - h - 12;
    if (left + w > window.innerWidth - 8) left = x - w - 14;
    if (left < 8) left = 8;
    if (top < 8) top = y + 18;
    tip.style.left = left + "px"; tip.style.top = top + "px";
  }
  function hideTip() { tip.classList.remove("on"); }
  document.addEventListener("scroll", hideTip, { passive: true });

  function activate(node, fn) {
    node.addEventListener("click", fn);
    if (node.tagName !== "BUTTON") node.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fn(e); } });
  }
  function segment(container, options, current, onPick) {
    clear(container);
    options.forEach(function (o) {
      var b = el("button", { type: "button", "aria-pressed": o[0] === current ? "true" : "false" }, o[1]);
      b.addEventListener("click", function () {
        Array.prototype.forEach.call(container.children, function (x) { x.setAttribute("aria-pressed", x === b ? "true" : "false"); });
        onPick(o[0]);
      });
      container.appendChild(b);
    });
  }

  // ---------- indexes ----------
  function index() {
    arr(G.stories).forEach(function (s) { ST[s.id] = s; });
    arr(G.sources).forEach(function (s) { SRC[s.k] = s; });
    arr(G.claims).forEach(function (c) { CL[c.key] = c; });
    arr(G.claims_index).forEach(function (c) { CIDX[c.i] = c; CI[c.key] = c.i; CS[c.key] = []; });
    arr(G.stories).slice().sort(byDate).forEach(function (s) { arr(s.c).forEach(function (ci) { if (CIDX[ci]) CS[CIDX[ci].key].push(s); }); });
    arr(G.edges).forEach(function (e) {
      (OUT[e.f] = OUT[e.f] || []).push(e);
      (IN[e.t] = IN[e.t] || []).push(e);
    });
    arr(G.outlet_edges).forEach(function (e) { (OF[e.f] = OF[e.f] || []).push(e); (OT[e.t] = OT[e.t] || []).push(e); });
    arr(G.pagerank && G.pagerank.outlets).forEach(function (r) { RANK[r.k] = r.rank; });
    arr(G.stories).slice().sort(function (a, b) { return b.pr - a.pr; }).forEach(function (s, i) { SRANK[s.id] = i + 1; });
  }
  function perDay(key) {
    var n = dayIndex(BEGIN, END) + 1, out = [];
    for (var i = 0; i < n; i++) out.push(0);
    CS[key].forEach(function (s) { var k = dayIndex(BEGIN, s.d); if (k >= 0 && k < n) out[k]++; });
    return out;
  }
  // The claim a story is "about": the newest headline-stated claim first seen on or before the story's date.
  function mainClaim(id) {
    var s = ST[id]; if (!s) return null;
    var list = (arr(s.p).length ? s.p : arr(s.c)).map(function (ci) { return CIDX[ci] && CL[CIDX[ci].key]; }).filter(Boolean);
    if (!list.length) return null;
    var ok = list.filter(function (c) { return c.first_date <= s.d; });
    (ok.length ? ok : list).sort(function (a, b) { return a.first_date < b.first_date ? 1 : a.first_date > b.first_date ? -1 : a.stories - b.stories; });
    return (ok.length ? ok : list)[0].key;
  }

  // ---------- spread tree model ----------
  // Level 0 is the credited origin: Person 0 (spy plot), a document, or the origin outlet's own stories on the claim.
  // Each further level holds stories on the claim that cite something on the level above. One parent per story:
  // exact links first, then a cited story over a bare outlet credit, then the earliest cited item.
  function buildTree(key) {
    var c = CL[key], inc = {}, depth = {}, parent = {}, pedge = {}, levels = [], frontier;
    CS[key].forEach(function (s) { inc[s.id] = 1; });
    var o = c.origin, kind = c.root === "person0" ? "p0" : (SRC[o] && (SRC[o].kind === "document" || c.origin_basis === "linked")) ? "doc" : "outlet";
    if (kind === "p0") {
      var pe = arr(OUT.person0)[0];
      depth.person0 = 0; levels.push(["person0"]);
      if (pe && ST[pe.t]) { depth[pe.t] = 1; parent[pe.t] = "person0"; pedge[pe.t] = pe; levels.push([pe.t]); frontier = [pe.t]; }
      else frontier = [];
    } else if (kind === "doc") {
      depth[o] = 0; levels.push([o]); frontier = [o];
    } else {
      var own = CS[key].filter(function (s) { return s.o === o; }).map(function (s) { return s.id; });
      own.forEach(function (id) { depth[id] = 0; });
      depth[o] = 0; levels.push(own); frontier = own.concat([o]);
    }
    while (frontier.length) {
      var fset = {}, cand = {}, next = [];
      frontier.forEach(function (x) { fset[x] = 1; });
      frontier.forEach(function (x) { arr(IN[x]).forEach(function (e) { if (typeof e.f === "number" && inc[e.f] && depth[e.f] == null) cand[e.f] = 1; }); });
      Object.keys(cand).forEach(function (k) {
        var id = +k, best = null;
        arr(OUT[id]).forEach(function (e) {
          if (!fset[e.t]) return;
          var sc = [e.r === "url" ? 0 : 1, typeof e.t === "number" ? 0 : 1, typeof e.t === "number" ? ST[e.t].d : "9"];
          if (!best || sc[0] < best.sc[0] || (sc[0] === best.sc[0] && (sc[1] < best.sc[1] || (sc[1] === best.sc[1] && sc[2] < best.sc[2])))) best = { e: e, sc: sc };
        });
        if (!best) return;
        depth[id] = levels.length; parent[id] = best.e.t; pedge[id] = best.e; next.push(id);
      });
      if (!next.length) break;
      next.sort(function (a, b) { return byDate(ST[a], ST[b]); });
      levels.push(next); frontier = next;
    }
    var children = {};
    Object.keys(parent).forEach(function (k) { var p = parent[k]; (children[p] = children[p] || []).push(+k); });
    var reached = 0; CS[key].forEach(function (s) { if (depth[s.id] != null && !(kind === "outlet" && depth[s.id] === 0)) reached++; });
    return { key: key, kind: kind, origin: o, levels: levels, depth: depth, parent: parent, pedge: pedge, children: children, inc: inc, reached: reached,
      unlinked: CS[key].filter(function (s) { return depth[s.id] == null; }).length };
  }
  // story -> ... -> origin, as a list of node ids (numbers for stories, strings for sources)
  function pathTo(id) {
    if (!TREE || TREE.depth[id] == null) return null;
    var p = [id], x = id, guard = 0;
    while (TREE.parent[x] != null && guard++ < 50) { x = TREE.parent[x]; p.push(x); }
    if (TREE.kind === "outlet" && typeof x === "number" && ST[x] && ST[x].o === TREE.origin) { /* ends on an origin story */ }
    return p;
  }
  function directKids(id) {
    if (!TREE) return [];
    var seen = {};
    return arr(IN[id]).map(function (e) { return e.f; }).filter(function (f) { if (typeof f !== "number" || !TREE.inc[f] || seen[f]) return false; seen[f] = 1; return true; });
  }

  // ---------- totals + method ----------
  function renderTotals() {
    var T = G.stats || {};
    var ul = clear($("g-totals"));
    [[T.citing_stories, ND[1] + " cite a source"], [(T.edges || 1) - 1, "citations"], [arr(G.sources).length, "sources"], [arr(G.claims).length, "claims traced"]].forEach(function (t) {
      var li = el("li"); li.appendChild(el("span", { class: "n" }, fmtInt(t[0]))); li.appendChild(el("span", { class: "l" }, t[1])); ul.appendChild(li);
    });
    var N = G.nouns || { document: [ND[0], ND[1]], source: [NS[0], NS[1]] }, dn = N.document[1], sn = N.source[1];
    var m = clear($("g-method-text"));
    [
      "Of the " + fmtInt(T.stories) + " " + dn + " in the run, " + fmtInt(T.full_text) + " were read in full and " + fmtInt(T.partial_text) + " in part. Each " + N.document[0] + "'s citations were recorded: links and references to other " + dn + " and " + sn + ", and named credits such as \u2018according to\u2019 or \u2018first reported by\u2019.",
      "A credit that names a " + N.source[0] + " but not a " + N.document[0] + " is attached to that " + N.source[0] + "'s earliest " + N.document[0] + " carrying the same claim, dated on or before the citing " + N.document[0] + ". These inferred citations are drawn dashed; exact links are solid.",
      "The seed of a claim is the earliest " + N.document[0] + " carrying it. The credited origin is the " + N.source[0] + " other " + dn + " most often credit when they carry it, if it carried the claim itself; otherwise the seed's " + N.source[0] + ".",
      "The spread tree starts at the credited origin. Each level holds " + dn + " on the claim that cite something on the level above. A " + N.document[0] + " citing several items keeps one parent: an exact link first, then a cited " + N.document[0] + " over a bare credit, then the earliest.",
      "PageRank (damping 0.85) gives a source more weight when it is cited by sources that are themselves cited, computed by iterative Cypher over the run's Relate graph. In the source network an arrow's weight is the number of citing " + dn + "."
    ].forEach(function (t) { m.appendChild(el("p", null, t)); });
    var lim = clear($("g-limits"));
    [ fmtInt(T.no_text) + " " + dn + " have no text, so their outgoing citations are missing, and " + fmtInt(T.partial_text) + " were read in part, which undercounts their citations.",
      "Credits are found by patterns, not by reading. Unusual phrasings are missed.",
      "Dates are days, not times, so " + dn + " on the same day cannot be ordered.",
      sn.charAt(0).toUpperCase() + sn.slice(1) + " outside the " + arr(G.sources).filter(function (x) { return x.in_corpus; }).length + " in the run appear only when others cite them."
    ].forEach(function (t) { lim.appendChild(el("li", null, t)); });
  }

  // ---------- detail panels, with history ----------
  var hist = { "panel-claim": [], "panel-net": [] };
  function show(panelId, item, push) {
    var h = hist[panelId];
    if (push !== false) h.push(item);
    var p = clear($(panelId));
    if (h.length > 1) {
      var back = el("button", { type: "button", class: "back" }, "← Back");
      back.addEventListener("click", function () { h.pop(); show(panelId, h[h.length - 1], false); });
      p.appendChild(back);
    }
    if (item.type === "story") storyPanel(p, panelId, item.id);
    else if (item.type === "cluster") clusterPanel(p, panelId, item);
    else sourcePanel(p, panelId, item.id);
    if (panelId === "panel-claim") {
      state.sel = item.type === "story" ? item.id : item.type === "source" ? item.id : null;
      state.selCluster = item.type === "cluster" ? item.o + "|" + item.d : null;
      if (state.view !== "tree" && tl.svgWrap && state.sel !== tl.drawnFor) { tl.drawnFor = state.sel; tlSvg(); }
      highlightClaim(true);
    }
    if (panelId === "panel-net" && item.type === "source") { state.netSel = item.id; netHighlight(state.netPinned ? item.id : null); }
  }
  function itemButton(panelId, item, label, sub) {
    var b = el("button", { type: "button", class: "item" });
    b.appendChild(el("span", { class: "i-main" }, label));
    if (sub) b.appendChild(el("span", { class: "i-sub" }, sub));
    b.addEventListener("click", function () { show(panelId, item); });
    return b;
  }
  function edgeList(p, panelId, title, edges, dir) {
    p.appendChild(el("h4", null, title + " (" + edges.length + ")"));
    if (!edges.length) { p.appendChild(el("p", { class: "muted small" }, dir === "out" ? "No citations detected." : "No citing " + ND[0] + " found.")); return; }
    var ul = el("ul", { class: "plist" });
    function d(e) { var x = dir === "out" ? e.t : e.f; return typeof x === "number" && ST[x] ? ST[x].d : ""; }
    edges.slice().sort(function (a, b) { return d(a) < d(b) ? -1 : d(a) > d(b) ? 1 : 0; }).forEach(function (e) {
      var other = dir === "out" ? e.t : e.f, li = el("li");
      var inClaim = TREE && TREE.inc[other];
      var why = e.pu && e.pu.length ? " · " + purposeWords(e.pu) : "";
      if (typeof other === "number" && ST[other]) {
        var s = ST[other];
        li.appendChild(itemButton(panelId, { type: "story", id: other }, s.h, fmtDate(s.d) + " · " + shortName(s.o) + " · " + kindLabel(e.k, e.r) + why + (panelId === "panel-claim" && !inClaim ? " · other claim" : "")));
      } else {
        li.appendChild(itemButton(panelId, { type: "source", id: other }, nm(other), (SRC[other] ? SRC[other].kind.replace("_", " ") : "") + " · " + kindLabel(e.k, e.r) + why));
      }
      if (e.cx) li.appendChild(el("p", { class: "muted small" }, cut(e.cx, 300)));
      ul.appendChild(li);
    });
    p.appendChild(ul);
    capList(p, ul, 12);
  }
  // Long lists show the first n items; the rest open on request.
  function capList(p, ul, n) {
    var items = ul.children;
    if (items.length <= n) return;
    for (var i = n; i < items.length; i++) items[i].hidden = true;
    var more = el("button", { type: "button", class: "more-btn" }, "Show all " + fmtInt(items.length));
    more.addEventListener("click", function () { for (var j = n; j < items.length; j++) items[j].hidden = false; more.remove(); });
    p.appendChild(more);
  }
  // Row labels that would not fit their column are cut with an ellipsis; the full name stays in the panel.
  function fitLabel(t, w) { var n = Math.floor(w / 6.4); return t.length <= n ? t : t.slice(0, Math.max(3, n - 1)).replace(/\s+$/, "") + "\u2026"; }
  function nodeName(x) {
    if (typeof x === "number" && ST[x]) return shortName(ST[x].o) + ", " + fmtDate(ST[x].d);
    if (x === "person0") return "Person 0";
    return shortName(x) + (TREE && x === TREE.origin && TREE.kind === "outlet" ? " (origin)" : "");
  }
  function crumbs(p, panelId, id) {
    var path = pathTo(id);
    p.appendChild(el("h4", null, "Path to origin"));
    if (!path) {
      p.appendChild(el("p", { class: "muted small" }, TREE && TREE.inc[id] ? "No citation chain from this " + ND[0] + " back to " + shortName(TREE.kind === "p0" ? "person0" : TREE.origin) + " was found." : "This story is not on the selected claim."));
      return;
    }
    var ol = el("ol", { class: "crumbs", "aria-label": "Path from this " + ND[0] + " to the origin" });
    path.forEach(function (x, i) {
      var li = el("li");
      if (i === 0) li.appendChild(el("span", { class: "crumb here", "aria-current": "true" }, nodeName(x)));
      else {
        var b = el("button", { type: "button", class: "crumb" }, nodeName(x));
        b.addEventListener("click", function () { show(panelId, typeof x === "number" ? { type: "story", id: x } : { type: "source", id: x }); });
        li.appendChild(b);
      }
      ol.appendChild(li);
    });
    p.appendChild(ol);
    if (path.length > 1) {
      var e = TREE.pedge[id];
      if (e) p.appendChild(el("p", { class: "muted small" }, "Cites " + nodeName(path[1]) + " by " + kindLabel(e.k, e.r) + "."));
    }
  }
  function storyPanel(p, panelId, id) {
    var s = ST[id];
    if (!s) { p.appendChild(el("p", { class: "muted" }, cap(ND[0]) + " not found.")); return; }
    p.appendChild(el("p", { class: "p-kicker" }, cap(ND[0])));
    var h = el("h3", { class: "p-head" }); h.appendChild(link(s.u, s.h)); p.appendChild(h);
    var meta = el("p", { class: "p-meta" });
    meta.appendChild(document.createTextNode(fmtDate(s.d, true) + " · "));
    var ob = el("button", { type: "button", class: "inline-btn" }, nm(s.o));
    ob.addEventListener("click", function () { show(panelId, { type: "source", id: s.o }); });
    meta.appendChild(ob);
    meta.appendChild(document.createTextNode(" · " + textStatus(s.t)));
    p.appendChild(meta);
    var row = el("p", { class: "p-stats" });
    row.appendChild(el("span", { class: "score-pill " + scoreClass(s.s), title: "Median tone toward the subject, -2 to +2" }, s.s > 0 ? "+" + s.s : s.s < 0 ? "−" + (-s.s) : "0"));
    row.appendChild(el("span", { class: "mono small" }, "PageRank " + (s.pr / 10000).toFixed(4) + " · #" + SRANK[id] + " of " + arr(G.stories).length));
    p.appendChild(row);
    relianceLines(s.rl).forEach(function (t) { p.appendChild(el("p", { class: "muted small" }, t)); });
    var p0t = OUT.person0 && OUT.person0[0] && OUT.person0[0].t;
    if (id === p0t && SRC.person0) p.appendChild(el("p", { class: "p0-note" }, SRC.person0.site_label));
    if (panelId === "panel-claim") {
      if (TREE && TREE.inc[id]) crumbs(p, panelId, id);
      else {
        var mk = mainClaim(id);
        var note = el("p", { class: "p-note" }, "Not on the selected claim. ");
        if (mk) { var ob2 = el("button", { type: "button", class: "inline-btn" }, "Open it in “" + CL[mk].label + "”"); ob2.addEventListener("click", function () { setClaim(mk, id, true); }); note.appendChild(ob2); }
        p.appendChild(note);
      }
    }
    if (arr(s.c).length) {
      p.appendChild(el("h4", null, "Claims it carries"));
      var tags = el("p", { class: "p-tags" });
      s.c.forEach(function (ci) {
        var key = CIDX[ci] && CIDX[ci].key, inHead = s.p.indexOf(ci) >= 0;
        var b = el("button", { type: "button", class: "tag tag-btn" + (inHead ? " on" : ""), title: inHead ? "Stated in the headline" : "In the text", "aria-pressed": key === state.claim ? "true" : "false" }, CIDX[ci].label);
        b.addEventListener("click", function () { setClaim(key, id, panelId !== "panel-claim"); });
        tags.appendChild(b);
      });
      p.appendChild(tags);
    }
    edgeList(p, panelId, "Cites", arr(OUT[id]), "out");
    edgeList(p, panelId, "Cited by", arr(IN[id]), "in");
    relatedList(p, panelId, "Cites the same sources", arr(s.rs), function (r) {
      return fmtInt(r[1]) + " shared: " + arr(r[2]).slice(0, 3).map(itemName).join(", ");
    });
    relatedList(p, panelId, "Cited together with", arr(s.rc), function (r) {
      return plural(r[1], ND[0], ND[1]) + " cite both";
    });
  }
  function relatedList(p, panelId, title, rows, sub) {
    rows = rows.filter(function (r) { return ST[r[0]]; });
    if (!rows.length) return;
    p.appendChild(el("h4", null, title));
    var ul = el("ul", { class: "plist" });
    rows.forEach(function (r) {
      var li = el("li");
      li.appendChild(itemButton(panelId, { type: "story", id: r[0] }, ST[r[0]].h, sub(r)));
      ul.appendChild(li);
    });
    p.appendChild(ul);
  }
  function clusterPanel(p, panelId, item) {
    p.appendChild(el("p", { class: "p-kicker" }, "Same " + NS[0] + ", same day"));
    p.appendChild(el("h3", { class: "p-head" }, nm(item.o) + ", " + fmtDate(item.d)));
    p.appendChild(el("p", { class: "p-meta" }, plural(item.ids.length, ND[0], ND[1]) + " on this claim. Select one to see what it cites."));
    var ul = el("ul", { class: "plist" });
    item.ids.forEach(function (id) { var s = ST[id], li = el("li"); li.appendChild(itemButton(panelId, { type: "story", id: id }, s.h, textStatus(s.t))); ul.appendChild(li); });
    p.appendChild(ul);
  }
  function sourcePanel(p, panelId, k) {
    var s = SRC[k];
    if (!s) { p.appendChild(el("p", { class: "muted" }, "Source not found.")); return; }
    var kind = s.kind === "outlet" ? (s.in_corpus ? cap(NS[0]) + " in the run" : cap(NS[0]) + " outside the run") : s.kind === "document" ? "Primary document" : "Placeholder source";
    p.appendChild(el("p", { class: "p-kicker" }, kind + (s.region ? " · " + s.region : "")));
    p.appendChild(el("h3", { class: "p-head" }, s.name));
    if (s.kind === "anonymous_source") p.appendChild(el("p", { class: "p0-note" }, s.site_label));
    if (s.desc) p.appendChild(el("p", { class: "p-desc" }, s.desc));
    if (panelId === "panel-claim" && TREE && (k === TREE.origin || k === "person0") && TREE.depth[k] === 0) {
      p.appendChild(el("p", { class: "p-note" }, "Origin of this claim's spread tree: " + plural(TREE.reached, ND[0], ND[1]) + " trace back to it."));
    }
    var dl = el("dl", { class: "p-dl" });
    [["PageRank", fmtPr(s.pr) + " (#" + RANK[k] + " of " + arr(G.sources).length + ")"], ["Cited by", plural(s.in_w, ND[0], ND[1]) + ", " + plural(s.in_outlets, NS[0], NS[1])], ["Cites", fmtInt(s.out_w) + " times, " + plural(s.out_outlets, "source")]]
      .concat(s.in_corpus ? [[cap(ND[1]), fmtInt(s.stories) + " (" + fmtInt(s.with_text) + " with text)"], ["Role", s.role === "seed" ? "seed: cited more than it cites" : s.role === "hybrid" ? "seed that also cites heavily" : s.role === "amplifier" ? "amplifier: cites far more than it is cited" : "neither seed nor amplifier"]] : [])
      .forEach(function (r) { dl.appendChild(el("dt", null, r[0])); dl.appendChild(el("dd", null, r[1])); });
    p.appendChild(dl);
    if (panelId === "panel-net" && (s.kind === "outlet" || k === "person0")) {
      var go = el("button", { type: "button", class: "inline-btn small-btn" }, k === "person0" ? "Show Person 0 in the spread tree" : "Open in the claim graph");
      go.addEventListener("click", function () { if (k === "person0") focusPerson0(); else { var cl = arr(s.origins).concat(arr(s.seeds))[0]; setClaim(cl || state.claim, null, true); } });
      p.appendChild(el("p", { class: "p-go" })).appendChild(go);
    }
    var cl = arr(s.origins).concat(arr(s.seeds).filter(function (x) { return arr(s.origins).indexOf(x) < 0; }));
    if (cl.length) {
      p.appendChild(el("h4", null, "Seed or credited origin of"));
      var tags = el("p", { class: "p-tags" });
      cl.forEach(function (key) {
        var b = el("button", { type: "button", class: "tag tag-btn" }, CL[key] ? CL[key].label : key);
        b.addEventListener("click", function () { setClaim(key, null, true); });
        tags.appendChild(b);
      });
      p.appendChild(tags);
    }
    function rel(title, list, end) {
      p.appendChild(el("h4", null, title + " (" + list.length + ")"));
      if (!list.length) { p.appendChild(el("p", { class: "muted small" }, "None detected.")); return; }
      var ul = el("ul", { class: "plist" });
      list.slice().sort(function (a, b) { return b.w - a.w; }).forEach(function (e) {
        var li = el("li");
        li.appendChild(itemButton(panelId, { type: "source", id: e[end] }, nm(e[end]), plural(e.w, ND[0], ND[1])));
        ul.appendChild(li);
      });
      p.appendChild(ul);
      capList(p, ul, 10);
    }
    rel("Relied on", arr(OF[k]), "t");
    rel("Relied on by", arr(OT[k]), "f");
    var stories;
    if (s.in_corpus) {
      stories = arr(G.stories).filter(function (x) { return x.o === k; }).sort(function (a, b) { return b.pr - a.pr; });
      p.appendChild(el("h4", null, "Its " + ND[1] + ", by PageRank (" + stories.length + ")"));
    } else {
      var seen = {};
      stories = arr(IN[k]).map(function (e) { return e.f; }).filter(function (f) { if (seen[f] || typeof f !== "number") return false; seen[f] = 1; return true; }).map(function (f) { return ST[f]; }).sort(byDate);
      p.appendChild(el("h4", null, cap(ND[1]) + " that cite it (" + stories.length + ")"));
    }
    var ul = el("ul", { class: "plist" });
    stories.forEach(function (x) { var li = el("li"); li.appendChild(itemButton(panelId, { type: "story", id: x.id }, x.h, fmtDate(x.d) + " · " + shortName(x.o))); ul.appendChild(li); });
    p.appendChild(ul);
    capList(p, ul, 10);
  }

  // ---------- claim browser ----------
  var cbItems = [];
  function spark(counts, max) {
    var w = 57, h = 16, bw = w / counts.length;
    var s = sv("svg", { class: "spark", width: w, height: h, viewBox: "0 0 " + w + " " + h, "aria-hidden": "true", focusable: "false" });
    s.appendChild(sv("line", { x1: 0, x2: w, y1: h - 0.5, y2: h - 0.5, class: "spark-base" }));
    counts.forEach(function (n, i) {
      if (!n) return;
      var bh = Math.max(1.5, (h - 1) * Math.sqrt(n / max));
      s.appendChild(sv("rect", { x: (i * bw + 0.4).toFixed(2), y: (h - 1 - bh).toFixed(2), width: Math.max(1, bw - 0.8).toFixed(2), height: bh.toFixed(2) }));
    });
    return s;
  }
  function setupBrowser() {
    var list = clear($("cb-list"));
    var known = {}, groups = PHASES.map(function (ph) { return { label: ph.label, claims: ph.claims.filter(function (k) { if (CL[k]) { known[k] = 1; return true; } return false; }) }; });
    var rest = arr(G.claims).map(function (c) { return c.key; }).filter(function (k) { return !known[k]; });
    if (rest.length) groups.push({ label: groups.length ? "Other" : "Claims, most carried first", claims: rest, byCount: !groups.length });
    var max = 1, counts = {};
    arr(G.claims).forEach(function (c) { counts[c.key] = perDay(c.key); counts[c.key].forEach(function (n) { if (n > max) max = n; }); });
    cbItems = [];
    groups.forEach(function (g, gi) {
      if (!g.claims.length) return;
      g.claims.sort(function (a, b) { if (!!CL[a].seed_doc !== !!CL[b].seed_doc) return CL[a].seed_doc ? -1 : 1; if (g.byCount && CL[b].stories !== CL[a].stories) return CL[b].stories - CL[a].stories; return CL[a].first_date < CL[b].first_date ? -1 : CL[a].first_date > CL[b].first_date ? 1 : CL[b].stories - CL[a].stories; });
      var grp = el("div", { role: "group", class: "cb-group", "aria-labelledby": "cbg-" + gi });
      grp.style.setProperty("--n", g.claims.length);
      var head = el("div", { class: "cb-phase", id: "cbg-" + gi });
      head.appendChild(el("span", null, g.label));
      head.appendChild(el("span", { class: "cb-n" }, g.claims.length));
      grp.appendChild(head);
      g.claims.forEach(function (k) {
        var c = CL[k];
        var credit = c.pct_credit_of_text == null ? "no credit data" : c.pct_credit_of_text + (c.origin_basis === "linked" ? "% link to" : "% credit");
        var opt = el("div", { role: "option", id: "cbo-" + k.replace(/_/g, "-"), class: "cb-item", tabindex: "-1", "aria-selected": "false",
          "aria-label": c.label + ". First seen " + fmtDate(c.first_date) + ", seed " + shortName(c.seed.o) + ", " + plural(c.stories, ND[0], ND[1]) + ", " + credit + " the origin." });
        opt.__key = k;
        opt.appendChild(el("span", { class: "cb-label" }, c.label));
        var meta = el("span", { class: "cb-meta" });
        meta.appendChild(el("span", { class: "cb-date" }, fmtDate(c.first_date)));
        meta.appendChild(el("span", { class: "cb-seed" }, shortName(c.seed.o)));
        meta.appendChild(el("span", { class: "cb-count", title: cap(ND[1]) + " carrying the claim" }, fmtInt(c.stories)));
        meta.appendChild(el("span", { class: "cb-credit", title: "Share of other " + NS[1] + "' readable " + ND[1] + " that cite the origin" }, c.pct_credit_of_text == null ? "–" : c.pct_credit_of_text + "%"));
        opt.appendChild(meta);
        opt.appendChild(spark(counts[k], max));
        opt.addEventListener("click", function () { setClaim(k, null, false, false, true); });
        grp.appendChild(opt);
        cbItems.push(opt);
      });
      list.appendChild(grp);
    });
    list.addEventListener("keydown", function (e) {
      var i = cbItems.indexOf(document.activeElement); if (i < 0) return;
      var j = null;
      if (e.key === "ArrowDown" || e.key === "ArrowRight") j = Math.min(cbItems.length - 1, i + 1);
      else if (e.key === "ArrowUp" || e.key === "ArrowLeft") j = Math.max(0, i - 1);
      else if (e.key === "Home") j = 0;
      else if (e.key === "End") j = cbItems.length - 1;
      else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setClaim(cbItems[i].__key, null, false, false, true); return; }
      if (j == null) return;
      e.preventDefault();
      cbItems[i].setAttribute("tabindex", "-1"); cbItems[j].setAttribute("tabindex", "0"); cbItems[j].focus({ preventScroll: true });
      revealInList(cbItems[j]);
    });
    $("claim-browser").classList.remove("skel");
  }
  function revealInList(opt) {
    var list = $("cb-list");
    if (list.scrollHeight > list.clientHeight + 2) {
      var top = opt.offsetTop - list.offsetTop, head = 30;
      if (top - head < list.scrollTop) list.scrollTop = top - head;
      else if (top + opt.offsetHeight > list.scrollTop + list.clientHeight) list.scrollTop = top + opt.offsetHeight - list.clientHeight + 4;
    }
    if (list.scrollWidth > list.clientWidth + 2) {
      var left = opt.offsetLeft - list.offsetLeft;
      if (left < list.scrollLeft + 8 || left + opt.offsetWidth > list.scrollLeft + list.clientWidth - 8) list.scrollLeft = Math.max(0, left - 40);
    }
  }
  function markBrowser() {
    cbItems.forEach(function (o) {
      var on = o.__key === state.claim;
      o.setAttribute("aria-selected", on ? "true" : "false");
      if (document.activeElement !== o || on) o.setAttribute("tabindex", on ? "0" : "-1");
      if (on) revealInList(o);
    });
  }

  // ---------- claim selection ----------
  function setupClaim() {
    setupBrowser();
    segment($("claim-view"), [["timeline", "Timeline"], ["tree", "Spread tree"]], state.view, function (v) { state.view = v; drawClaim(); });
    var q = new URLSearchParams(location.search).get("claim");
    var seedC = arr(G.claims).filter(function (c) { return c.seed_doc; })[0];
    var key = keyFromHash(location.hash) || (CL[q] ? q : ((seedC || arr(G.claims)[0]) || {}).key);
    var qs = /[?&]story=(\d+)/.exec(location.search || "");
    if (!(qs && ST[+qs[1]] && openStory(+qs[1]))) setClaim(key, null, !!keyFromHash(location.hash), true);
    window.addEventListener("hashchange", function () { var k = keyFromHash(location.hash); if (k && k !== state.claim) setClaim(k, null, true, true); });
  }
  function setClaim(key, storyId, scroll, fromHash, fromBrowser) {
    if (!CL[key]) return;
    var changed = key !== state.claim;
    state.claim = key;
    if (changed) { state.expandAll = null; TREE = buildTree(key); state.tlFrom = null; }
    if (!fromHash) { try { history.replaceState(null, "", location.pathname + location.search + hashFor(key)); } catch (e) { /* ignore */ } }
    markBrowser();
    summary(CL[key]);
    hist["panel-claim"] = [];
    var c = CL[key];
    var first = storyId != null ? { type: "story", id: storyId } : TREE.kind === "p0" ? { type: "story", id: c.seed.id } : TREE.kind === "doc" ? { type: "source", id: c.origin } : { type: "story", id: TREE.levels[0][0] != null ? TREE.levels[0][0] : c.seed.id };
    state.sel = first.id;
    drawClaim();
    show("panel-claim", first);
    if (scroll) $("claim").scrollIntoView({ behavior: smooth(), block: "start" });
    if (fromBrowser && window.innerWidth < 900) { /* keep the strip in view on phones */ }
  }
  function summary(c) {
    var seed = ST[c.seed.id];
    $("claim-title").textContent = c.label;
    var line = clear($("claim-line"));
    line.appendChild(document.createTextNode("First seen " + fmtDate(c.first_date) + ". Seed: " + nm(c.seed.o) + ", "));
    line.appendChild(link(seed.u, "“" + seed.h + "”"));
    var others = arr(c.same_day_outlets).filter(function (o) { return o !== c.seed.o; }).map(shortName);
    if (others.length) line.appendChild(el("span", { class: "muted same-day" }, " Same day: " + listMore(others) + "."));
    var chips = clear($("claim-chips"));
    [[fmtInt(c.stories), ND[1]], [fmtInt(c.outlets), NS[1]], [c.pct_credit_of_text == null ? "–" : c.pct_credit_of_text + "%", (c.origin_basis === "linked" ? "link to " : "credit ") + shortName(c.origin)], [fmtScore(c.mean_score), "mean tone"]].filter(function (t) { return !(t[1] === "mean tone" && c.mean_score == null); }).forEach(function (t) {
      var li = el("li"); li.appendChild(el("b", null, t[0])); li.appendChild(document.createTextNode(" " + t[1])); chips.appendChild(li);
    });
    var box = clear($("claim-sum"));
    var dl = el("dl", { class: "sum-dl" });
    function add(dt, text) { var d = el("div"); d.appendChild(el("dt", null, dt)); d.appendChild(el("dd", null, text)); dl.appendChild(d); }
    add("Credited origin", c.origin_basis === "credited"
      ? nm(c.origin) + ", named by " + (c.credited[0] ? c.credited[0].stories : 0) + " " + ND[1] + " that state the claim" + (c.credited[0] && c.credited[0].first_credits ? ", " + c.credited[0].first_credits + " of them as first" : "") + (c.root === "person0" ? ". Root: Person 0, the unnamed source(s) behind the report" : "")
      : nm(c.origin) + ". No source was credited by two or more " + ND[1] + ", so the seed " + NS[0] + " is shown");
    add("Spread", c.stories + " " + ND[1] + " (" + c.primary + " in headlines) across " + c.outlets + " " + NS[1] + ". The median " + NS[0] + " joined after " + c.lag_median + " " + unitWord(c.lag_median) + "; " + c.outlets_by_day1 + " outlets by day 1");
    add(c.origin_basis === "linked" ? "Links" : "Credit", c.pct_credit_of_text == null ? "n/a" : c.pct_credit_of_text + "% of other " + NS[1] + "' readable " + ND[1] + " cite " + shortName(c.origin) + " (" + c.credit_origin + " of " + c.others_with_text + "; " + c.others_no_text + " without text)");
    add("Tone", fmtScore(c.mean_score) + " mean score, " + c.pct_negative + "% negative");
    if (c.root === "person0" && c.anon_sourcing) add("Unnamed sources", c.anon_sourcing + " " + ND[1] + " describe unnamed sources near the claim; " + c.anon_sourcing_no_nyt_credit + " of them do not cite NYT");
    var rel = relianceLines(c.rl);
    if (rel.length) add("Method or results", rel.join(" "));
    box.appendChild(dl);
    adoptionTable(c);
  }
  function drawClaim() {
    var box = $("claim-chart");
    box.classList.remove("skel");
    box.setAttribute("aria-busy", "false");
    $("tree-tools").hidden = state.view !== "tree";
    if (state.view === "tree") drawTree(); else drawTimeline();
    legend();
  }
  function legend() {
    var ul = clear($("claim-legend")), c = CL[state.claim];
    var items = state.view === "tree"
      ? [["line", "Exact link"], ["dash", "Credit, " + ND[0] + " inferred"], ["box", cap(NS[0]) + " group, select to open"]]
      : [["dot-full", "Headline states the claim"], ["dot-body", "Claim in the text only"], ["dot-n", "Same " + NS[0] + ", same day"], ["dot-seed", "Seed " + ND[0]], ["line", "Exact link"], ["dash", "Credit, " + ND[0] + " inferred"]];
    if (c.root === "person0") items.push(["dot-p0", "Person 0, placeholder"]);
    items.forEach(function (t) { var li = el("li"); li.appendChild(el("span", { class: "sw " + t[0], "aria-hidden": "true" })); li.appendChild(document.createTextNode(t[1])); ul.appendChild(li); });
  }
  function highlightClaim(reveal) { if (state.view === "tree") treeHighlight(reveal); else tlHighlight(reveal); }

  // ---------- spread tree view ----------
  var treeEls = {}, groupEls = {}, treeOpen = {}, treeWrap = null, treeSvg = null, treeRO = null;
  function groupId(level, o) { return level + ":" + o; }
  function drawTree() {
    var box = clear($("claim-chart"));
    var T = TREE, c = CL[state.claim];
    treeEls = {}; groupEls = {};
    var wrap = el("div", { class: "tree", role: "region", "aria-label": "Spread tree of " + c.label + ". " + plural(T.reached, ND[0], ND[1]) + " trace back to the origin." , tabindex: "-1" });
    treeWrap = wrap;
    treeSvg = sv("svg", { class: "tree-lines", "aria-hidden": "true" });
    wrap.appendChild(treeSvg);
    var cols = el("ol", { class: "tree-cols" });
    var path = pathTo(state.sel) || [];
    var onPath = {}; path.forEach(function (x) { onPath[x] = 1; });
    T.levels.forEach(function (lv, L) {
      var col = el("li", { class: "tcol" + (L === 0 ? " root" : "") });
      var stories = lv.filter(function (x) { return typeof x === "number"; });
      var outlets = {};
      stories.forEach(function (id) { outlets[ST[id].o] = 1; });
      var title = L === 0 ? (T.kind === "outlet" ? "Credited origin" : "Origin") : L === 1 && T.kind === "p0" ? "The report" : "Level " + (T.kind === "p0" ? L - 1 : L);
      var sub = L === 0 ? (T.kind === "p0" ? "unnamed sources" : T.kind === "doc" ? "primary document" : plural(stories.length, ND[0], ND[1]) + " by " + shortName(T.origin))
        : plural(stories.length, ND[0], ND[1]) + " · " + plural(Object.keys(outlets).length, NS[0], NS[1]);
      var hd = el("div", { class: "tcol-h" });
      hd.appendChild(el("span", { class: "tcol-t" }, title));
      hd.appendChild(el("span", { class: "tcol-s" }, sub));
      if (L > 0 && !(L === 1 && T.kind === "p0")) hd.appendChild(el("span", { class: "tcol-s" }, L === 1 || (L === 2 && T.kind === "p0") ? "cite the origin" : "cite level " + (T.kind === "p0" ? L - 2 : L - 1)));
      col.appendChild(hd);
      if (L === 0 && T.kind !== "outlet") {
        var k = lv[0], isP0 = k === "person0";
        var card = el("button", { type: "button", class: "troot" + (isP0 ? " p0" : " doc") + (onPath[k] ? " path" : "") + (state.sel === k ? " sel" : ""), "aria-label": isP0 ? SRC.person0.site_label : nm(k) + ", primary document" });
        card.appendChild(el("span", { class: isP0 ? "glyph-p0" : "glyph-doc", "aria-hidden": "true" }));
        var tx = el("span", { class: "troot-t" });
        tx.appendChild(el("span", { class: "troot-n" }, isP0 ? "Person 0" : nm(k)));
        tx.appendChild(el("span", { class: "troot-s" }, isP0 ? "Identity unknown. Placeholder for the unnamed sources." : plural(arr(IN[k]).filter(function (e) { return T.inc[e.f]; }).length, "citation") + " on this claim"));
        card.appendChild(tx);
        card.addEventListener("click", function () { show("panel-claim", { type: "source", id: k }); });
        col.appendChild(card);
        treeEls[k] = card;
        cols.appendChild(col);
        return;
      }
      // outlet groups, ordered by the date of their first story
      var groups = {}, order = [];
      stories.forEach(function (id) { var o = ST[id].o; if (!groups[o]) { groups[o] = []; order.push(o); } groups[o].push(id); });
      var big = stories.length > 24;
      order.forEach(function (o) {
        var ids = groups[o], gid = groupId(L, o);
        var open = state.expandAll != null ? state.expandAll : treeOpen[state.claim + "|" + gid] != null ? treeOpen[state.claim + "|" + gid] : (!big || ids.length === 1);
        if (ids.some(function (id) { return onPath[id]; })) open = treeOpen[state.claim + "|" + gid] !== false || state.expandAll === true ? true : open;
        var g = el("div", { class: "tg" + (open ? " open" : "") + (L === 0 ? " origin" : "") });
        var bodyId = "tg-" + state.claim + "-" + L + "-" + o;
        var gh = el("button", { type: "button", class: "tg-h", "aria-expanded": open ? "true" : "false", "aria-controls": bodyId });
        gh.appendChild(el("span", { class: "tg-chev", "aria-hidden": "true" }));
        gh.appendChild(el("span", { class: "tg-o" }, shortName(o)));
        var first = ST[ids[0]].d, last = ST[ids[ids.length - 1]].d;
        gh.appendChild(el("span", { class: "tg-d" }, first === last ? fmtDate(first) : fmtDate(first) + "–" + fmtDate(last)));
        gh.appendChild(el("span", { class: "tg-n", "aria-label": plural(ids.length, ND[0], ND[1]) }, ids.length));
        gh.addEventListener("click", function () { treeOpen[state.claim + "|" + gid] = !open; state.expandAll = null; keepScroll(drawTree); });
        g.appendChild(gh);
        groupEls[gid] = gh;
        if (open) {
          var ul = el("ul", { class: "tg-b", id: bodyId });
          ids.forEach(function (id) {
            var s = ST[id], li = el("li");
            var e = T.pedge[id];
            var b = el("button", { type: "button", class: "ts" + (onPath[id] ? " path" : "") + (state.sel === id ? " sel" : ""), "data-id": id });
            b.appendChild(el("span", { class: "ts-d" }, fmtDate(s.d)));
            b.appendChild(el("span", { class: "ts-h" }, s.h));
            if (e && L > 0) b.appendChild(el("span", { class: "ts-k" }, (e.r === "url" ? "links " : e.r === "placeholder" ? "from " : "credits ") + nodeName(T.parent[id]).replace(/, \d+ \w+$/, "")));
            var kids = arr(T.children[id]).length;
            if (kids) b.appendChild(el("span", { class: "ts-c" }, plural(kids, "follower")));
            b.addEventListener("click", function () { show("panel-claim", { type: "story", id: id }); });
            b.addEventListener("mouseenter", function () { treeHover(id); });
            b.addEventListener("mouseleave", function () { treeHover(null); });
            b.addEventListener("focus", function () { treeHover(id); });
            b.addEventListener("blur", function () { treeHover(null); });
            li.appendChild(b); ul.appendChild(li);
            treeEls[id] = b;
          });
          g.appendChild(ul);
        } else {
          ids.forEach(function (id) { treeEls[id] = gh; });
          if (ids.some(function (id) { return onPath[id]; })) gh.classList.add("path");
        }
        col.appendChild(g);
      });
      if (L === 0) treeEls[T.origin] = groupEls[groupId(0, T.origin)] || null;
      cols.appendChild(col);
    });
    wrap.appendChild(cols);
    var foot = el("p", { class: "tree-foot" });
    foot.textContent = plural(T.reached, ND[0], ND[1]) + " trace back to the origin. " + (T.unlinked ? plural(T.unlinked, "other " + ND[0], "other " + ND[1]) + " on this claim cite nothing that leads back; the Timeline shows them all." : "");
    box.appendChild(wrap);
    box.appendChild(foot);
    requestAnimationFrame(treeLines);
    if (!treeRO && window.ResizeObserver) { treeRO = new ResizeObserver(function () { if (state.view === "tree") treeLines(); }); }
    if (treeRO) { treeRO.disconnect(); treeRO.observe(cols); }
  }
  function keepScroll(fn) {
    var l = treeWrap ? treeWrap.scrollLeft : 0, t = treeWrap ? treeWrap.scrollTop : 0;
    var act = document.activeElement && document.activeElement.getAttribute && document.activeElement.getAttribute("aria-controls");
    fn();
    if (treeWrap) { treeWrap.scrollLeft = l; treeWrap.scrollTop = t; }
    if (act) { var b = treeWrap && treeWrap.querySelector('[aria-controls="' + act + '"]'); if (b) b.focus({ preventScroll: true }); }
  }
  function treeLines() {
    if (!treeWrap || !treeSvg || !treeSvg.isConnected) return;
    clear(treeSvg);
    var T = TREE, wr = treeWrap.getBoundingClientRect(), sl = treeWrap.scrollLeft, st = treeWrap.scrollTop;
    var W = treeWrap.scrollWidth, H = treeWrap.scrollHeight;
    treeSvg.setAttribute("width", W); treeSvg.setAttribute("height", H); treeSvg.setAttribute("viewBox", "0 0 " + W + " " + H);
    var agg = {}, path = pathTo(state.sel) || [], onPath = {};
    for (var i = 0; i + 1 < path.length; i++) onPath[path[i] + ">" + path[i + 1]] = 1;
    Object.keys(T.parent).forEach(function (k) {
      var id = +k, p = T.parent[k];
      var a = treeEls[p] || (T.kind === "outlet" && p === T.origin ? treeEls[T.origin] : null), b = treeEls[id];
      if (!a || !b || a === b) return;
      var key = a.__lk || (a.__lk = Math.random().toString(36).slice(2)), kb = b.__lk || (b.__lk = Math.random().toString(36).slice(2));
      var g = agg[key + kb] || (agg[key + kb] = { a: a, b: b, n: 0, url: false, path: false, ids: [] });
      g.n++; if (T.pedge[id] && T.pedge[id].r === "url") g.url = true;
      if (onPath[id + ">" + p]) g.path = true;
      g.ids.push(id);
    });
    var gHi = sv("g", { class: "tl-hi" });
    Object.keys(agg).forEach(function (k) {
      var g = agg[k], ra = g.a.getBoundingClientRect(), rb = g.b.getBoundingClientRect();
      var x1 = ra.right - wr.left + sl, y1 = ra.top + Math.min(ra.height, 30) / 2 - wr.top + st;
      var x2 = rb.left - wr.left + sl, y2 = rb.top + Math.min(rb.height, 30) / 2 - wr.top + st;
      if (x2 < x1) return;
      var dx = Math.max(16, (x2 - x1) / 2);
      var d = "M" + x1.toFixed(1) + "," + y1.toFixed(1) + " C" + (x1 + dx).toFixed(1) + "," + y1.toFixed(1) + " " + (x2 - dx).toFixed(1) + "," + y2.toFixed(1) + " " + x2.toFixed(1) + "," + y2.toFixed(1);
      var pth = sv("path", { d: d, class: "t-edge" + (g.url ? "" : " inf") + (g.path ? " hi" : ""), "stroke-width": (1 + Math.log2(g.n) * 0.9).toFixed(2) });
      pth.__ids = g.ids;
      (g.path ? gHi : treeSvg).appendChild(pth);
    });
    treeSvg.appendChild(gHi);
  }
  function treeHover(id) {
    if (!treeSvg) return;
    var kids = {};
    if (id != null) { kids[id] = 1; arr(TREE.children[id]).forEach(function (k) { kids[k] = 1; }); }
    Array.prototype.forEach.call(treeSvg.querySelectorAll("path"), function (p) {
      var on = id != null && p.__ids && p.__ids.some(function (x) { return kids[x]; });
      p.classList.toggle("hov", !!on);
    });
    treeWrap.classList.toggle("hovering", id != null);
  }
  function treeHighlight(reveal) {
    // full redraw keeps groups on the path open
    var id = state.sel;
    if (typeof id === "number" && TREE.depth[id] != null) {
      var p = pathTo(id) || [];
      p.forEach(function (x) { if (typeof x === "number" && TREE.depth[x] != null) { var L = TREE.depth[x]; var k = state.claim + "|" + groupId(L, ST[x].o); if (treeOpen[k] === false) delete treeOpen[k]; } });
    }
    keepScroll(drawTree);
    if (reveal) revealTree(id);
  }
  function revealTree(id) {
    var n = treeEls[id]; if (!n || !treeWrap) return;
    var wr = treeWrap.getBoundingClientRect(), r = n.getBoundingClientRect();
    var left = r.left - wr.left + treeWrap.scrollLeft, top = r.top - wr.top + treeWrap.scrollTop;
    if (r.left < wr.left || r.left > wr.right - 80) treeWrap.scrollLeft = Math.max(0, left - 60);
    if (r.top < wr.top + 50 || r.bottom > wr.bottom - 8) treeWrap.scrollTop = Math.max(0, top - wr.height / 3);
  }
  function setupTreeTools() {
    var t = $("tree-tools");
    var a = el("button", { type: "button", class: "tool", "aria-label": "Open all " + NS[0] + " groups" }, "Open all");
    var b = el("button", { type: "button", class: "tool", "aria-label": "Close all " + NS[0] + " groups" }, "Close all");
    a.addEventListener("click", function () { state.expandAll = true; resetOpen(); keepScroll(drawTree); });
    b.addEventListener("click", function () { state.expandAll = false; resetOpen(); keepScroll(drawTree); });
    t.appendChild(a); t.appendChild(b);
  }
  function resetOpen() { Object.keys(treeOpen).forEach(function (k) { if (k.indexOf(state.claim + "|") === 0) delete treeOpen[k]; }); }

  // ---------- timeline view ----------
  var tl = { clusters: {}, dots: {}, pos: {}, rows: [], start: null, nDays: 0, svgWrap: null, edgeG: null, bands: {}, ctrlKey: null, order: [] };
  function drawTimeline() {
    var box = $("claim-chart"), c = CL[state.claim];
    var stories = CS[state.claim];
    var start = c.adoption.reduce(function (m, a) { return a.d < m ? a.d : m; }, c.seed.d);
    var nDays = dayIndex(start, END) + 1;
    if (state.tlFrom == null) { state.tlFrom = 0; state.tlTo = nDays - 1; }
    if (tl.ctrlKey !== state.claim || !box.querySelector(".tl-ctrl")) {
      clear(box);
      tl.ctrlKey = state.claim;
      box.appendChild(rangeControl(stories, start, nDays));
      tl.svgWrap = el("div", { class: "tl-scroll", tabindex: "-1" });
      box.appendChild(tl.svgWrap);
      var tools = el("div", { class: "tl-tools" });
      var seg = el("div", { class: "seg", role: "group", "aria-label": "Citation lines" });
      segment(seg, [["sel", "Lines for the selected " + ND[0]], ["all", "All lines"]], state.lines, function (v) { state.lines = v; tlSvg(); });
      tools.appendChild(seg);
      box.appendChild(tools);
    }
    tl.start = start; tl.nDays = nDays;
    tlSvg();
  }
  function rangeControl(stories, start, nDays) {
    var wrap = el("div", { class: "tl-ctrl" });
    var counts = []; for (var i = 0; i < nDays; i++) counts.push(0);
    stories.forEach(function (s) { var k = dayIndex(start, s.d); if (k >= 0 && k < nDays) counts[k]++; });
    var max = Math.max.apply(null, counts.concat([1]));
    var head = el("div", { class: "tl-range-h" });
    var out = el("output", { class: "tl-out", "aria-live": "polite" });
    head.appendChild(el("span", { class: "tl-lab" }, UNIT === "year" ? "Years shown" : "Days shown"));
    head.appendChild(out);
    var reset = el("button", { type: "button", class: "tool" }, UNIT === "year" ? "All years" : "All days");
    head.appendChild(reset);
    wrap.appendChild(head);
    var track = el("div", { class: "tl-track" });
    var hs = sv("svg", { class: "tl-hist", viewBox: "0 0 " + nDays * 10 + " 30", preserveAspectRatio: "none", "aria-hidden": "true" });
    var bars = [];
    counts.forEach(function (n, i) { var h = n ? Math.max(2, 28 * Math.sqrt(n / max)) : 0; var r = sv("rect", { x: i * 10 + 1, y: 30 - h, width: 8, height: h }); hs.appendChild(r); bars.push(r); });
    track.appendChild(hs);
    var a = el("input", { type: "range", min: 0, max: nDays - 1, step: 1, value: state.tlFrom, "aria-label": "First day shown" });
    var b = el("input", { type: "range", min: 0, max: nDays - 1, step: 1, value: state.tlTo, "aria-label": "Last day shown" });
    track.appendChild(a); track.appendChild(b);
    wrap.appendChild(track);
    function sync(redraw) {
      var f = +a.value, t = +b.value;
      if (f > t) { if (this === a) b.value = f; else a.value = t; f = +a.value; t = +b.value; }
      state.tlFrom = f; state.tlTo = t;
      a.setAttribute("aria-valuetext", fmtDate(addDays(start, f))); b.setAttribute("aria-valuetext", fmtDate(addDays(start, t)));
      out.textContent = fmtDate(addDays(start, f)) + "–" + fmtDate(addDays(start, t)) + " · " + (t - f + 1) + " " + unitWord(t - f + 1);
      bars.forEach(function (r, i) { r.setAttribute("class", i >= f && i <= t ? "on" : ""); });
      if (redraw) tlSvg();
    }
    var tm;
    function onInput(ev) { sync.call(ev.target, false); clearTimeout(tm); tm = setTimeout(tlSvg, 40); }
    a.addEventListener("input", onInput); b.addEventListener("input", onInput);
    reset.addEventListener("click", function () { a.value = 0; b.value = nDays - 1; sync.call(a, true); });
    sync.call(a, false);
    return wrap;
  }
  function tlSvg() {
    var c = CL[state.claim], ci = CI[state.claim], stories = CS[state.claim], box = tl.svgWrap;
    var start = tl.start, from = state.tlFrom, to = state.tlTo;
    var rows = arr(c.adoption).map(function (a) { return a.o; });
    rows = [c.seed.o].concat(rows.filter(function (o) { return o !== c.seed.o; }));
    // With a story selected, rows follow it: the sources it relies on above (the origin at the top), its own
    // source in the middle, the sources that took it up below, and the claim's other sources last, greyed.
    var focus = tlFocusRows(rows);
    rows = focus.rows;
    var hasP0 = c.root === "person0";
    var rowList = (hasP0 ? ["person0"] : []).concat(rows);
    var narrow = (box.clientWidth || 800) < 560;
    var longest = rowList.reduce(function (m, o) { return Math.max(m, String(o === "person0" ? "Person 0" : shortName(o)).length); }, 8);
    var labelW = narrow ? 92 : Math.min(230, Math.max(132, longest * 6.4 + 16)), rowH = narrow ? 24 : 22, top = 40, bottom = 12;
    // clusters: one dot per outlet per day
    var cl = {}, inRange = [];
    stories.forEach(function (s) {
      var di = dayIndex(start, s.d); if (di < from || di > to) return;
      var k = s.o + "|" + s.d;
      if (!cl[k]) { cl[k] = { k: k, o: s.o, d: s.d, di: di, ids: [], prim: false, seed: false }; inRange.push(cl[k]); }
      cl[k].ids.push(s.id);
      if (s.p.indexOf(ci) >= 0) cl[k].prim = true;
      if (s.id === c.seed.id) cl[k].seed = true;
    });
    // semi-proportional days: quiet days narrow, busy days wider
    var nShow = to - from + 1, dayTot = [], dW = [], dX = [], tot = 0;
    for (var i = 0; i < nShow; i++) dayTot.push(0);
    stories.forEach(function (s) { var di = dayIndex(start, s.d) - from; if (di >= 0 && di < nShow) dayTot[di]++; });
    // A run of empty columns (3 or more years, 4 or more days) folds into one narrow column marked with its span.
    var FOLD = UNIT === "year" ? 3 : 4, hidden = {}, foldEnd = {};
    for (i = 0; i < nShow; i++) {
      if (dayTot[i]) continue;
      var j = i; while (j < nShow && !dayTot[j]) j++;
      if (j - i >= FOLD) { foldEnd[i] = j - 1; for (var k2 = i + 1; k2 < j; k2++) hidden[k2] = true; }
      i = j - 1;
    }
    var dMin = [], totMin = 0;
    dayTot.forEach(function (n, i) {
      var w, m;
      if (hidden[i]) { w = 0; m = 0; }
      else if (foldEnd[i] != null) { w = 34; m = 30; }
      else { w = n ? 22 + Math.min(26, 4 * Math.sqrt(n)) : (UNIT === "year" ? 8 : 12); m = n ? 20 : (UNIT === "year" ? 6 : 6); }
      dW.push(w); dMin.push(m); tot += w; totMin += m;
    });
    var avail = Math.max(200, (box.clientWidth || 800) - labelW - 12);
    if (tot < avail) { var f = avail / tot; dW = dW.map(function (w) { return w * f; }); tot = avail; }
    else if (totMin <= avail) { var kk = (avail - totMin) / (tot - totMin); dW = dW.map(function (w, i) { return dMin[i] + (w - dMin[i]) * kk; }); tot = avail; }
    else { dW = dMin; tot = totMin; }
    var acc = labelW; dW.forEach(function (w) { dX.push(acc); acc += w; });
    var W = Math.round(acc + 10), H = top + rowList.length * rowH + bottom;
    var svg = sv("svg", { width: W, height: H, viewBox: "0 0 " + W + " " + H, role: "group", "aria-label": "Timeline of " + c.label + ": " + rows.length + " " + NS[1] + ". Use arrow keys to move between dots." });
    var gg = sv("g", { class: "ax", "aria-hidden": "true" });
    for (i = 0; i < nShow; i++) {
      var d = addDays(start, from + i), p = parseDate(d), x = dX[i];
      if (hidden[i]) continue;
      if (foldEnd[i] != null) {
        var pe = parseDate(addDays(start, from + foldEnd[i])), cx = x + dW[i] / 2, zz = "M" + (cx - 3) + " " + (top - 6);
        for (var yy = top - 6; yy < H - bottom; yy += 8) zz += " L" + (cx + 3) + " " + (yy + 4) + " L" + (cx - 3) + " " + Math.min(yy + 8, H - bottom);
        gg.appendChild(sv("path", { d: zz, class: "ax-fold" }));
        var span = UNIT === "year" ? p.y + "\u2013" + String(pe.y).slice(UNIT === "year" && String(pe.y).slice(0, 2) === String(p.y).slice(0, 2) ? 2 : 0)
                                   : p.d + "\u2013" + pe.d + " " + MONTHS[pe.m - 1];
        var ft = sv("text", { x: cx, y: top - 10, "text-anchor": "middle", class: "ax-fold-l" }, span);
        ft.appendChild(sv("title", null, "Nothing in " + span));
        gg.appendChild(ft);
        continue;
      }
      gg.appendChild(sv("line", { x1: x, x2: x, y1: top - 6, y2: H - bottom, class: dayTot[i] ? "grid-day" : "grid-faint" }));
      if (UNIT === "year") {
        if (dayTot[i] && dW[i] >= 22) gg.appendChild(sv("text", { x: x + dW[i] / 2, y: top - 10, "text-anchor": "middle" }, String(p.y).slice(2)));
        if (i === 0 || (dayTot[i] && (dayTot[i - 1] === 0 || foldEnd[i - 1] != null || hidden[i - 1]) ) || p.y % 10 === 0) gg.appendChild(sv("text", { x: x + 2, y: top - 26, "text-anchor": "start", class: "ax-month" }, String(p.y)));
      } else {
        if (dW[i] >= 15) gg.appendChild(sv("text", { x: x + dW[i] / 2, y: top - 10, "text-anchor": "middle" }, p.d));
        if (i === 0 || p.d === 1) gg.appendChild(sv("text", { x: x + 2, y: top - 26, "text-anchor": "start", class: "ax-month" }, MONTHS[p.m - 1]));
      }
    }
    // row bands (hover highlight) and labels
    var bandG = sv("g", { class: "bands" }), labG = sv("g", { class: "row-lab" });
    tl.bands = {};
    labG.appendChild(sv("rect", { x: 0, y: 0, width: labelW, height: H, class: "lab-bg" }));
    rowList.forEach(function (o, r) {
      var y = top + r * rowH;
      var band = sv("rect", { x: 0, y: y, width: W, height: rowH, class: "row-band" + (r % 2 ? "" : " alt")
        + (focus.role[o] === "self" ? " row-self" : focus.role[o] === "rest" ? " row-rest" : "") });
      band.addEventListener("mouseenter", function () { band.classList.add("on"); });
      band.addEventListener("mouseleave", function () { band.classList.remove("on"); });
      bandG.appendChild(band); tl.bands[o] = band;
      labG.appendChild(sv("text", { x: labelW - 8, y: y + rowH / 2 + 4, "text-anchor": "end",
        class: o === "person0" ? "lab-p0" : focus.role[o] === "self" ? "lab-self" : focus.role[o] === "rest" ? "lab-rest" : null },
        o === "person0" ? "Person 0" : fitLabel(shortName(o), labelW - 12)));
      if (focus.split[r]) gg.appendChild(sv("line", { x1: 0, x2: W, y1: y, y2: y, class: "row-split" }));
    });
    svg.appendChild(bandG); svg.appendChild(gg); svg.appendChild(labG);
    tl.pos = {}; tl.clusters = cl; tl.dots = {};
    inRange.forEach(function (q) {
      var r = rowList.indexOf(q.o); if (r < 0) return;
      q.x = dX[q.di - from] + dW[q.di - from] / 2; q.y = top + r * rowH + rowH / 2;
      q.ids.forEach(function (id) { tl.pos[id] = q; });
    });
    var p0q = null;
    if (hasP0 && tl.pos[c.seed.id]) { p0q = { k: "person0", x: tl.pos[c.seed.id].x, y: top + rowH / 2, ids: ["person0"] }; tl.pos.person0 = p0q; }
    tl.edgeG = sv("g", { class: "edges" });
    svg.appendChild(tl.edgeG);
    var dg = sv("g", { class: "dots" });
    tl.order = [];
    function dotFor(q) {
      var n = q.ids.length, r = n > 1 ? Math.min(9, 4.6 + 1.5 * Math.sqrt(n - 1)) : (q.prim ? 4.2 : 3.6);
      var g = sv("g", { class: "c-dot" + (q.prim ? "" : " body") + (n > 1 ? " multi" : ""), tabindex: "-1", role: "button",
        "aria-label": fmtDate(q.d) + ", " + nm(q.o) + ": " + (n > 1 ? plural(n, ND[0], ND[1]) : ST[q.ids[0]].h) + (q.seed ? " (seed)" : "") });
      if (q.seed) g.appendChild(sv("circle", { cx: q.x, cy: q.y, r: r + 3.2, class: "c-seed-ring" }));
      g.appendChild(sv("circle", { cx: q.x, cy: q.y, r: r, class: "c-dot-c" }));
      if (n > 1) g.appendChild(sv("text", { x: q.x, y: q.y + 3.2, "text-anchor": "middle", class: "c-n" }, n));
      g.addEventListener("click", function () { pickCluster(q); });
      g.addEventListener("keydown", function (e) { tlKey(e, q); });
      g.addEventListener("mouseenter", function (e) {
        tl.bands[q.o] && tl.bands[q.o].classList.add("on");
        var rows2 = [["Date", fmtDate(q.d)], [cap(NS[0]), shortName(q.o)]];
        if (n > 1) rows2.push([cap(ND[1]), String(n)]);
        showTip(e, n > 1 ? ST[q.ids[0]].h + (n > 1 ? " …and " + (n - 1) + " more" : "") : ST[q.ids[0]].h, rows2);
        tlFocus(q.ids);
      });
      g.addEventListener("mouseleave", function () { tl.bands[q.o] && tl.bands[q.o].classList.remove("on"); hideTip(); tlFocus(null); });
      g.addEventListener("focus", function (e) { showTip(e, n > 1 ? nm(q.o) + ", " + fmtDate(q.d) + ": " + plural(n, ND[0], ND[1]) : ST[q.ids[0]].h, [["Date", fmtDate(q.d)], [cap(NS[0]), shortName(q.o)]]); tlFocus(q.ids); });
      g.addEventListener("blur", function () { hideTip(); tlFocus(null); });
      q.g = g;
      return g;
    }
    inRange.sort(function (a, b) { return a.y - b.y || a.x - b.x; });
    inRange.forEach(function (q) { if (q.x == null) return; dg.appendChild(dotFor(q)); tl.dots[q.k] = q; tl.order.push(q); });
    if (p0q) {
      var pg = sv("g", { class: "c-p0", tabindex: "-1", role: "button", "aria-label": SRC.person0.site_label });
      pg.appendChild(sv("circle", { cx: p0q.x, cy: p0q.y, r: 6.5 }));
      pg.addEventListener("click", function () { show("panel-claim", { type: "source", id: "person0" }); });
      pg.addEventListener("keydown", function (e) { tlKey(e, p0q); });
      pg.addEventListener("mouseenter", function (e) { showTip(e, "Person 0", [["", "placeholder, not identified"]]); tlFocus(["person0"]); });
      pg.addEventListener("mouseleave", function () { hideTip(); tlFocus(null); });
      dg.appendChild(pg); p0q.g = pg; tl.dots.person0 = p0q; tl.order.unshift(p0q);
    }
    svg.appendChild(dg);
    // the outlet labels stay pinned while the days scroll sideways
    svg.removeChild(labG); svg.appendChild(labG);
    var keepL = box.scrollLeft;
    clear(box).appendChild(svg);
    box.scrollLeft = keepL;
    function pin() { labG.setAttribute("transform", "translate(" + box.scrollLeft + ",0)"); }
    box.onscroll = pin; pin();
    if (!tl.order.length) box.appendChild(el("p", { class: "muted small tl-empty" }, "No " + ND[1] + " in these days."));
    var cur = currentCluster() || tl.order[0];
    if (cur && cur.g) cur.g.setAttribute("tabindex", "0");
    tlHighlight(true);
  }
  function tlFocusRows(rows) {
    var none = { rows: rows, role: {}, split: {} }, id = state.sel;
    if (typeof id !== "number" || !ST[id] || !CS[state.claim] || !CS[state.claim].some(function (s) { return s.id === id; })) return none;
    var inClaim = {}; CS[state.claim].forEach(function (s) { inClaim[s.id] = 1; });
    var up = [], seenUp = {}, path = pathTo(id) || [id];
    // upstream: the chain to the origin, nearest last, so the origin sits on top
    path.slice(1).reverse().forEach(function (x) { var o = typeof x === "number" && ST[x] ? ST[x].o : x; if (!seenUp[o]) { seenUp[o] = 1; up.push(o); } });
    var self = ST[id].o;
    // downstream: everything that reaches the story along citations, by distance
    var down = [], seenDown = {}, frontier = [id], seenId = {}; seenId[id] = 1;
    for (var lvl = 0; lvl < 6 && frontier.length; lvl++) {
      var next = [];
      frontier.forEach(function (x) { arr(IN[x]).forEach(function (e) {
        if (typeof e.f !== "number" || seenId[e.f] || !inClaim[e.f]) return;
        seenId[e.f] = 1; next.push(e.f); var o = ST[e.f].o;
        if (o !== self && !seenUp[o] && !seenDown[o]) { seenDown[o] = 1; down.push(o); }
      }); });
      frontier = next;
    }
    up = up.filter(function (o) { return o !== self; });
    var used = {}; up.concat([self], down).forEach(function (o) { used[o] = 1; });
    var rest = rows.filter(function (o) { return !used[o]; });
    var out = up.concat([self], down, rest), role = {}, split = {};
    up.forEach(function (o) { role[o] = "up"; }); role[self] = "self"; down.forEach(function (o) { role[o] = "down"; });
    rest.forEach(function (o) { role[o] = "rest"; });
    if (up.length) split[up.length] = 1;
    if (rest.length) split[up.length + 1 + down.length] = 1;
    return { rows: out, role: role, split: split };
  }
  function currentCluster() {
    if (state.selCluster && tl.dots[state.selCluster]) return tl.dots[state.selCluster];
    if (state.sel === "person0") return tl.dots.person0;
    return typeof state.sel === "number" ? tl.pos[state.sel] : null;
  }
  function pickCluster(q) {
    if (q.k === "person0") { show("panel-claim", { type: "source", id: "person0" }); return; }
    if (q.ids.length === 1) show("panel-claim", { type: "story", id: q.ids[0] });
    else show("panel-claim", { type: "cluster", o: q.o, d: q.d, ids: q.ids.slice() });
  }
  function tlKey(e, q) {
    var order = tl.order, i = order.indexOf(q), j = null;
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pickCluster(q); return; }
    if (e.key === "ArrowRight") j = i + 1;
    else if (e.key === "ArrowLeft") j = i - 1;
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      var dir = e.key === "ArrowDown" ? 1 : -1, best = null, bd = 1e9;
      order.forEach(function (o, k) { if ((o.y - q.y) * dir > 1) { var d = Math.abs(o.y - q.y) * 4 + Math.abs(o.x - q.x); if (d < bd) { bd = d; best = k; } } });
      j = best;
    } else if (e.key === "Home") j = 0; else if (e.key === "End") j = order.length - 1;
    if (j == null || j < 0 || j >= order.length) return;
    e.preventDefault();
    q.g.setAttribute("tabindex", "-1"); order[j].g.setAttribute("tabindex", "0"); order[j].g.focus();
  }
  // ancestors along the tree path, plus direct descendants
  function focusSet(ids) {
    var nodes = {}, edges = [];
    ids.forEach(function (id) {
      nodes[id] = 1;
      if (id === "person0") { arr(TREE.children.person0).forEach(function (k) { nodes[k] = 1; edges.push([k, "person0", true]); }); return; }
      var p = pathTo(id) || [id];
      for (var i = 0; i + 1 < p.length; i++) { nodes[p[i + 1]] = 1; var e = TREE.pedge[p[i]]; edges.push([p[i], p[i + 1], e && (e.r === "url" || e.r === "placeholder"), "up"]); }
      directKids(id).forEach(function (k) {
        nodes[k] = 1;
        var e = arr(OUT[k]).filter(function (x) { return x.t === id; })[0];
        edges.push([k, id, e && e.r === "url", "down"]);
      });
    });
    return { nodes: nodes, edges: edges };
  }
  function curve(a, b) {
    var dx = b.x - a.x;
    if (Math.abs(dx) < 1) { var bend = Math.min(30, Math.abs(b.y - a.y) * 0.3 + 8); return "M" + a.x + "," + a.y + " C" + (a.x + bend) + "," + a.y + " " + (b.x + bend) + "," + b.y + " " + b.x + "," + b.y; }
    return "M" + a.x + "," + a.y + " C" + (a.x + dx / 2) + "," + a.y + " " + (b.x - dx / 2) + "," + b.y + " " + b.x + "," + b.y;
  }
  function tlFocus(hoverIds) {
    if (!tl.edgeG) return;
    clear(tl.edgeG);
    if (state.lines === "all") {
      var seen = {};
      CS[state.claim].forEach(function (s) {
        arr(OUT[s.id]).forEach(function (e) {
          if (typeof e.t !== "number" || !TREE.inc[e.t]) return;
          var a = tl.pos[e.t], b = tl.pos[s.id]; if (!a || !b || a === b) return;
          var k = a.k + ">" + b.k + (e.r === "url"); if (seen[k]) return; seen[k] = 1;
          tl.edgeG.appendChild(sv("path", { d: curve(a, b), class: "c-edge faint" + (e.r === "url" ? "" : " inf") }));
        });
      });
      if (tl.pos.person0 && tl.pos[CL[state.claim].seed.id]) tl.edgeG.appendChild(sv("path", { d: curve(tl.pos.person0, tl.pos[CL[state.claim].seed.id]), class: "c-edge faint p0-edge" }));
    }
    var ids = hoverIds || (state.selCluster && tl.dots[state.selCluster] ? tl.dots[state.selCluster].ids : state.sel != null && tl.pos[state.sel] ? [state.sel] : null);
    var svg = tl.edgeG.ownerSVGElement;
    if (!ids) { if (svg) svg.classList.remove("focusing"); Object.keys(tl.dots).forEach(function (k) { tl.dots[k].g.classList.remove("on"); }); return; }
    var F = focusSet(ids), onK = {};
    Object.keys(F.nodes).forEach(function (n) { var q = tl.pos[n]; if (q) onK[q.k] = 1; });
    F.edges.forEach(function (e) {
      var a = tl.pos[e[1]], b = tl.pos[e[0]]; if (!a || !b || a === b) return;
      tl.edgeG.appendChild(sv("path", { d: curve(a, b), class: "c-edge hi" + (e[2] ? "" : " inf") + (e[3] === "down" ? " down" : "") + (e[1] === "person0" ? " p0-edge" : "") }));
    });
    if (svg) svg.classList.add("focusing");
    Object.keys(tl.dots).forEach(function (k) { tl.dots[k].g.classList.toggle("on", !!onK[k]); });
  }
  function tlHighlight(reveal) {
    if (!tl.svgWrap || !tl.svgWrap.isConnected) return;
    var cur = currentCluster();
    Object.keys(tl.dots).forEach(function (k) { tl.dots[k].g.classList.toggle("sel", tl.dots[k] === cur); });
    var old = tl.svgWrap.querySelector(".c-sel-ring"); if (old) old.parentNode.removeChild(old);
    if (cur && cur.g) {
      var rr = cur.k === "person0" ? 10 : (cur.ids.length > 1 ? Math.min(9, 4.6 + 1.5 * Math.sqrt(cur.ids.length - 1)) : 4.2) + (cur.seed ? 6.5 : 3.8);
      cur.g.appendChild(sv("circle", { cx: cur.x, cy: cur.y, r: rr, class: "c-sel-ring" }));
    }
    tlFocus(null);
    if (cur && reveal) {
      var box = tl.svgWrap;
      if (cur.x < box.scrollLeft + 140 || cur.x > box.scrollLeft + box.clientWidth - 40) box.scrollLeft = Math.max(0, cur.x - box.clientWidth / 2);
    } else if (!cur && typeof state.sel === "number" && TREE.inc[state.sel] && reveal) {
      // selected story is outside the day range: widen it
      var di = dayIndex(tl.start, ST[state.sel].d);
      if (di < state.tlFrom || di > state.tlTo) { state.tlFrom = Math.min(state.tlFrom, di); state.tlTo = Math.max(state.tlTo, di); tl.ctrlKey = null; drawTimeline(); }
    }
  }

  function adoptionTable(c) {
    var t = clear($("adopt-table"));
    var thead = el("thead"), tr = el("tr");
    ["#", cap(NS[0]), "First " + ND[0], "Date", UNIT === "year" ? "Lag (years)" : "Lag (days)", cap(ND[1])].forEach(function (h, i) { tr.appendChild(el("th", { scope: "col", class: i > 3 || i === 0 ? "r" : null }, h)); });
    thead.appendChild(tr); t.appendChild(thead);
    var tb = el("tbody");
    c.adoption.forEach(function (a, i) {
      var r = el("tr"), s = ST[a.id];
      r.appendChild(el("td", { class: "r" }, i + 1));
      r.appendChild(el("td", null, nm(a.o)));
      var td = el("td"); var b = el("button", { type: "button", class: "inline-btn left" }, s.h);
      b.addEventListener("click", function () { show("panel-claim", { type: "story", id: a.id }); $("claim-chart").scrollIntoView({ behavior: smooth(), block: "nearest" }); });
      td.appendChild(b); r.appendChild(td);
      r.appendChild(el("td", { class: "mono" }, fmtDate(a.d)));
      r.appendChild(el("td", { class: "r" }, a.lag < 0 ? "−" + (-a.lag) : a.lag));
      r.appendChild(el("td", { class: "r" }, a.n));
      tb.appendChild(r);
    });
    t.appendChild(tb);
  }

  // ---------- outlet network ----------
  var netNodes = {}, netEdges = [], netLabels = {}, netNb = {}, netPlace = {}, netCircles = [];
  function regionOf(s) {
    if (s.kind !== "outlet") return "documents";
    return s.in_corpus ? (s.region === "Europe" ? "europe" : s.region === "US" ? "us" : "other") : "outside";
  }
  function netMatch(s) {
    var r = state.region;
    if (r === "all") return true;
    if (r === "us") return s.kind === "outlet" && s.region === "US";
    if (r === "europe") return s.kind === "outlet" && s.region === "Europe";
    if (r === "outside") return s.kind === "outlet" && !s.in_corpus;
    return s.kind !== "outlet";
  }
  function netRegionOpts() {
    var S = arr(G.sources), o = [["all", "All"]];
    var eu = S.some(function (s) { return s.in_corpus && s.region === "Europe"; });
    if (eu) { o.push(["us", REGN.US]); o.push(["europe", REGN.Europe]); }
    if (S.some(function (s) { return !s.in_corpus && s.kind === "outlet"; })) o.push(["outside", "Outside the run"]);
    if (S.some(function (s) { return s.kind === "document"; })) o.push(["documents", "Documents"]);
    return o;
  }
  function setupNet() {
    segment($("net-edges"), [["strong", "3+ " + ND[1]], ["all", "All arrows"], ["none", "None"]], state.net, function (v) { state.net = v; drawNet(); });
    segment($("net-region"), netRegionOpts(), state.region, function (v) { state.region = v; drawNet(); });
    // Legend and filters list only the groups present; a run without regions reads "In the run".
    var hasEu = arr(G.sources).some(function (s) { return s.in_corpus && s.region === "Europe"; });
    var hasOut = arr(G.sources).some(function (s) { return !s.in_corpus && s.kind === "outlet"; });
    var hasDoc = arr(G.sources).some(function (s) { return s.kind === "document"; });
    document.querySelectorAll("#network .legend li").forEach(function (li) {
      var r = li.querySelector("[data-region]");
      if (r && r.getAttribute("data-region") === "Europe" && !hasEu) li.hidden = true;
      if (r && r.getAttribute("data-region") === "US" && !hasEu) li.textContent = "", li.appendChild(el("span", { class: "sw", style: "background:var(--fill-1)" })), li.appendChild(document.createTextNode(cap(NS[1]) + " in the run"));
      if (!r && /outside the run/.test(li.textContent) && !hasOut) li.hidden = true;
      if (!r && /Primary document/.test(li.textContent) && !hasDoc) li.hidden = true;
    });
    drawNet();
    show("panel-net", { type: "source", id: ((arr((G.pagerank || {}).outlets)[0]) || {}).k });
  }
  // Spacing pass over the saved layout: nodes that overlap (with room for a label) are pushed
  // apart, and nodes stranded far from the rest are drawn in. Fixed order and step count, so the
  // same data always gives the same picture.
  function netSpread(nodes, P, R, W, H, pad) {
    var n = nodes.length; if (n < 2) return;
    var cx = W / 2, cy = H / 2, i, j;
    var dist = nodes.map(function (s) { var q = P[s.k]; return Math.sqrt((q[0] - cx) * (q[0] - cx) + (q[1] - cy) * (q[1] - cy)); }).sort(function (a, b) { return a - b; });
    var reach = Math.max(60, dist[Math.floor(n * 0.6)] || 60), limit = Math.min(W, H) / 2 - pad / 2;
    nodes.forEach(function (s) {
      var q = P[s.k], dx = q[0] - cx, dy = q[1] - cy, d = Math.sqrt(dx * dx + dy * dy) || 1;
      var t = d / reach, nd = (t <= 1 ? t : 1 + Math.log(t) * 0.6) * limit * 0.62;
      P[s.k] = [cx + dx / d * nd, cy + dy / d * nd];
    });
    for (var it = 0; it < 220; it++) {
      for (i = 0; i < n; i++) {
        var a = nodes[i], pa = P[a.k], ra = R(a);
        for (j = i + 1; j < n; j++) {
          var b = nodes[j], pb = P[b.k], need = ra + R(b) + (W < 560 ? 12 : 30);
          var dx = pb[0] - pa[0], dy = pb[1] - pa[1], d2 = dx * dx + dy * dy;
          if (d2 >= need * need) continue;
          var d = Math.sqrt(d2);
          if (d < 0.01) { dx = Math.cos(i * 2.4 + j); dy = Math.sin(i * 2.4 + j); d = 1; }
          var push = (need - d) / 2 / d;
          pa[0] -= dx * push; pa[1] -= dy * push; pb[0] += dx * push; pb[1] += dy * push;
        }
      }
      for (i = 0; i < n; i++) {
        var q = P[nodes[i].k], r = R(nodes[i]);
        q[0] = Math.min(Math.max(q[0], pad / 2 + r), W - pad / 2 - r);
        q[1] = Math.min(Math.max(q[1], pad / 2 + r), H - pad / 2 - r);
      }
    }
  }
  function drawNet() {
    var box = $("net-chart");
    var lay = G.network_layout || { w: 1, h: 1 };
    var W = Math.max(320, Math.min(860, box.clientWidth || 760)), pad = W < 560 ? 30 : 54;
    var H = Math.round(pad * 2 + (W - pad * 2) * (lay.h / lay.w));
    var nodes = arr(G.sources).filter(function (s) { return s.xy; });
    var maxPr = Math.max.apply(null, nodes.map(function (s) { return s.pr; }));
    var rs = W < 560 ? 0.6 : 1;
    function R(s) { return s.kind === "anonymous_source" ? 7 : (3.5 + 20 * Math.sqrt(s.pr / maxPr)) * rs; }
    var P = {}, byK = {};
    nodes.forEach(function (s) { byK[s.k] = s; P[s.k] = [pad + s.xy[0] / lay.w * (W - 2 * pad), pad + s.xy[1] / lay.h * (H - 2 * pad)]; });
    netSpread(nodes, P, R, W, H, pad);
    var svg = sv("svg", { width: W, height: H, viewBox: "0 0 " + W + " " + H, role: "group", "aria-label": "Network of " + nodes.length + " sources. Arrows point from the citing outlet to the cited source." });
    var defs = sv("defs");
    [["arr", ""], ["arr-hi", " hi"]].forEach(function (m) {
      var mk = sv("marker", { id: m[0], viewBox: "0 0 10 10", refX: "9", refY: "5", markerWidth: "7", markerHeight: "7", markerUnits: "userSpaceOnUse", orient: "auto-start-reverse" });
      mk.appendChild(sv("path", { d: "M0,0 L10,5 L0,10 z", class: "arrow-head" + m[1] }));
      defs.appendChild(mk);
    });
    svg.appendChild(defs);
    var eg = sv("g", { class: "edges" });
    netEdges = []; netNb = {};
    nodes.forEach(function (s) { netNb[s.k] = {}; });
    arr(G.outlet_edges).forEach(function (e) {
      if (!P[e.f] || !P[e.t] || e.f === e.t) return;
      netNb[e.f][e.t] = 1; netNb[e.t][e.f] = 1;
      if (state.net === "none") return;
      if (state.net === "strong" && e.w < 3 && e.f !== "person0") return;
      var a = P[e.f], b = P[e.t], dx = b[0] - a[0], dy = b[1] - a[1], L = Math.sqrt(dx * dx + dy * dy) || 1;
      var ra = R(byK[e.f]) + 1, rb = R(byK[e.t]) + 2;
      var x1 = a[0] + dx / L * ra, y1 = a[1] + dy / L * ra, x2 = b[0] - dx / L * rb, y2 = b[1] - dy / L * rb;
      var line = sv("line", { x1: x1.toFixed(1), y1: y1.toFixed(1), x2: x2.toFixed(1), y2: y2.toFixed(1), class: "n-edge" + (e.f === "person0" ? " p0-edge" : ""), "stroke-width": Math.min(6, 0.6 + Math.sqrt(e.w) * 0.75).toFixed(2), "marker-end": "url(#arr)" });
      var title = sv("title", null, shortName(e.f) + " cites " + shortName(e.t) + ": " + plural(e.w, ND[0], ND[1]));
      line.appendChild(title);
      line.__f = e.f; line.__t = e.t;
      line.__off = !(netMatch(byK[e.f]) || netMatch(byK[e.t]));
      if (line.__off) line.classList.add("off");
      eg.appendChild(line); netEdges.push(line);
    });
    svg.appendChild(eg);
    // labels: greedy placement outside each node, largest first; labels that do not fit wait for hover
    var boxes = nodes.map(function (s) { var r = R(s); return [P[s.k][0] - r, P[s.k][1] - r, P[s.k][0] + r, P[s.k][1] + r]; });
    function hits(b) {
      if (b[0] < 2 || b[2] > W - 2 || b[1] < 2 || b[3] > H - 2) return true;
      for (var i = 0; i < boxes.length; i++) { var o = boxes[i]; if (b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]) return true; }
      return false;
    }
    var majorCut = nodes.filter(function (s) { return s.in_corpus; }).map(function (s) { return s.pr; }).sort(function (a, b) { return b - a; })[21] || 0;
    function isMajor(s) { return s.k === "person0" || (s.in_corpus && s.pr >= majorCut) || (s.kind === "document" && s.in_w >= 30) || (!s.in_corpus && s.kind === "outlet" && s.in_w >= 12); }
    var place = {};
    nodes.slice().sort(function (a, b) { return (isMajor(b) - isMajor(a)) || b.pr - a.pr; }).forEach(function (s) {
      var q = P[s.k], r = R(s), text = shortName(s.k), tw = text.length * 6.3 + 2, th = 12;
      var cands = [[r + 4, 0, "start"], [-(r + 4), 0, "end"], [0, -(r + 4), "middle"], [0, r + 4 + th, "middle"], [r * 0.75 + 3, -(r * 0.75 + 3), "start"], [r * 0.75 + 3, r * 0.75 + 3 + th * 0.7, "start"], [-(r * 0.75 + 3), -(r * 0.75 + 3), "end"], [-(r * 0.75 + 3), r * 0.75 + 3 + th * 0.7, "end"]];
      var chosen = null, fallback = null;
      cands.forEach(function (cd) {
        if (chosen) return;
        var x = q[0] + cd[0], y = q[1] + cd[1] + (cd[1] === 0 ? 4 : 0);
        var x0 = cd[2] === "start" ? x : cd[2] === "end" ? x - tw : x - tw / 2;
        var b = [x0 - 1, y - th + 2, x0 + tw + 1, y + 3];
        if (!fallback && b[0] > 0 && b[2] < W) fallback = { x: x, y: y, a: cd[2], b: b };
        if (!hits(b)) chosen = { x: x, y: y, a: cd[2], b: b };
      });
      var major = isMajor(s) && !!chosen && netMatch(s);
      var spot = chosen || fallback || { x: q[0] + r + 4, y: q[1] + 4, a: "start" };
      if (major) boxes.push(spot.b);
      place[s.k] = { x: spot.x, y: spot.y, a: spot.a, major: major, text: text, b: spot.b || [spot.x, spot.y - 10, spot.x + tw, spot.y + 3] };
    });
    netPlace = place; netCircles = nodes.map(function (s) { var r = R(s); return [s.k, P[s.k][0] - r, P[s.k][1] - r, P[s.k][0] + r, P[s.k][1] + r]; });
    var ng = sv("g", { class: "nodes" }), lg = sv("g", { class: "labels", "aria-hidden": "true" });
    netNodes = {}; netLabels = {};
    nodes.slice().sort(function (a, b) { return a.pr - b.pr; }).forEach(function (s) {
      var q = P[s.k], r = R(s), off = !netMatch(s);
      var g = sv("g", { class: "n-node" + (off ? " off" : ""), tabindex: off ? "-1" : "0", role: "button", "aria-label": s.name + ". PageRank " + fmtPr(s.pr) + ", cited by " + plural(s.in_w, ND[0], ND[1]) + "." });
      var cls = s.kind === "document" ? "n-doc" : s.kind === "anonymous_source" ? "n-p0" : s.in_corpus ? (s.region === "Europe" ? "n-eu" : "n-us") : "n-ext";
      if (s.kind === "document") g.appendChild(sv("rect", { x: q[0] - r * 0.89, y: q[1] - r * 0.89, width: r * 1.78, height: r * 1.78, class: cls }));
      else g.appendChild(sv("circle", { cx: q[0], cy: q[1], r: r, class: cls }));
      g.appendChild(sv("circle", { cx: q[0], cy: q[1], r: Math.max(r, 11), class: "n-hit" }));
      var pl = place[s.k];
      var t = sv("text", { x: pl.x.toFixed(1), y: pl.y.toFixed(1), "text-anchor": pl.a, class: "n-lab" + (s.in_corpus ? " strong" : "") + (pl.major ? "" : " minor") + (off ? " off" : "") }, pl.text);
      lg.appendChild(t); netLabels[s.k] = t;
      g.addEventListener("click", function () { state.netPinned = true; show("panel-net", { type: "source", id: s.k }); });
      g.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); state.netPinned = true; show("panel-net", { type: "source", id: s.k }); } else if (e.key === "Escape") { state.netPinned = false; netHighlight(null); } });
      g.addEventListener("mouseenter", function (e) { netHighlight(s.k); showTip(e, s.name, [["PageRank", fmtPr(s.pr)], ["Cited by", plural(s.in_w, ND[0], ND[1])], ["Cites", String(s.out_w)]]); });
      g.addEventListener("mouseleave", function () { hideTip(); netHighlight(state.netPinned ? state.netSel : null); });
      g.addEventListener("focus", function () { netHighlight(s.k); });
      g.addEventListener("blur", function () { netHighlight(state.netPinned ? state.netSel : null); });
      ng.appendChild(g); netNodes[s.k] = g;
    });
    svg.appendChild(ng); svg.appendChild(lg);
    svg.addEventListener("click", function (e) { if (e.target === svg) { state.netPinned = false; netHighlight(null); } });
    clear(box).appendChild(svg);
    box.classList.remove("skel");
    if (box.scrollWidth > box.clientWidth && !box.__scrolled) { box.scrollLeft = (box.scrollWidth - box.clientWidth) / 2; box.__scrolled = 1; }
    netHighlight(state.netPinned ? state.netSel : null);
  }
  function netHighlight(k) {
    Object.keys(netNodes).forEach(function (x) { netNodes[x].classList.toggle("sel", x === state.netSel && state.netPinned); });
    var svg = netNodes[Object.keys(netNodes)[0]] && netNodes[Object.keys(netNodes)[0]].ownerSVGElement;
    if (!svg) return;
    if (k == null || !netNb[k]) {
      svg.classList.remove("focusing");
      netEdges.forEach(function (l) { l.classList.remove("hi"); l.setAttribute("marker-end", "url(#arr)"); });
      Object.keys(netNodes).forEach(function (x) { netNodes[x].classList.remove("on"); netLabels[x].classList.remove("show"); });
      return;
    }
    svg.classList.add("focusing");
    var nb = {}; nb[k] = 1;
    netEdges.forEach(function (l) { var on = l.__f === k || l.__t === k; if (on) { nb[l.__f] = 1; nb[l.__t] = 1; } l.classList.toggle("hi", on); l.setAttribute("marker-end", on ? "url(#arr-hi)" : "url(#arr)"); });
    Object.keys(netNb[k]).forEach(function (x) { nb[x] = 1; });
    // labels on hover: the node itself, then its neighbours' visible labels, then minor ones that still fit
    var occ = [], show = {};
    function free(b) { for (var i = 0; i < occ.length; i++) { var o = occ[i]; if (b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]) return false; } return true; }
    netCircles.forEach(function (c) { if (nb[c[0]]) occ.push(c.slice(1)); });
    var order = Object.keys(nb).sort(function (a, b) { return (b === k) - (a === k) || (netPlace[b].major - netPlace[a].major) || ((SRC[b] && SRC[b].pr) - (SRC[a] && SRC[a].pr)); });
    order.forEach(function (x) { var pl = netPlace[x]; if (!pl) return; if (x === k || free(pl.b)) { show[x] = 1; occ.push(pl.b); } });
    Object.keys(netNodes).forEach(function (x) { netNodes[x].classList.toggle("on", !!nb[x]); netLabels[x].classList.toggle("show", !!show[x]); });
  }

  // ---------- rankings ----------
  function setupRanks() {
    segment($("rank-kind"), [["all", "All"], ["corpus", "The run's " + arr(G.sources).filter(function (x) { return x.in_corpus; }).length + " " + NS[1]], ["outside", "Outside the run"], ["document", "Documents"]], state.rankKind, function (v) { state.rankKind = v; rankOutlets(); });
    rankOutlets(); rankStories();
  }
  function rankOutlets() {
    var t = clear($("rank-outlets"));
    var thead = el("thead"), tr = el("tr");
    ["#", "Source", "PageRank", "Cited by", "Cites", "Role"].forEach(function (h, i) { tr.appendChild(el("th", { scope: "col", class: i === 0 || (i > 1 && i < 5) ? "r" : null }, h)); });
    thead.appendChild(tr); t.appendChild(thead);
    var list = arr(G.sources).slice().sort(function (a, b) { return b.pr - a.pr; }).filter(function (s) {
      return state.rankKind === "all" || (state.rankKind === "corpus" && s.in_corpus) || (state.rankKind === "outside" && s.kind === "outlet" && !s.in_corpus) || (state.rankKind === "document" && s.kind !== "outlet");
    }).slice(0, state.rankKind === "all" ? 30 : 40);
    var tb = el("tbody");
    list.forEach(function (s) {
      var r = el("tr");
      r.appendChild(el("td", { class: "r" }, RANK[s.k]));
      var td = el("td"); var b = el("button", { type: "button", class: "inline-btn left" }, s.name);
      b.addEventListener("click", function () { selectSource(s.k); });
      td.appendChild(b);
      td.appendChild(el("span", { class: "outlet-sub" }, s.kind === "outlet" ? (s.in_corpus ? "corpus · " : "outside · ") + (s.region || "") : s.kind === "document" ? "document" : "placeholder"));
      r.appendChild(td);
      r.appendChild(el("td", { class: "r" }, fmtPr(s.pr)));
      r.appendChild(el("td", { class: "r" }, s.in_w + " · " + s.in_outlets));
      r.appendChild(el("td", { class: "r" }, s.out_w));
      r.appendChild(el("td", null, s.role && s.role !== "other" ? s.role : ""));
      tb.appendChild(r);
    });
    t.appendChild(tb);
    t.insertBefore(el("caption", { class: "sr-table" }, "Sources ranked by PageRank. Cited by: " + ND[1] + " and " + NS[1] + "."), t.firstChild);
  }
  function rankStories() {
    var t = clear($("rank-stories"));
    var thead = el("thead"), tr = el("tr");
    ["#", cap(ND[0]), "PageRank", "Cited by"].forEach(function (h, i) { tr.appendChild(el("th", { scope: "col", class: i === 0 || i > 1 ? "r" : null }, h)); });
    thead.appendChild(tr); t.appendChild(thead);
    var tb = el("tbody");
    arr(G.pagerank.stories_top).slice(0, 30).forEach(function (x, i) {
      var s = ST[x.id], r = el("tr");
      r.appendChild(el("td", { class: "r" }, i + 1));
      var td = el("td");
      td.appendChild(link(s.u, s.h, "outlet-name"));
      var sub = el("span", { class: "outlet-sub" }, fmtDate(s.d) + " · " + nm(s.o) + " · ");
      var b = el("button", { type: "button", class: "inline-btn" }, "open in graph");
      b.addEventListener("click", function () { openStory(s.id); });
      sub.appendChild(b); td.appendChild(sub);
      r.appendChild(td);
      r.appendChild(el("td", { class: "r" }, (x.pr / 10000).toFixed(4)));
      r.appendChild(el("td", { class: "r" }, x.in));
      tb.appendChild(r);
    });
    t.appendChild(tb);
  }

  // ---------- public API (used by search.js) ----------
  function openStory(id) {
    var k = mainClaim(id);
    if (!k) return false;
    setClaim(k, id, true);
    return true;
  }
  function selectSource(k) {
    if (!SRC[k]) return;
    if (k === "person0") { focusPerson0(); return; }
    if (state.region !== "all" && !netMatch(SRC[k])) { state.region = "all"; segment($("net-region"), netRegionOpts(), "all", function (v) { state.region = v; drawNet(); }); drawNet(); }
    hist["panel-net"] = [];
    state.netPinned = true;
    show("panel-net", { type: "source", id: k });
    $("network").scrollIntoView({ behavior: smooth(), block: "start" });
    if (netNodes[k]) setTimeout(function () { netNodes[k].focus({ preventScroll: true }); }, REDUCED ? 0 : 400);
  }
  function focusPerson0() {
    if (state.view !== "tree") { state.view = "tree"; segment($("claim-view"), [["timeline", "Timeline"], ["tree", "Spread tree"]], "tree", function (v) { state.view = v; drawClaim(); }); }
    var spy = arr(G.claims).filter(function (c) { return c.root === "person0"; })[0];
    setClaim(spy ? spy.key : (arr(G.claims)[0] || {}).key, null, true);
    hist["panel-claim"] = [];
    show("panel-claim", { type: "source", id: "person0" });
    if (treeEls.person0) setTimeout(function () { treeEls.person0.focus({ preventScroll: true }); }, REDUCED ? 0 : 400);
  }
  function selectClaim(key) { setClaim(key, null, true); var o = cbItems.filter(function (x) { return x.__key === key; })[0]; if (o) setTimeout(function () { o.focus({ preventScroll: true }); }, REDUCED ? 0 : 400); }

  // ---------- boot ----------
  Promise.resolve((window.TRACEHOUND_SITE || {}).graph)
    .then(function (json) {
      G = json;
      if (G.nouns) { ND = G.nouns.document || ND; NS = G.nouns.source || NS; }
      var ds = arr(G.stories).map(function (s) { return s.d; }).filter(Boolean).sort();
      var mu = ((window.TRACEHOUND_SITE || {}).data || {}).meta || {}; if (mu.window && mu.window.from && mu.window.to) { BEGIN = String(mu.window.from).slice(0, 10); END = String(mu.window.to).slice(0, 10); } if (mu.unit ? mu.unit === "year" : (ds.length && dayIndex(ds[0], ds[ds.length - 1]) > 366)) UNIT = "year";
      if (arr(G.stories).length <= 200 || !arr(G.outlet_edges).some(function (x) { return x.w >= 3; })) state.net = "all";
      if (arr(G.stories).length <= 200) state.lines = "all";
      index(); renderTotals(); setupTreeTools(); setupClaim(); setupNet(); setupRanks();
      window.TracehoundExplore = window.JensenExplore = { G: G, shortName: shortName, mainClaim: mainClaim, selectClaim: selectClaim, selectSource: selectSource, openStory: openStory, focusPerson0: focusPerson0, claimStories: function (k) { return CS[k] ? CS[k].length : 0; } };
      window.dispatchEvent(new CustomEvent("jensen:graph"));
      var lastW = window.innerWidth, tm;
      window.addEventListener("resize", function () {
        clearTimeout(tm);
        tm = setTimeout(function () { if (window.innerWidth !== lastW) { lastW = window.innerWidth; tl.ctrlKey = null; drawClaim(); drawNet(); } }, 150);
      });
      if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () { if (state.view === "tree") treeLines(); });
    })
    .catch(function (err) {
      var b = $("claim-chart"); b.classList.remove("skel");
      clear(b).appendChild(el("p", { class: "err" }, "The graph data could not be loaded (" + err.message + ")."));
      if (window.console) console.error(err);
    });
})();
