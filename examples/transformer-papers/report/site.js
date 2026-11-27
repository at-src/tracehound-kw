/* tracehound report: renders the page from window.TRACEHOUND_SITE.data (site-data.js). No framework.
   All data text is written with textContent; HTML strings are never built from data. */
(function () {
  "use strict";

  var ELECTION = null;   // the run's event date, set when the data loads
  var PAGE_SIZE = 25;
  var SVGNS = "http://www.w3.org/2000/svg";
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var D = null;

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
  function num(v) { return typeof v === "number" && isFinite(v) ? v : 0; }
  function parseDate(s) { var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s || ""); return m ? { y: +m[1], m: +m[2], d: +m[3] } : null; }
  function fmtDate(s, withYear) {
    var p = parseDate(s); if (!p) return s || "";
    return p.d + " " + MONTHS[p.m - 1] + (withYear || YEARLY ? " " + p.y : "");
  }
  function fmtScore(v) {
    if (typeof v !== "number" || !isFinite(v)) return "n/a";
    var s = Math.abs(v).toFixed(2);
    return (v > 0 ? "+" : v < 0 ? "−" : "") + s;
  }
  function fmtInt(v) { return num(v).toLocaleString("en-GB"); }
  function fmtPct(v) { return Math.round(num(v)) + "%"; }
  function daysBetween(a, b) {
    var pa = parseDate(a), pb = parseDate(b); if (!pa || !pb) return 0;
    return Math.round((Date.UTC(pb.y, pb.m - 1, pb.d) - Date.UTC(pa.y, pa.m - 1, pa.d)) / 864e5) + 1;
  }
  function arr(x) { return Array.isArray(x) ? x : []; }

  // ---------- tooltip ----------
  var tip = $("tip");
  function showTip(evt, title, rows, extra) {
    clear(tip);
    tip.appendChild(el("b", null, title));
    rows.forEach(function (r) {
      var row = el("div", { class: "row" });
      row.appendChild(el("span", null, r[0])); row.appendChild(el("span", null, r[1]));
      tip.appendChild(row);
    });
    if (extra) tip.appendChild(el("div", { style: "margin-top:4px" }, extra));
    tip.classList.add("on");
    var x = evt.clientX, y = evt.clientY, w = tip.offsetWidth, h = tip.offsetHeight;
    var left = x + 14, top = y - h - 12;
    if (left + w > window.innerWidth - 8) left = x - w - 14;
    if (left < 8) left = 8;
    if (top < 8) top = y + 18;
    tip.style.left = left + "px"; tip.style.top = top + "px";
  }
  function hideTip() { tip.classList.remove("on"); }
  document.addEventListener("scroll", hideTip, { passive: true });

  // ---------- tiny markdown (paragraphs, lists, bold, italic, links) ----------
  function inline(parent, text) {
    var re = /(\*\*([^*]+)\*\*|\*([^*]+)\*|\[([^\]]+)\]\(([^)\s]+)\)|`([^`]+)`)/g, last = 0, m;
    while ((m = re.exec(text))) {
      if (m.index > last) parent.appendChild(document.createTextNode(text.slice(last, m.index)));
      if (m[2]) parent.appendChild(el("strong", null, m[2]));
      else if (m[3]) parent.appendChild(el("em", null, m[3]));
      else if (m[4]) parent.appendChild(link(m[5], m[4]));
      else if (m[6]) parent.appendChild(el("code", null, m[6]));
      last = re.lastIndex;
    }
    if (last < text.length) parent.appendChild(document.createTextNode(text.slice(last)));
  }
  function markdown(target, md) {
    clear(target);
    String(md || "").replace(/\r/g, "").split(/\n{2,}/).forEach(function (block) {
      var lines = block.split("\n").filter(function (l) { return l.trim(); });
      if (!lines.length) return;
      if (lines.every(function (l) { return /^\s*([-*]|\d+\.)\s+/.test(l); })) {
        var ordered = /^\s*\d+\./.test(lines[0]);
        var list = el(ordered ? "ol" : "ul");
        lines.forEach(function (l) { var li = el("li"); inline(li, l.replace(/^\s*([-*]|\d+\.)\s+/, "")); list.appendChild(li); });
        target.appendChild(list);
      } else if (/^#{1,6}\s/.test(lines[0])) {
        var h = el("h3"); inline(h, lines[0].replace(/^#+\s*/, "")); target.appendChild(h);
        if (lines.length > 1) { var p0 = el("p"); inline(p0, lines.slice(1).join(" ")); target.appendChild(p0); }
      } else {
        var p = el("p"); inline(p, lines.join(" ")); target.appendChild(p);
      }
    });
  }


  // ---------- market value ----------
  function renderMarket() {
    var M = D.market, box1 = $("chart-mcap");
    if (!M || !box1) return;
    var rows = arr(M.rows), sh = num(M.shares_bn) || 24.1;
    var bi = rows.findIndex(function (r) { return r.date === M.base_date; }); if (bi < 0) bi = 0;
    var base = rows[bi], last = rows[rows.length - 1];
    var cap = function (r) { return r.nvda * sh / 1000; };
    var pct = function (r, k) { return (r[k] / base[k] - 1) * 100; };
    var lost = cap(base) - cap(last);
    var st = clear($("mcap-stats"));
    [["$" + cap(base).toFixed(2) + "T", "value on " + fmtDate(base.date) + ", the day before the NYT report"],
     ["$" + cap(last).toFixed(2) + "T", "value on " + fmtDate(last.date, true)],
     ["−$" + lost.toFixed(2) + "T", "lost (" + pct(last, "nvda").toFixed(1).replace("-", "−") + "%)"],
     ["$" + last.nvda.toFixed(2), "share price, from $" + base.nvda.toFixed(2)]
    ].forEach(function (t) { var li = el("li"); li.appendChild(el("span", { class: "n" }, t[0])); li.appendChild(el("span", { class: "l" }, t[1])); st.appendChild(li); });
    var evAt = {}; arr(M.events).forEach(function (e) { evAt[e.date] = e.label; });
    function frame(box, h, lo, hi, fmtY, ticks, label) {
      clear(box);
      var f = chartFrame(box, h), svg = f.svg; svg.setAttribute("aria-label", label);
      f.m.l = 44; f.iw = f.W - f.m.l - f.m.r;
      var band = f.iw / rows.length, cx = function (i) { return f.m.l + band * i + band / 2; };
      var y = function (v) { return f.m.t + f.ih - ((v - lo) / (hi - lo)) * f.ih; };
      var grid = sv("g", { class: "grid" }), ax = sv("g", { class: "ax" });
      ticks.forEach(function (v) { grid.appendChild(sv("line", { x1: f.m.l, x2: f.W - f.m.r, y1: y(v), y2: y(v) })); ax.appendChild(sv("text", { x: f.m.l - 6, y: y(v) + 4, "text-anchor": "end" }, fmtY(v))); });
      svg.appendChild(grid);
      var n = 0;
      rows.forEach(function (r, i) {
        if (!evAt[r.date]) return; n++;
        svg.appendChild(sv("line", { x1: cx(i), x2: cx(i), y1: f.m.t - 6, y2: f.H - f.m.b, class: "mk-ev" }));
        svg.appendChild(sv("circle", { cx: cx(i), cy: f.m.t - 14, r: 8, class: "mk-ev-dot" }));
        svg.appendChild(sv("text", { x: cx(i), y: f.m.t - 10, "text-anchor": "middle", class: "mk-ev-n" }, String(n)));
      });
      var step = f.narrow ? 4 : 2;
      rows.forEach(function (r, i) { if (i % step && i !== rows.length - 1) return; var p = parseDate(r.date); if (!p) return; ax.appendChild(sv("text", { x: cx(i), y: f.H - f.m.b + 16, "text-anchor": "middle" }, fmtDate(r.date))); });
      svg.appendChild(ax);
      box.appendChild(svg);
      return { f: f, svg: svg, cx: cx, y: y, band: band };
    }
    function line(c, key, fn, cls) {
      var d = ""; rows.forEach(function (r, i) { d += (i ? "L" : "M") + c.cx(i).toFixed(1) + "," + c.y(fn(r)).toFixed(1); });
      c.svg.appendChild(sv("path", { d: d, class: cls }));
    }
    function hover(c, rowsFor) {
      var cross = sv("line", { y1: c.f.m.t, y2: c.f.H - c.f.m.b, class: "crosshair", visibility: "hidden" });
      c.svg.appendChild(cross);
      var hit = sv("rect", { x: c.f.m.l, y: c.f.m.t, width: c.f.iw, height: c.f.ih, class: "hit" });
      hit.addEventListener("mousemove", function (e) {
        var r = c.svg.getBoundingClientRect(), sx = (e.clientX - r.left) * (c.f.W / r.width);
        var i = Math.max(0, Math.min(rows.length - 1, Math.floor((sx - c.f.m.l) / c.band)));
        cross.setAttribute("x1", c.cx(i)); cross.setAttribute("x2", c.cx(i)); cross.setAttribute("visibility", "visible");
        showTip(e, fmtDate(rows[i].date, true), rowsFor(rows[i]), evAt[rows[i].date] || null);
      });
      hit.addEventListener("mouseleave", function () { cross.setAttribute("visibility", "hidden"); hideTip(); });
      c.svg.appendChild(hit);
    }
    var sm = function (v) { return (v < 0 ? "−" : v > 0 ? "+" : "") + Math.abs(v).toFixed(1) + "%"; };
    var c1 = frame(box1, box1.clientWidth < 560 ? 220 : 260, 3.5, 5.5, function (v) { return "$" + v.toFixed(1) + "T"; }, [3.5, 4, 4.5, 5, 5.5], "Line chart of Nvidia's market value per trading day, in trillions of dollars");
    line(c1, "nvda", cap, "mk-nvda");
    c1.svg.appendChild(sv("circle", { cx: c1.cx(rows.length - 1), cy: c1.y(cap(last)), r: 4, class: "mk-end" }));
    hover(c1, function (r) { return [["Market value", "$" + cap(r).toFixed(2) + "T"], ["Close", "$" + r.nvda.toFixed(2)]]; });
    var lg = clear($("mcap-events")); var k = 0;
    rows.forEach(function (r) { if (evAt[r.date]) { k++; lg.appendChild(el("li", null, k + ". " + fmtDate(r.date) + ": " + evAt[r.date])); } });
    $("mcap-source").textContent = M.source;
  }

  // ---------- hero ----------
  var REG = { US: "US", Europe: "Europe" };
  var YEARLY = false;   // long runs count by year, not by day
  var NOUN = { d1: "story", dn: "stories", s1: "outlet", sn: "outlets" };
  function Cap(x) { x = String(x || ""); return x.charAt(0).toUpperCase() + x.slice(1); }
  // Sections whose data the run does not have are hidden, and the rest are numbered in order.
  function sectionsFor(D) {
    var hide = { facts: !(window.TRACEHOUND_SITE || {}).language, market: !D.market, exits: !D.baseline, topics: !arr(D.topics).length && !arr(D.framing).length,
                 compare: !D.election && !D.region_compare, timeline: !arr(D.timeline).length };
    Object.keys(hide).forEach(function (id) { var s = document.getElementById(id); if (s && hide[id]) s.hidden = true; });
    var no = 0;
    Array.prototype.forEach.call(document.querySelectorAll("main section.block"), function (s) {
      if (s.hidden) return;
      var n = s.querySelector(".sec-no"); no += 1; if (n) n.textContent = String(no).padStart(2, "0");
    });
    if ((D.meta || {}).unit === "year") {
      document.querySelectorAll("#volume h2, #volume .sec-dek, #volume .chart-title, #volume summary").forEach(function (e) {
        e.textContent = e.textContent.replace("Day by day", "Year by year").replace(/per day/g, "per year")
          .replace("each day", "each year").replace("daily numbers", "yearly numbers");
      });
    }
    var Dn = NOUN.dn.charAt(0).toUpperCase() + NOUN.dn.slice(1);
    document.querySelectorAll("#volume .sec-dek, #volume .chart-title").forEach(function (e) { e.textContent = e.textContent.replace(/^Documents/, Dn); });
    if (!ELECTION && !(D.meta || {}).event_date) document.querySelectorAll("#volume .legend li").forEach(function (li) { if (/Event date/.test(li.textContent)) li.hidden = true; });    document.querySelectorAll("[data-noun]").forEach(function (e) { e.textContent = NOUN[e.getAttribute("data-noun")] || e.textContent; });
    document.querySelectorAll("[data-region]").forEach(function (e) { e.textContent = REG[e.getAttribute("data-region")] || e.textContent; });
  }
  function renderHero() {
    var m = D.meta || {};
    if (m.title) { $("title").textContent = m.title; document.title = m.title; }
    var w = m.window || {};
    $("strip-window").textContent = fmtDate(w.from, String(w.from).slice(0, 4) !== String(w.to).slice(0, 4)) + "–" + fmtDate(w.to, true);
    var days = arr(D.daily).length || daysBetween(w.from, w.to);
    var sub = $("subtitle");
    if (sub && m.stories_total && m.outlets_scanned) {
      sub.textContent = fmtInt(m.stories_total) + " " + NOUN.dn + (m.subject ? " about " + m.subject : "") + " from " +
        fmtInt(m.outlets_scanned) + " " + (m.outlets_scanned === 1 ? NOUN.s1 : NOUN.sn) + ", " + fmtDate(w.from, String(w.from).slice(0, 4) !== String(w.to).slice(0, 4)) + "–" + fmtDate(w.to, true) +
        ". Pick a claim to see who carried it first and who cited whom.";
    }
    var totals = [
      [m.stories_total, NOUN.dn],
      [m.outlets_scanned, NOUN.sn],
      [days, YEARLY ? "years" : "days"]
    ];
    var ul = clear($("totals"));
    totals.forEach(function (t) {
      var li = el("li");
      li.appendChild(el("span", { class: "n" }, fmtInt(t[0])));
      li.appendChild(el("span", { class: "l" }, t[1]));
      ul.appendChild(li);
    });
  }

  // ---------- findings ----------
  function renderFindings() {
    var ol = clear($("findings-list"));
    arr(D.headline_findings).forEach(function (f, i) {
      var li = el("li");
      li.appendChild(el("span", { class: "f-no" }, String(i + 1).padStart(2, "0")));
      li.appendChild(el("h3", null, f.title));
      li.appendChild(el("p", null, f.detail));
      ol.appendChild(li);
    });
    var ec = D.explore_card;
    if (ec && ec.title) {
      var li2 = el("li", { class: "f-explore" });
      li2.appendChild(el("span", { class: "f-no" }, String(arr(D.headline_findings).length + 1).padStart(2, "0") + " · Graph"));
      li2.appendChild(el("h3", null, ec.title));
      li2.appendChild(el("p", null, ec.detail));
      var pa = el("p", { class: "f-link" });
      pa.appendChild(el("a", { href: "#claim" }, "Open the citation graph →"));
      li2.appendChild(pa);
      ol.appendChild(li2);
    }
  }

  // ---------- timeline ----------
  function renderTimeline() {
    var ol = clear($("timeline-list"));
    arr(D.timeline).forEach(function (t, i) {
      var li = el("li");
      var date = el("div", { class: "t-date" }, fmtDate(t.date));
      li.appendChild(date);
      li.appendChild(el("div", { class: "t-dot", "aria-hidden": "true" }));
      var body = el("div", { class: "t-body" });
      var ev = el("p", { class: "t-event" });
      ev.appendChild(el("span", { class: "mono muted", style: "font-size:13px;margin-right:8px" }, (i + 1) + "."));
      ev.appendChild(document.createTextNode(t.event || ""));
      body.appendChild(ev);
      if (t.first_outlet || t.first_headline) {
        var p = el("p", { class: "t-first" });
        p.appendChild(document.createTextNode("First reported by " + (t.first_outlet || "unknown") + (t.first_headline ? ": " : "")));
        if (t.first_headline) p.appendChild(link(t.url, "“" + t.first_headline + "”"));
        body.appendChild(p);
      }
      li.appendChild(body);
      ol.appendChild(li);
    });
  }

  // ---------- charts ----------
  function niceMax(v) {
    if (v <= 5) return 5;
    var p = Math.pow(10, Math.floor(Math.log10(v))), n = v / p;
    var s = n <= 1 ? 1 : n <= 1.2 ? 1.2 : n <= 1.6 ? 1.6 : n <= 2 ? 2 : n <= 2.4 ? 2.4 : n <= 3 ? 3 : n <= 4 ? 4 : n <= 5 ? 5 : n <= 6 ? 6 : n <= 8 ? 8 : 10;
    return s * p;
  }
  function eventsByDate() {
    var map = {};
    arr(D.timeline).forEach(function (t, i) { (map[t.date] = map[t.date] || []).push({ n: i + 1, text: t.event }); });
    return map;
  }
  function chartFrame(box, height) {
    var W = Math.max(280, Math.round(box.clientWidth || 600));
    var narrow = W < 560;
    var m = { t: 28, r: 8, b: 30, l: 34 };
    var svg = sv("svg", { viewBox: "0 0 " + W + " " + height, width: W, height: height, role: "img" });
    return { svg: svg, W: W, H: height, m: m, narrow: narrow, iw: W - m.l - m.r, ih: height - m.t - m.b };
  }
  function xLabels(f, g, days, band) {
    // One label per column while they fit, then every n-th, so labels never overlap.
    var fit = Math.max(1, Math.floor(band * days.length / (YEARLY ? 34 : 26)));
    var step = Math.max(f.narrow ? 3 : 1, Math.ceil(days.length / fit));
    days.forEach(function (d, i) {
      if (i % step !== 0 && i !== days.length - 1) return;
      if (i === days.length - 1 && (i % step) !== 0 && (i % step) < Math.max(2, step / 2)) return;
      var p = parseDate(d.date); if (!p) return;
      var lab = YEARLY ? (d.gap_to ? p.y + "\u2013" + String(d.gap_to).slice(2, 4) : String(p.y)) : (i === 0 || p.d === 1) ? p.d + " " + MONTHS[p.m - 1] : String(p.d);
      g.appendChild(sv("text", { x: f.m.l + band * i + band / 2, y: f.H - f.m.b + 16, "text-anchor": "middle" }, lab));
    });
  }
  function markers(f, svg, days, band, labelTop) {
    var evs = eventsByDate();
    var g = sv("g", { "aria-hidden": "true" }), lastEnd = -1e9;
    days.forEach(function (d, i) {
      var isEl = d.date === ELECTION, ev = evs[d.date];
      if (!isEl && !ev) return;
      var x = f.m.l + band * i + band / 2;
      g.appendChild(sv("line", { x1: x, x2: x, y1: f.m.t - 6, y2: f.H - f.m.b, class: "mark-line" }));
      var parts = [];
      if (isEl) parts.push("Event");
      if (ev && labelTop) { var ns = ev.map(function (e) { return e.n; }); parts.push(ns.length > 2 && ns[ns.length - 1] - ns[0] === ns.length - 1 ? ns[0] + "\u2013" + ns[ns.length - 1] : ns.join(",")); }
      var lab = parts.join(" \u00b7 "), half = lab.length * 3.2 + 3;
      // Labels that would touch the previous one are left to the tooltip.
      if (parts.length && x - half > lastEnd) { lastEnd = x + half; } else { parts = []; }
      if (parts.length) g.appendChild(sv("text", { x: x, y: f.m.t - 10, "text-anchor": "middle", class: "mark-label" }, parts.join(" · ")));
    });
    svg.appendChild(g);
  }
  function eventText(date) {
    var out = [];
    if (date === ELECTION) out.push("Event date");
    (eventsByDate()[date] || []).forEach(function (e) { out.push(e.n + ". " + e.text); });
    return out.join("; ");
  }

  function renderVolume() {
    var box = clear($("chart-volume"));
    var days = arr(D.daily);
    if (!days.length) { box.appendChild(el("p", { class: "empty" }, "No daily data.")); return; }
    var f = chartFrame(box, box.clientWidth < 560 ? 240 : 300), svg = f.svg;
    svg.setAttribute("aria-label", "Stacked bar chart per day, by region group");
    var max = niceMax(Math.max.apply(null, days.map(function (d) { return num(d.total) || (num(d.by_region && d.by_region.US) + num(d.by_region && d.by_region.Europe)); })));
    var y = function (v) { return f.m.t + f.ih - (v / max) * f.ih; };
    var band = f.iw / days.length, bw = Math.max(3, Math.min(28, band * 0.68));
    var grid = sv("g", { class: "grid" }), ax = sv("g", { class: "ax" });
    var nT = max <= 8 ? max : max <= 10 ? 5 : 4;
    for (var k = 0; k <= nT; k++) {
      var v = max * k / nT, yy = y(v);
      grid.appendChild(sv("line", { x1: f.m.l, x2: f.W - f.m.r, y1: yy, y2: yy }));
      ax.appendChild(sv("text", { x: f.m.l - 6, y: yy + 4, "text-anchor": "end" }, Number.isInteger(v) ? v : v.toFixed(1)));
    }
    svg.appendChild(grid);
    markers(f, svg, days, band, true);
    var bars = sv("g");
    days.forEach(function (d, i) {
      var eu = num(d.by_region && d.by_region.Europe), us = Math.max(num(d.by_region && d.by_region.US), num(d.total) - eu);
      var x = f.m.l + band * i + (band - bw) / 2, base = y(0);
      var hUS = base - y(us), hEU = base - y(eu), gap = (us && eu) ? 2 : 0;
      if (us) bars.appendChild(sv("path", { d: barPath(x, base - hUS, bw, hUS, eu ? 0 : 3), class: "bar-us" }));
      if (eu) bars.appendChild(sv("path", { d: barPath(x, base - hUS - gap - hEU, bw, Math.max(1, hEU), 3), class: "bar-eu" }));
    });
    svg.appendChild(bars);
    if (!days.some(function (d) { return num(d.by_region && d.by_region.Europe); })) { var lg = document.querySelector("#volume .legend"); if (lg && !ELECTION) lg.hidden = true; else if (lg) lg.querySelectorAll("li").forEach(function (li) { if (li.querySelector("[data-region]")) li.hidden = true; }); var ct = document.querySelector("#volume .chart-title"); if (ct) ct.textContent = ct.textContent.replace(", by region", ""); }
    ax.appendChild(sv("line", { x1: f.m.l, x2: f.W - f.m.r, y1: y(0), y2: y(0), style: "stroke:var(--ink-3)" }));
    xLabels(f, ax, days, band);
    svg.appendChild(ax);
    var hits = sv("g");
    days.forEach(function (d, i) {
      var r = sv("rect", { x: f.m.l + band * i, y: f.m.t, width: band, height: f.ih, class: "hit" });
      var h = function (e) {
        var eu = num(d.by_region && d.by_region.Europe), us = Math.max(num(d.by_region && d.by_region.US), num(d.total) - eu);
        showTip(e, YEARLY ? String(d.date).slice(0, 4) + (d.gap_to ? "\u2013" + String(d.gap_to).slice(0, 4) + ", nothing" : "") : fmtDate(d.date, true), [[REG.US, us], [REG.Europe, eu], ["Total", num(d.total) || us + eu], ["Mean score", d.total ? fmtScore(d.mean_score) : "n/a"]], eventText(d.date) || null);
      };
      r.addEventListener("pointermove", h); r.addEventListener("pointerdown", h); r.addEventListener("pointerleave", hideTip);
      hits.appendChild(r);
    });
    svg.appendChild(hits);
    box.appendChild(svg);
  }
  function barPath(x, yTop, w, h, r) {
    if (h <= 0) return "";
    r = Math.min(r, w / 2, h);
    var b = yTop + h;
    return "M" + x + "," + b + "V" + (yTop + r) + "Q" + x + "," + yTop + " " + (x + r) + "," + yTop +
      "H" + (x + w - r) + "Q" + (x + w) + "," + yTop + " " + (x + w) + "," + (yTop + r) + "V" + b + "Z";
  }

  function renderScore() {
    var box = clear($("chart-score"));
    var days = arr(D.daily);
    if (!days.length || !days.some(function (d) { return d.mean_score != null; })) {
      // No tone was measured for this run: the tone chart is left out.
      if (box.parentNode) box.parentNode.hidden = true;
      return;
    }
    var f = chartFrame(box, box.clientWidth < 560 ? 180 : 200), svg = f.svg;
    svg.setAttribute("aria-label", "Line chart of mean tone per day, from minus 2 to plus 2");
    var y = function (v) { return f.m.t + f.ih - ((v + 2) / 4) * f.ih; };
    var band = f.iw / days.length;
    var cx = function (i) { return f.m.l + band * i + band / 2; };
    var grid = sv("g", { class: "grid" }), ax = sv("g", { class: "ax" });
    [-2, -1, 0, 1, 2].forEach(function (v) {
      if (v !== 0) grid.appendChild(sv("line", { x1: f.m.l, x2: f.W - f.m.r, y1: y(v), y2: y(v) }));
      ax.appendChild(sv("text", { x: f.m.l - 6, y: y(v) + 4, "text-anchor": "end" }, v > 0 ? "+" + v : v < 0 ? "−" + (-v) : "0"));
    });
    svg.appendChild(grid);
    svg.appendChild(sv("line", { x1: f.m.l, x2: f.W - f.m.r, y1: y(0), y2: y(0), class: "zero-line" }));
    markers(f, svg, days, band, false);
    var d = "", pen = false, pts = [];
    days.forEach(function (row, i) {
      if (!num(row.total) || typeof row.mean_score !== "number") { pen = false; return; }
      var X = cx(i), Y = y(Math.max(-2, Math.min(2, row.mean_score)));
      d += (pen ? "L" : "M") + X.toFixed(1) + "," + Y.toFixed(1); pen = true; pts.push([X, Y, i]);
    });
    svg.appendChild(sv("path", { d: d, class: "score-line" }));
    pts.forEach(function (p, j) {
      var lone = (j === 0 || pts[j - 1][2] !== p[2] - 1) && (j === pts.length - 1 || pts[j + 1][2] !== p[2] + 1);
      if (lone) svg.appendChild(sv("circle", { cx: p[0], cy: p[1], r: 3, class: "score-dot" }));
    });
    xLabels(f, ax, days, band);
    svg.appendChild(ax);
    var cross = sv("line", { y1: f.m.t, y2: f.H - f.m.b, class: "crosshair", visibility: "hidden" });
    var dot = sv("circle", { r: 4.5, class: "score-dot", visibility: "hidden" });
    svg.appendChild(cross); svg.appendChild(dot);
    var hit = sv("rect", { x: f.m.l, y: f.m.t, width: f.iw, height: f.ih, class: "hit" });
    var move = function (e) {
      var r = svg.getBoundingClientRect(), sx = (e.clientX - r.left) * (f.W / r.width);
      var i = Math.max(0, Math.min(days.length - 1, Math.floor((sx - f.m.l) / band))), row = days[i];
      cross.setAttribute("x1", cx(i)); cross.setAttribute("x2", cx(i)); cross.setAttribute("visibility", "visible");
      if (num(row.total)) { dot.setAttribute("cx", cx(i)); dot.setAttribute("cy", y(row.mean_score)); dot.setAttribute("visibility", "visible"); }
      else dot.setAttribute("visibility", "hidden");
      showTip(e, fmtDate(row.date, true), [["Mean score", num(row.total) ? fmtScore(row.mean_score) : "no " + NOUN.dn], ["Negative", num(row.negative)], ["Neutral", num(row.neutral)], ["Positive", num(row.positive)]], eventText(row.date) || null);
    };
    hit.addEventListener("pointermove", move); hit.addEventListener("pointerdown", move);
    hit.addEventListener("pointerleave", function () { hideTip(); cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); });
    svg.appendChild(hit);
    box.appendChild(svg);
  }

  function renderDailyTable() {
    var t = clear($("daily-table"));
    var head = el("tr");
    ["Date", REG.US, REG.Europe, "Total", "Negative", "Neutral", "Positive", "Mean score"].forEach(function (h, i) { head.appendChild(el("th", { class: i ? "r" : null, scope: "col" }, h)); });
    var thead = el("thead"); thead.appendChild(head); t.appendChild(thead);
    var tb = el("tbody");
    arr(D.daily).forEach(function (d) {
      var tr = el("tr");
      tr.appendChild(el("td", null, YEARLY ? String(d.date).slice(0, 4) + (d.gap_to ? "\u2013" + String(d.gap_to).slice(0, 4) + " (none)" : "") : fmtDate(d.date)));
      [num(d.by_region && d.by_region.US), num(d.by_region && d.by_region.Europe), num(d.total), num(d.negative), num(d.neutral), num(d.positive)].forEach(function (v) { tr.appendChild(el("td", { class: "r" }, v)); });
      tr.appendChild(el("td", { class: "r" }, num(d.total) ? fmtScore(d.mean_score) : "–"));
      tb.appendChild(tr);
    });
    t.appendChild(tb);
  }

  // ---------- outlets ----------
  var outletState = { key: "stories", dir: -1, region: "All" };
  var OUTLET_COLS = [
    { key: "name", label: Cap(NOUN.s1), num: false },
    { key: "stories", label: Cap(NOUN.dn), num: true },
    { key: "citations_received", label: "Cited", num: true },
    { key: "pct_negative", label: "% negative", num: true },
    { key: "mean_score", label: "Mean score", num: true },
    { key: "opinion_share", label: "Opinion", num: true },
    { key: "completeness", label: "Completeness", num: false },
    { key: "first", label: "First " + NOUN.d1, num: false, nosort: true }
  ];
  var COMP_RANK = { high: 3, medium: 2, low: 1 };
  function renderOutletControls() {
    var seg = clear($("outlet-region"));
    var regions = ["All"].concat(uniq(arr(D.outlets).map(function (o) { return o.region; })));
    regions.forEach(function (r) {
      var b = el("button", { type: "button", "aria-pressed": String(outletState.region === r) }, r);
      b.addEventListener("click", function () { outletState.region = r; renderOutletControls(); renderOutlets(); });
      seg.appendChild(b);
    });
    var sel = $("outlet-sort");
    if (!sel) {
      var lab = el("label", { class: "phone-only" }, "Sort by");
      sel = el("select", { id: "outlet-sort" });
      lab.appendChild(sel); seg.parentNode.appendChild(lab);
      sel.addEventListener("change", function () { var p = this.value.split(":"); outletState.key = p[0]; outletState.dir = +p[1]; renderOutlets(); });
    }
    var opts = [];
    OUTLET_COLS.forEach(function (c) { if (c.nosort) return; if (c.num || c.key === "completeness") opts.push([c.key + ":-1", c.label + " (high to low)"], [c.key + ":1", c.label + " (low to high)"]); else opts.push([c.key + ":1", c.label + " (A to Z)"]); });
    fillSelect(sel, opts, outletState.key + ":" + outletState.dir);
  }
  function renderOutlets() {
    var t = clear($("outlet-table"));
    var thead = el("thead"), hr = el("tr");
    OUTLET_COLS.forEach(function (c) {
      var th = el("th", { scope: "col", class: c.num ? "r" : null });
      if (c.nosort) th.textContent = c.label;
      else {
        if (outletState.key === c.key) th.setAttribute("aria-sort", outletState.dir < 0 ? "descending" : "ascending");
        var b = el("button", { type: "button" }, c.label);
        b.addEventListener("click", function () {
          if (outletState.key === c.key) outletState.dir *= -1; else { outletState.key = c.key; outletState.dir = c.num || c.key === "completeness" ? -1 : 1; }
          renderOutlets();
          var s2 = $("outlet-sort"); if (s2) s2.value = outletState.key + ":" + outletState.dir;
        });
        th.appendChild(b);
      }
      hr.appendChild(th);
    });
    thead.appendChild(hr); t.appendChild(thead);
    var rows = arr(D.outlets).filter(function (o) { return outletState.region === "All" || o.region === outletState.region; });
    var k = outletState.key, dir = outletState.dir;
    rows.sort(function (a, b) {
      var va = k === "completeness" ? COMP_RANK[a.completeness] || 0 : a[k], vb = k === "completeness" ? COMP_RANK[b.completeness] || 0 : b[k];
      if (typeof va === "string" || typeof vb === "string") return dir * String(va || "").localeCompare(String(vb || ""));
      return dir * (num(va) - num(vb)) || String(a.name).localeCompare(String(b.name));
    });
    var tb = el("tbody");
    rows.forEach(function (o) {
      var tr = el("tr");
      var td = el("td", { class: "c-name" });
      td.appendChild(el("div", { class: "outlet-name" }, o.name));
      td.appendChild(el("div", { class: "outlet-sub" }, [o.country, o.kind].filter(Boolean).join(" · ")));
      tr.appendChild(td);
      tr.appendChild(el("td", { class: "r", "data-label": Cap(NOUN.dn) }, fmtInt(o.stories)));
      tr.appendChild(el("td", { class: "r", "data-label": "Cited" }, fmtInt(o.citations_received)));
      tr.appendChild(el("td", { class: "r", "data-label": "% negative" }, num(o.stories) ? fmtPct(o.pct_negative) : "–"));
      tr.appendChild(el("td", { class: "r", "data-label": "Mean score" }, num(o.stories) ? fmtScore(o.mean_score) : "–"));
      tr.appendChild(el("td", { class: "r", "data-label": "Opinion" }, num(o.stories) ? fmtPct(o.opinion_share) : "–"));
      var tc = el("td", { class: "c-comp", "data-label": "Completeness", style: "white-space:nowrap" });
      var lvl = COMP_RANK[o.completeness] || 0, comp = el("span", { class: "comp", "aria-hidden": "true" });
      for (var i = 1; i <= 3; i++) comp.appendChild(el("i", { class: i <= lvl ? "on" : null }));
      tc.appendChild(comp); tc.appendChild(document.createTextNode(o.completeness || "unknown"));
      if (o.notes) tc.setAttribute("title", o.notes);
      tr.appendChild(tc);
      var tf = el("td", { class: "c-first", "data-label": "First " + NOUN.d1 });
      var fs = o.first_scandal_story || {};
      if (fs.headline) {
        tf.appendChild(el("div", { class: "outlet-sub mono" }, fmtDate(fs.date)));
        tf.appendChild(link(fs.url, fs.headline));
      } else tf.appendChild(el("span", { class: "muted" }, "–"));
      if (o.notes) tf.appendChild(el("div", { class: "outlet-sub", style: "margin-top:4px" }, o.notes));
      tr.appendChild(tf);
      tb.appendChild(tr);
    });
    t.appendChild(tb);
  }

  // ---------- topics & framing ----------
  function hbars(ul, items) {
    clear(ul);
    var max = Math.max.apply(null, items.map(function (i) { return num(i.value); }).concat([1]));
    items.forEach(function (it) {
      var li = el("li", { class: "hbar" });
      var lab = el("span", { class: "lab" }, it.label);
      if (it.sub) lab.appendChild(el("span", { class: "sub" }, it.sub));
      li.appendChild(lab);
      var tr = el("span", { class: "track", "aria-hidden": "true" });
      tr.appendChild(el("span", { class: "fill", style: "width:" + (100 * num(it.value) / max).toFixed(1) + "%" }));
      li.appendChild(tr);
      li.appendChild(el("span", { class: "val" }, it.display != null ? it.display : fmtInt(it.value)));
      ul.appendChild(li);
    });
  }
  function renderTopics() {
    var items = arr(D.topics).slice().sort(function (a, b) { return num(b.stories) - num(a.stories); }).map(function (t) {
      return { label: t.label || t.key, value: t.stories, sub: "mean " + fmtScore(t.mean_score) + (t.first_date ? " · from " + fmtDate(t.first_date) : "") };
    });
    hbars($("topic-bars"), items);
    var box = clear($("framing"));
    arr(D.framing).forEach(function (fr) {
      var wrap = el("div", { class: "frame-block" });
      wrap.appendChild(el("h3", null, fr.label || fr.key));
      var counts = fr.counts || {}, total = 0;
      var entries = Object.keys(counts).map(function (k) { total += num(counts[k]); return [k, num(counts[k])]; });
      entries.sort(function (a, b) { if (a[0] === "other") return 1; if (b[0] === "other") return -1; return b[1] - a[1]; });
      wrap.appendChild(el("p", { class: "chart-sub" }, fmtInt(total) + " " + NOUN.dn + " with a clear description"));
      var ul = el("ul", { class: "hbars wide-val" });
      hbars(ul, entries.map(function (e) { return { label: e[0].charAt(0).toUpperCase() + e[0].slice(1), value: e[1], display: e[1] + (total ? " · " + Math.round(100 * e[1] / total) + "%" : "") }; }));
      wrap.appendChild(ul);
      var ex = arr(fr.examples).filter(function (x) { return x && x.headline; });
      if (ex.length) {
        var exl = el("ul", { class: "examples" });
        ex.forEach(function (x) { var li = el("li"); li.appendChild(el("span", { class: "o" }, x.outlet)); li.appendChild(link(x.url, x.headline)); exl.appendChild(li); });
        wrap.appendChild(exl);
      }
      box.appendChild(wrap);
    });
  }

  // ---------- comparisons ----------
  function vs(target, sides, fields) {
    clear(target);
    sides.forEach(function (s) {
      var div = el("div");
      div.appendChild(el("div", { class: "side" }, s.label));
      var dl = el("dl");
      fields.forEach(function (f) {
        dl.appendChild(el("dt", null, f[1]));
        dl.appendChild(el("dd", null, f[2](s.data ? s.data[f[0]] : null)));
      });
      div.appendChild(dl);
      target.appendChild(div);
    });
  }
  function renderCompare() {
    var e = D.election || {}, r = D.region_compare || {};
    var base = [["stories", Cap(NOUN.dn), fmtInt], ["mean_score", "Mean score", fmtScore], ["pct_negative", "Negative", fmtPct]];
    var eBox = $("vs-election"), eWrap = eBox && eBox.parentNode;
    if (D.election && (e.before || e.after)) { if (eWrap) eWrap.hidden = false; vs(eBox, [{ label: "Before " + fmtDate(e.date || ELECTION), data: e.before }, { label: fmtDate(e.date || ELECTION) + " onward", data: e.after }], base); }
    else if (eWrap) { eWrap.hidden = true; var h = $("h-compare"); if (h) h.textContent = "By region group"; var dk = h && h.parentNode.querySelector(".sec-dek"); if (dk) dk.textContent = "The run's " + NOUN.dn + " split by region group."; }
    $("note-election").textContent = e.note || "";
    var rf = base.concat([["opinion_share", "Opinion share", fmtPct]]).map(function (f) { return f[0] === "mean_score" && r.US && r.US.median_score != null ? ["median_score", "Median tone", fmtScore] : f; })
      .filter(function (f) { return [r.US, r.Europe].some(function (x) { return x && x[f[0]] != null; }); });
    vs($("vs-region"), [{ label: REG.US, data: r.US }, { label: REG.Europe, data: r.Europe }], rf);
    $("note-region").textContent = r.note || "";
  }

  // ---------- stories ----------
  var st = { q: "", outlet: "", region: "", topic: "", type: "", score: "", sort: "date-desc", page: 0, only: null };
  var topicLabel = {};
  function uniq(a) { var s = {}, o = []; a.forEach(function (x) { if (x != null && x !== "" && !s[x]) { s[x] = 1; o.push(x); } }); return o; }
  function fillSelect(sel, opts, value) {
    clear(sel);
    opts.forEach(function (o) { var op = el("option", { value: o[0] }, o[1]); if (o[0] === value) op.selected = true; sel.appendChild(op); });
  }
  function setupStoryControls() {
    arr(D.topics).forEach(function (t) { topicLabel[t.key] = t.label || t.key; });
    var S = arr(D.stories);
    fillSelect($("f-outlet"), [["", "All " + NOUN.sn]].concat(uniq(S.map(function (s) { return s.outlet; })).sort().map(function (o) { return [o, o]; })), "");
    fillSelect($("f-region"), [["", "All regions"]].concat(uniq(S.map(function (s) { return s.region; })).map(function (o) { return [o, o]; })), "");
    var tk = uniq([].concat.apply([], S.map(function (s) { return arr(s.topics); })));
    fillSelect($("f-topic"), [["", "All topics"]].concat(tk.map(function (k) { return [k, topicLabel[k] || k]; })), "");
    fillSelect($("f-type"), [["", "All types"]].concat(uniq(S.map(function (s) { return s.type; })).sort().map(function (o) { return [o, o.charAt(0).toUpperCase() + o.slice(1)]; })), "");
    fillSelect($("f-score"), [["", "Any score"], ["neg", "Negative (below 0)"], ["zero", "Neutral (0)"], ["pos", "Positive (above 0)"], ["-2", "−2"], ["-1", "−1"], ["1", "+1"], ["2", "+2"]], "");
    fillSelect($("f-sort"), [["date-desc", "Newest first"], ["date-asc", "Oldest first"], ["score-asc", "Most negative"], ["score-desc", "Most positive"], ["outlet", "Outlet A–Z"]], "date-desc");
    var map = { "f-outlet": "outlet", "f-region": "region", "f-topic": "topic", "f-type": "type", "f-score": "score", "f-sort": "sort" };
    Object.keys(map).forEach(function (id) { $(id).addEventListener("change", function () { st[map[id]] = this.value; st.page = 0; st.only = null; renderStories(); }); });
    var tmr;
    $("q").addEventListener("input", function () { var v = this.value; clearTimeout(tmr); tmr = setTimeout(function () { st.q = v.trim().toLowerCase(); st.page = 0; st.only = null; renderStories(); }, 120); });
    $("prev").addEventListener("click", function () { if (st.page > 0) { st.page--; renderStories(true); } });
    $("next").addEventListener("click", function () { st.page++; renderStories(true); });
  }
  function scoreClass(s) { return s <= -2 ? "neg2" : s === -1 || (s < 0 && s > -2) ? "neg1" : ""; }
  function renderStories(scroll) {
    var list = arr(D.stories).filter(function (s) {
      if (st.only != null) return s.id === st.only;
      if (st.outlet && s.outlet !== st.outlet) return false;
      if (st.region && s.region !== st.region) return false;
      if (st.topic && arr(s.topics).indexOf(st.topic) < 0) return false;
      if (st.type && s.type !== st.type) return false;
      if (st.score) {
        var sc = num(s.score);
        if (st.score === "neg" && !(sc < 0)) return false;
        if (st.score === "pos" && !(sc > 0)) return false;
        if (st.score === "zero" && sc !== 0) return false;
        if (/^-?\d$/.test(st.score) && sc !== +st.score) return false;
      }
      if (st.q) {
        var hay = [s.headline, s.dek, s.outlet, s.rationale].join(" ").toLowerCase();
        if (st.q.split(/\s+/).some(function (w) { return hay.indexOf(w) < 0; })) return false;
      }
      return true;
    });
    var cmp = {
      "date-desc": function (a, b) { return String(b.date).localeCompare(String(a.date)) || num(b.id) - num(a.id); },
      "date-asc": function (a, b) { return String(a.date).localeCompare(String(b.date)) || num(a.id) - num(b.id); },
      "score-asc": function (a, b) { return num(a.score) - num(b.score) || String(b.date).localeCompare(String(a.date)); },
      "score-desc": function (a, b) { return num(b.score) - num(a.score) || String(b.date).localeCompare(String(a.date)); },
      "outlet": function (a, b) { return String(a.outlet).localeCompare(String(b.outlet)) || String(b.date).localeCompare(String(a.date)); }
    }[st.sort];
    list.sort(cmp);
    var pages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
    if (st.page >= pages) st.page = pages - 1;
    var total = arr(D.stories).length;
    var cnt = clear($("story-count"));
    if (st.only != null) {
      cnt.appendChild(document.createTextNode("Showing one " + NOUN.d1 + " from the search. "));
      var all = el("button", { type: "button", class: "inline-btn" }, "Show all " + NOUN.dn);
      all.addEventListener("click", function () { st.only = null; st.page = 0; renderStories(); });
      cnt.appendChild(all);
    } else cnt.textContent = list.length === total ? "Showing all " + fmtInt(total) + " " + NOUN.dn + "." : fmtInt(list.length) + " of " + fmtInt(total) + " " + NOUN.dn + " match.";
    var ol = clear($("story-list"));
    if (!list.length) ol.appendChild(el("li", { class: "empty" }, "No " + NOUN.dn + " match these filters."));
    list.slice(st.page * PAGE_SIZE, (st.page + 1) * PAGE_SIZE).forEach(function (s) {
      var li = el("li", { class: "story" });
      li.appendChild(el("div", { class: "s-date" }, fmtDate(s.date)));
      var main = el("div", { class: "s-main" });
      var meta = el("p", { class: "s-meta" });
      meta.appendChild(document.createTextNode([s.outlet, s.region, s.type].filter(Boolean).join(" · ") + "  "));
      arr(s.topics).forEach(function (t) { meta.appendChild(el("span", { class: "tag" }, topicLabel[t] || t)); });
      
      main.appendChild(meta);
      var h = el("h3", { class: "s-head" }); h.appendChild(link(s.url, s.headline)); main.appendChild(h);
      if (s.dek) main.appendChild(el("p", { class: "s-dek" }, s.dek));
      if (s.rationale) { var why = el("p", { class: "s-why" }); why.appendChild(el("b", null, "Why this score: ")); why.appendChild(document.createTextNode(s.rationale)); main.appendChild(why); }
      li.appendChild(main);
      var sc = el("div", { class: "s-score" });
      var sv0 = num(s.score);
      sc.appendChild(el("span", { class: "score-pill " + scoreClass(sv0), title: "Median tone toward the subject (-2 to +2)" }, sv0 > 0 ? "+" + sv0 : sv0 < 0 ? "−" + (-sv0) : "0"));
      var r = s.scores || {};
      if (r.a != null || r.b != null || r.c != null) sc.appendChild(el("span", { class: "score-raters", title: "Raters a, b, c" }, [r.a, r.b, r.c].map(function (v) { return v == null ? "·" : (v > 0 ? "+" + v : v < 0 ? "−" + (-v) : "0"); }).join(" ")));
      li.appendChild(sc);
      ol.appendChild(li);
    });
    $("page-info").textContent = "Page " + (st.page + 1) + " of " + pages;
    $("prev").disabled = st.page <= 0;
    $("next").disabled = st.page >= pages - 1;
    if (scroll) $("story-controls").scrollIntoView({ block: "start" });
  }

  // ---------- method ----------
  function renderMethod() {
    var m = D.meta || {};
    markdown($("method-text"), m.method);
    var ul = clear($("limits"));
    arr(m.limits).forEach(function (l) { ul.appendChild(el("li", null, l)); });
    var bits = [];
    if (m.pages_read) bits.push(fmtInt(m.pages_read) + " pages read");
    
    if (m.generated_at) bits.push("data generated " + String(m.generated_at).replace("T", " ").replace(/\.\d+/, "").replace("Z", " UTC"));
    $("generated").textContent = bits.join(" · ");
  }

  // ---------- boot ----------
  function dataUrl() {
    // Default: data.json next to index.html. For local previews, ?data=public/sample-data.json (same-origin relative paths only).
    var q = new URLSearchParams(location.search).get("data");
    if (q && /^[\w\-\/]+\.json$/.test(q) && q.indexOf("..") < 0 && q.charAt(0) !== "/") return q;
    return "data.json";
  }
  function renderAll() {
    renderHero(); renderMarket(); renderFindings(); renderTimeline(); renderVolume(); renderScore(); renderDailyTable();
    renderOutletControls(); renderOutlets(); renderTopics(); renderCompare(); setupStoryControls(); renderStories(); renderMethod();
  }
  Promise.resolve((window.TRACEHOUND_SITE || {}).data)
    .then(function (json) {
      D = json;
      var mm = D.meta || {};
      ELECTION = mm.event_date || null;
      YEARLY = mm.unit === "year";
      REG = mm.regions || REG;
      var nn = mm.nouns || {};
      if (nn.document) { NOUN.d1 = nn.document[0]; NOUN.dn = nn.document[1]; }
      if (nn.source) { NOUN.s1 = nn.source[0]; NOUN.sn = nn.source[1]; }
      OUTLET_COLS.forEach(function (c) { if (c.key === "name") c.label = Cap(NOUN.s1); else if (c.key === "stories") c.label = Cap(NOUN.dn); else if (c.key === "first") c.label = "First " + NOUN.d1; });
      sectionsFor(D);
      renderAll();
      window.TracehoundApp = window.JensenApp = {
        D: D,
        onlyStory: function (id, scroll) { st.only = id; st.page = 0; renderStories(); if (scroll) $("stories").scrollIntoView({ behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" }); }
      };
      window.dispatchEvent(new CustomEvent("jensen:data"));
      var lastW = window.innerWidth, t;
      window.addEventListener("resize", function () {
        clearTimeout(t);
        t = setTimeout(function () { if (window.innerWidth !== lastW) { lastW = window.innerWidth; renderVolume(); renderScore(); renderMarket(); } }, 150);
      });
    })
    .catch(function (err) {
      var main = clear($("main"));
      var w = el("div", { class: "wrap err" }, "The data for this page could not be loaded (" + err.message + ").");
      main.appendChild(w);
    });
})();
