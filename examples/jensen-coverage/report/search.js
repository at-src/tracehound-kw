/* Site-wide search with autocomplete (WAI-ARIA combobox with a grouped listbox).
   Searches claims, sources (outlets, outside outlets, documents, Person 0) and story headlines.
   Results are built from DOM nodes; matched text is wrapped in <mark> via textContent. */
(function () {
  "use strict";

  var MAX = 8;
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var input = document.getElementById("sq"), pop = document.getElementById("sq-pop"), list = document.getElementById("sq-list"), status = document.getElementById("sq-status");
  var openBtn = document.getElementById("search-open"), closeBtn = document.getElementById("search-close"), root = document.getElementById("search");
  if (!input) return;
  var IDX = null, opts = [], active = -1, timer = null;

  function el(tag, attrs, text) {
    var n = document.createElement(tag);
    if (attrs) for (var k in attrs) { if (attrs[k] == null) continue; if (k === "class") n.className = attrs[k]; else n.setAttribute(k, attrs[k]); }
    if (text != null) n.textContent = String(text);
    return n;
  }
  function fmtDate(s) { var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s || ""); return m ? +m[3] + " " + MONTHS[+m[2] - 1] : ""; }
  function fmtInt(v) { return (+v || 0).toLocaleString("en-GB"); }

  // ---------- normalisation (one output char per input char, so match offsets map back) ----------
  function norm(str) {
    var out = "";
    for (var i = 0; i < str.length; i++) {
      var ch = str[i], d = ch.normalize ? ch.normalize("NFD")[0] : ch;
      d = (d.toLowerCase()[0]) || ch;
      if (d === "’" || d === "‘" || d === "'") d = "'";
      else if (!/[a-z0-9]/.test(d)) d = " ";
      out += d;
    }
    return out;
  }
  function words(n) {
    var w = [], re = /[a-z0-9][a-z0-9']*/g, m;
    while ((m = re.exec(n))) w.push({ s: m.index, raw: m[0], w: m[0].replace(/'/g, "") });
    return w;
  }
  function lev(a, b) {
    if (Math.abs(a.length - b.length) > 1) return 2;
    var prev = [], cur, i, j;
    for (j = 0; j <= b.length; j++) prev[j] = j;
    for (i = 1; i <= a.length; i++) {
      cur = [i];
      for (j = 1; j <= b.length; j++) cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
      prev = cur;
    }
    return prev[b.length];
  }
  function rawEnd(word, len) { var n = 0, i = 0; while (i < word.raw.length && n < len) { if (word.raw[i] !== "'") n++; i++; } return word.s + i; }

  function entry(group, label, sub, extra, payload, boost) {
    var nl = norm(label), lw = words(nl), aw = words(norm(extra || ""));
    return { g: group, label: label, sub: sub, lw: lw, aw: aw, p: payload, boost: boost || 0 };
  }
  function build() {
    var X = window.JensenExplore, A = window.JensenApp;
    if (!X || !A) return false;
    var G = X.G, D = A.D, out = [];
    (G.claims || []).forEach(function (c) {
      out.push(entry("claims", c.label, fmtDate(c.first_date) + " · " + fmtInt(c.stories) + " stories · seed " + X.shortName(c.seed.o), c.key.replace(/_/g, " "), { kind: "claim", key: c.key, date: c.first_date }, 3));
    });
    (G.sources || []).forEach(function (s) {
      var sub = s.kind === "outlet" ? (s.in_corpus ? "Outlet in our corpus" : "Outlet outside our corpus") + (s.region ? " · " + s.region : "")
        : s.kind === "document" ? "Primary document" : "Placeholder source, identity unknown";
      var extra = X.shortName(s.k) + " " + s.k + (s.kind === "anonymous_source" ? " anonymous unnamed source sources placeholder nyt" : "") + (s.kind === "document" ? " document" : "");
      out.push(entry("sources", s.name, sub, extra, { kind: s.k === "person0" ? "person0" : "source", key: s.k, pr: s.pr || 0 }, s.k === "person0" ? 3 : s.in_corpus ? 2 : 1));
    });
    var seen = {};
    (D.stories || []).forEach(function (s) {
      if (seen[s.id]) return; seen[s.id] = 1;
      out.push(entry("stories", s.headline || "", (s.outlet || "") + " · " + fmtDate(s.date), s.outlet || "", { kind: "story", id: s.id, date: s.date }, 0));
    });
    (G.stories || []).forEach(function (s) {
      if (seen[s.id]) return; seen[s.id] = 1;
      out.push(entry("stories", s.h, X.shortName(s.o) + " · " + fmtDate(s.d), X.shortName(s.o), { kind: "story", id: s.id, date: s.d }, 0));
    });
    IDX = out;
    return true;
  }

  // ---------- matching ----------
  function matchToken(t, wl) {
    var best = null;
    for (var i = 0; i < wl.length; i++) {
      var w = wl[i].w, sc = 0, len = 0;
      if (w === t) { sc = 3; len = t.length; }
      else if (w.indexOf(t) === 0) { sc = 2; len = t.length; }
      else if (t.length >= 4 && (lev(t, w.slice(0, t.length)) <= 1 || lev(t, w) <= 1)) { sc = 1; len = Math.min(w.length, t.length); }
      if (sc && (!best || sc > best.sc)) best = { sc: sc, i: i, len: len };
      if (best && best.sc === 3) break;
    }
    return best;
  }
  function score(e, toks) {
    var total = 0, ranges = [];
    for (var k = 0; k < toks.length; k++) {
      var t = toks[k], m = matchToken(t, e.lw);
      if (m) { total += m.sc; var w = e.lw[m.i]; ranges.push([w.s, rawEnd(w, m.len)]); if (m.i === 0 && k === 0) total += 1.5; continue; }
      var m2 = matchToken(t, e.aw);
      if (m2) { total += m2.sc * 0.8; continue; }
      return null;
    }
    return { s: total + e.boost, r: ranges };
  }
  function search(q) {
    var toks = norm(q).replace(/'/g, "").split(/\s+/).filter(Boolean);
    if (!toks.length) return null;
    var res = { claims: [], sources: [], stories: [] };
    IDX.forEach(function (e) { var m = score(e, toks); if (m) res[e.g].push({ e: e, s: m.s, r: m.r }); });
    res.claims.sort(function (a, b) { return b.s - a.s || (a.e.p.date < b.e.p.date ? -1 : 1); });
    res.sources.sort(function (a, b) { return b.s - a.s || b.e.p.pr - a.e.p.pr; });
    res.stories.sort(function (a, b) { return b.s - a.s || (a.e.p.date < b.e.p.date ? 1 : a.e.p.date > b.e.p.date ? -1 : 0); });
    return res;
  }

  // ---------- rendering ----------
  function highlighted(text, ranges) {
    var span = el("span", { class: "sr-main" });
    var rs = ranges.slice().sort(function (a, b) { return a[0] - b[0]; }), pos = 0;
    rs.forEach(function (r) {
      if (r[0] < pos) { if (r[1] > pos) r = [pos, r[1]]; else return; }
      if (r[0] > pos) span.appendChild(document.createTextNode(text.slice(pos, r[0])));
      span.appendChild(el("mark", null, text.slice(r[0], r[1])));
      pos = r[1];
    });
    if (pos < text.length) span.appendChild(document.createTextNode(text.slice(pos)));
    return span;
  }
  var GROUPS = [["claims", "Claims"], ["sources", "Outlets and sources"], ["stories", "Stories"]];
  function render() {
    var q = input.value.trim();
    while (list.firstChild) list.removeChild(list.firstChild);
    opts = []; active = -1;
    input.removeAttribute("aria-activedescendant");
    if (!q) { close(); return; }
    if (!IDX && !build()) { status.textContent = "Loading the data…"; openPop(); return; }
    var res = search(q), n = 0, shown = 0;
    GROUPS.forEach(function (g) {
      var items = res[g[0]]; if (!items.length) return;
      n += items.length;
      var grp = el("div", { role: "group", class: "sr-group", "aria-labelledby": "sqg-" + g[0] });
      var h = el("div", { class: "sr-h", id: "sqg-" + g[0], role: "presentation" });
      h.appendChild(el("span", null, g[1]));
      h.appendChild(el("span", { class: "sr-n" }, items.length > MAX ? MAX + " of " + fmtInt(items.length) : fmtInt(items.length)));
      grp.appendChild(h);
      items.slice(0, MAX).forEach(function (it) {
        var id = "sqo-" + opts.length;
        var o = el("div", { role: "option", id: id, class: "sr-opt sr-" + it.e.p.kind, "aria-selected": "false" });
        if (it.e.p.kind === "person0") o.appendChild(el("span", { class: "sr-p0", "aria-hidden": "true" }));
        o.appendChild(highlighted(it.e.label, it.r));
        o.appendChild(el("span", { class: "sr-sub" }, it.e.sub));
        o.addEventListener("mousedown", function (e) { e.preventDefault(); });
        o.addEventListener("click", function () { choose(it.e); });
        o.addEventListener("mousemove", function () { if (o.__i !== active) setActive(o.__i, false); });
        o.__it = it;
        opts.push(o);
        grp.appendChild(o);
        shown++;
      });
      list.appendChild(grp);
    });
    opts.forEach(function (o, i) { o.__i = i; });
    status.textContent = n ? fmtInt(n) + (n === 1 ? " result" : " results") + (n > shown ? ", top " + shown + " shown" : "") + ". Arrow keys to move, Enter to open." : "No matches for “" + q + "”.";
    openPop();
    if (opts.length) setActive(0, false);
  }
  function openPop() { pop.hidden = false; input.setAttribute("aria-expanded", "true"); root.classList.add("has-pop"); }
  function close() { pop.hidden = true; input.setAttribute("aria-expanded", "false"); input.removeAttribute("aria-activedescendant"); root.classList.remove("has-pop"); active = -1; }
  function setActive(i, scroll) {
    if (active >= 0 && opts[active]) { opts[active].classList.remove("on"); opts[active].setAttribute("aria-selected", "false"); }
    active = i;
    if (i < 0 || !opts[i]) { input.removeAttribute("aria-activedescendant"); return; }
    opts[i].classList.add("on"); opts[i].setAttribute("aria-selected", "true");
    input.setAttribute("aria-activedescendant", opts[i].id);
    if (scroll !== false) {
      var o = opts[i], top = o.offsetTop, bottom = top + o.offsetHeight;
      if (top < pop.scrollTop + 28) pop.scrollTop = Math.max(0, top - 28);
      else if (bottom > pop.scrollTop + pop.clientHeight) pop.scrollTop = bottom - pop.clientHeight + 4;
    }
  }
  function choose(e) {
    var X = window.JensenExplore, A = window.JensenApp, p = e.p;
    close();
    collapse();
    input.blur();
    if (!X || !A) return;
    if (p.kind === "claim") X.selectClaim(p.key);
    else if (p.kind === "person0") X.focusPerson0();
    else if (p.kind === "source") X.selectSource(p.key);
    else if (p.kind === "story") {
      var inGraph = X.openStory(p.id);
      A.onlyStory(p.id, !inGraph);
    }
  }

  // ---------- phone overlay ----------
  function expand() { document.body.classList.add("search-open"); openBtn.setAttribute("aria-expanded", "true"); input.focus(); if (input.value.trim()) render(); }
  function collapse() { if (!document.body.classList.contains("search-open")) return; document.body.classList.remove("search-open"); openBtn.setAttribute("aria-expanded", "false"); }
  openBtn.addEventListener("click", expand);
  closeBtn.addEventListener("click", function () { close(); collapse(); openBtn.focus(); });

  // ---------- events ----------
  input.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(render, 60); });
  input.addEventListener("focus", function () { if (input.value.trim()) render(); });
  input.addEventListener("blur", function () { setTimeout(function () { if (document.activeElement !== input) close(); }, 120); });
  input.addEventListener("keydown", function (e) {
    if (e.key === "ArrowDown") { e.preventDefault(); if (pop.hidden) render(); else if (opts.length) setActive((active + 1) % opts.length); }
    else if (e.key === "ArrowUp") { e.preventDefault(); if (opts.length) setActive(active <= 0 ? opts.length - 1 : active - 1); }
    else if (e.key === "Enter") { if (!pop.hidden && opts.length) { e.preventDefault(); choose(opts[active >= 0 ? active : 0].__it.e); } }
    else if (e.key === "Escape") {
      e.preventDefault();
      if (!pop.hidden) close();
      else if (input.value) input.value = "";
      else { collapse(); input.blur(); }
    } else if (e.key === "Tab") close();
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey) return;
    var t = e.target, tag = t && t.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (t && t.isContentEditable)) return;
    e.preventDefault();
    if (getComputedStyle(openBtn).display !== "none") expand(); else { input.focus(); input.select(); }
  });
  document.addEventListener("pointerdown", function (e) { if (!root.contains(e.target)) { close(); } });
  function ready() { if (window.JensenExplore && window.JensenApp && !IDX) { build(); if (document.activeElement === input && input.value.trim()) render(); } }
  window.addEventListener("jensen:graph", ready);
  window.addEventListener("jensen:data", ready);
  ready();
})();
