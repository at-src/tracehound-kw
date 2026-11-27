/* tracehound report: the "Fact or allegation" section, from window.TRACEHOUND_SITE.language.
   Same conventions as site.js: data text through textContent only. */
(function () {
  "use strict";
  var MIN_N = 10;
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
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); return n; }
  function arr(x) { return Array.isArray(x) ? x : []; }
  function num(v) { return typeof v === "number" && isFinite(v) ? v : 0; }
  function isNum(v) { return typeof v === "number" && isFinite(v); }
  function fmtInt(v) { return num(v).toLocaleString("en-GB"); }
  function pct(v) { return isNum(v) ? Math.round(v) + "%" : "–"; }
  function fmtScore(v) { if (!isNum(v)) return "–"; return (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(2); }
  function dec(v, d) { return isNum(v) ? v.toFixed(d) : "–"; }
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  function fmtDate(s, y) { var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s || ""); return m ? (+m[3]) + " " + MONTHS[+m[2] - 1] + (y ? " " + m[1] : "") : ""; }
  var SHORT = { "The New York Times": "NYT", "The Wall Street Journal": "WSJ", "Daily Mail (MailOnline)": "Daily Mail", "Deutsche Welle English": "DW",
    "CNBC.com": "CNBC", "Politico (US)": "Politico", "Financial Times": "FT", "The Times and The Sunday Times": "The Times", "Associated Press": "AP",
    "Euronews English": "Euronews", "New York Magazine (Intelligencer, Curbed)": "New York Magazine", "The Washington Post": "Washington Post", "Los Angeles Times": "LA Times" };
  function sh(o) { return SHORT[o] || o; }
  function listNames(a, k) { a = arr(a).map(sh); k = k || 6; return a.length <= k ? a.join(", ") : a.slice(0, k).join(", ") + " and " + (a.length - k) + " more"; }

  function totals(ul, items) {
    clear(ul);
    items.forEach(function (t) { var li = el("li"); li.appendChild(el("span", { class: "n" }, t[0])); li.appendChild(el("span", { class: "l" }, t[1])); ul.appendChild(li); });
  }
  function hbars(ul, items, max) {
    clear(ul);
    max = max || Math.max.apply(null, items.map(function (i) { return num(i.value); }).concat([1]));
    items.forEach(function (it) {
      var li = el("li", { class: "hbar" });
      var lab = el("span", { class: "lab" }, it.label);
      if (it.sub) lab.appendChild(el("span", { class: "sub" }, it.sub));
      li.appendChild(lab);
      var tr = el("span", { class: "track", "aria-hidden": "true" });
      tr.appendChild(el("span", { class: "fill" + (it.cls ? " " + it.cls : ""), style: "width:" + (100 * num(it.value) / max).toFixed(1) + "%" }));
      li.appendChild(tr);
      li.appendChild(el("span", { class: "val" }, it.display != null ? it.display : fmtInt(it.value)));
      ul.appendChild(li);
    });
  }

  // ---------------------------------------------------------------- Fact or allegation
  var STATUS = [["A", "Stated as fact", "st-a"], ["H", "Attributed or hedged", "st-h"], ["N", "Denial reported", "st-n"], ["L", "Label only", "st-l"]];
  var CLAIM_LABEL = { spy: "She was a Chinese spy, or a spy plot targeted him", secrets: "He passed on secrets or chips", honeytrap: "It was a honeytrap", ousted: "He was ousted or fired" };
  function renderFacts(L, D) {
    var O = L.overall || {}, H = O.headline || {}, Tx = O.text || {}, CV = O.caveats || {}, LO = O.loaded || {}, AN = O.anonymous || {};
    var claims = {}; arr(L.claims).forEach(function (c) { claims[c.key] = c; });
    var spy = (claims.spy || {}).headline || {};
    var spyNonLab = num(spy.A) + num(spy.H) + num(spy.N);
    var S = D.statements || {};
    totals($("fa-totals"), [
      [pct(spyNonLab ? 100 * num(spy.A) / spyNonLab : null), "of spy-claim headlines stated it as fact"],
      [pct(Tx.pct_attributed), "of allegation sentences in text were attributed or hedged"],
      [fmtInt(S.either) + " of " + fmtInt(S.stories_13_14), "13–14 Nov stories mentioned the ‘not proven’ statements"],
      [pct(LO.pct_headlines_loaded), "of headlines used a loaded word"]
    ]);
    // legend + stacked bars
    var lg = clear($("fa-legend"));
    STATUS.forEach(function (s) { var li = el("li"); li.appendChild(el("span", { class: "sw " + s[2] })); li.appendChild(document.createTextNode(s[1])); lg.appendChild(li); });
    var ul = clear($("fa-claims"));
    ["spy", "honeytrap", "ousted", "secrets"].forEach(function (k) {
      var c = claims[k]; if (!c) return;
      var h = c.headline || {}, tot = STATUS.reduce(function (a, s) { return a + num(h[s[0]]); }, 0);
      var li = el("li", { class: "stack-row" });
      var lab = el("div", { class: "stack-lab" }, CLAIM_LABEL[k] || c.label);
      lab.appendChild(el("span", { class: "sub" }, tot ? fmtInt(tot) + " headlines" : "No headline states it"));
      li.appendChild(lab);
      var bar = el("div", { class: "stack", role: "img", "aria-label": STATUS.map(function (s) { return s[1] + " " + num(h[s[0]]); }).join(", ") });
      if (tot) STATUS.forEach(function (s) { var v = num(h[s[0]]); if (!v) return; var seg = el("span", { class: "seg-" + s[2], style: "width:" + (100 * v / tot).toFixed(2) + "%", title: s[1] + ": " + v }); bar.appendChild(seg); });
      li.appendChild(bar);
      var vals = el("div", { class: "stack-vals" });
      vals.textContent = tot ? STATUS.map(function (s) { return s[1].split(" ")[0] + " " + num(h[s[0]]); }).join(" · ") : "";
      li.appendChild(vals);
      var t = c.text || {};
      if (num(t.sentences)) li.appendChild(el("div", { class: "stack-text" }, "In article text: " + fmtInt(t.sentences) + " sentences, " + pct(t.pct_attributed) + " attributed, hedged or denied."));
      ul.appendChild(li);
    });
    // caveats
    var bt = CV.by_type || {};
    $("fa-cav-sub").textContent = "Share of the " + fmtInt(CV.stories_stating_allegation) + " stories with readable text that carry the spy, secrets or honeytrap claim.";
    var cav = [
      { label: "Board: ‘no reason to believe’ secrets leaked", sub: "stories from 8 Nov", value: CV.pct_board_statement_from_8_nov },
      { label: "China’s denial", value: bt.china_denial },
      { label: "Jensen’s denial", value: bt.huang_denial },
      { label: "Unproven, unclear or not charged", value: bt.unclear_unproven },
      { label: "Justice Department or Singapore statement", sub: "stories from 13 Nov", value: S.pct_either },
      { label: "Any caveat at all", value: CV.pct_any_caveat }
    ];
    cav.forEach(function (c) { c.display = pct(c.value); });
    hbars($("fa-caveats"), cav, 100);
    var st = $("fa-statements"); clear(st);
    st.appendChild(el("strong", null, "The ‘not proven’ statements. "));
    st.appendChild(document.createTextNode("On 12 Nov the attorney general said the Justice Department had not concluded whether she was a spy; Singapore said it lacked evidence to charge her. Of " +
      fmtInt(S.stories_13_14) + " stories on 13–14 Nov carrying the spy claim, " + fmtInt(S.either) + " mention either (" + fmtInt(S.doj) + " the Justice Department, " + fmtInt(S.singapore) + " Singapore). " +
      "Did: " + (arr(S.outlets_with).length ? listNames(S.outlets_with, 8) : "none") + ". Did not: " + listNames(S.outlets_without, 6) + "."));
    // outlet table
    var rows = arr(L.outlets).filter(function (o) { return num(o.with_text) >= 5 || num((o.headline || {}).instances) >= MIN_N; });
    rows.sort(function (a, b) { return num(b.stories) - num(a.stories); });
    $("fa-outlet-sub").textContent = "Headlines as fact: share of headlines carrying a claim that state it as fact. Text attributed: share of claim sentences that attribute, hedge or deny it. Any caveat: share of spy-claim stories with a denial or caveat. Rates shown only where there are at least " + MIN_N + " cases; n is the number of cases.";
    var t = clear($("fa-outlets"));
    var hr = el("tr");
    [["Outlet", ""], ["Headlines as fact", "r"], ["Text attributed", "r"], ["Any caveat", "r"], ["Loaded per 1,000 words", "r"], ["Unnamed sources", "r"]].forEach(function (h) { hr.appendChild(el("th", { scope: "col", class: h[1] || null }, h[0])); });
    var th = el("thead"); th.appendChild(hr); t.appendChild(th);
    var tb = el("tbody");
    rows.forEach(function (o) {
      var tr = el("tr"), h = o.headline || {}, x = o.text || {}, c = o.caveats || {}, l = o.loaded || {}, a = o.anonymous || {};
      var hn = num(h.A) + num(h.H) + num(h.N), xn = num(x.A) + num(x.H) + num(x.N);
      var td = el("td", { class: "fa-o" }); td.appendChild(el("div", { class: "outlet-name" }, o.outlet)); td.appendChild(el("div", { class: "outlet-sub" }, fmtInt(o.stories) + " stories, " + fmtInt(o.with_text) + " with text")); tr.appendChild(td);
      function cell(val, nn, label) { var d = el("td", { class: "r", "data-label": label }); d.appendChild(document.createTextNode(nn >= MIN_N ? val : "–")); d.appendChild(el("span", { class: "n-sub" }, " n=" + fmtInt(nn))); return d; }
      tr.appendChild(cell(pct(h.pct_asserted), hn, "Headlines as fact"));
      tr.appendChild(cell(pct(x.pct_attributed), xn, "Text attributed"));
      tr.appendChild(cell(pct(c.pct_any_caveat), num(c.stories_stating_allegation), "Any caveat"));
      tr.appendChild(cell(dec(l.per_1000_words, 2), num(l.stories_with_text), "Loaded per 1,000"));
      tr.appendChild(cell(pct(a.pct_stories_anon), num(a.stories_with_text), "Unnamed sources"));
      tb.appendChild(tr);
    });
    t.appendChild(tb);
    // loaded words
    var lo = arr(L.outlets).filter(function (o) { return num((o.loaded || {}).stories_with_text) >= MIN_N; })
      .map(function (o) { return { label: sh(o.outlet), value: num(o.loaded.per_1000_words), display: dec(o.loaded.per_1000_words, 2), sub: fmtInt(o.loaded.stories_with_text) + " stories" }; })
      .sort(function (a, b) { return b.value - a.value; });
    $("fa-lo-sub").textContent = "Per 1,000 words of article text, outlets with at least " + MIN_N + " readable stories. Across all text: " + dec(LO.per_1000_words, 2) + ".";
    hbars($("fa-lex-outlet"), lo);
    var fm = arr(L.formats).filter(function (f) { return f.loaded && num(f.loaded.stories_with_text) >= 5; })
      .map(function (f) { return { label: f.format.charAt(0).toUpperCase() + f.format.slice(1), value: num(f.loaded.per_1000_words), display: dec(f.loaded.per_1000_words, 2), sub: fmtInt(f.loaded.stories_with_text) + " stories" }; })
      .sort(function (a, b) { return b.value - a.value; });
    hbars($("fa-lex-format"), fm);
    $("fa-anon").textContent = pct(AN.pct_stories_anon) + " of " + fmtInt(AN.stories_with_text) + " stories with text cite unnamed sources at least once; " + pct(AN.pct_stories_anon_own) +
      " do so on their own account rather than relaying another outlet. The rule misses some phrasings, so these are lower bounds.";
    // validation
    var V = L.validation || {}, vh = V.headlines || {}, vs = V.sentences_holdout || {};
    function pr(o) { return o ? "precision " + dec(o.precision, 2) + ", recall " + dec(o.recall, 2) : "n/a"; }
    $("fa-valid").textContent = "Checked against our hand labels. Headlines (" + fmtInt(vh.units) + "): finding a claim " + pr(vh.detection_all) + "; ‘stated as fact’ " + pr((vh.status || {}).A) +
      ". Article sentences held out from rule-writing (" + fmtInt(vs.units) + "): finding a claim " + pr(vs.detection_all) + "; ‘stated as fact’ " + pr((vs.status || {}).A) + "." +
      (V.headlines_out_of_sample ? " Headlines added in this update, labelled before the rules ran on them (" + fmtInt(V.headlines_out_of_sample.units) + "): finding a claim " +
        pr(V.headlines_out_of_sample.detection_all) + "; ‘stated as fact’ " + pr((V.headlines_out_of_sample.status || {}).A) + ", on only " +
        fmtInt(num(((V.headlines_out_of_sample.status || {}).A || {}).tp) + num(((V.headlines_out_of_sample.status || {}).A || {}).fn)) + " cases, so read the ‘as fact’ counts as rough." : "");
  }

  // ---------------------------------------------------------------- Compared with other CEO exits
  function renderExits(D) {
    var B = D.baseline; if (!B) return;
    var box = clear($("ex-cases"));
    var cases = arr(B.cases);
    cases.forEach(function (c) {
      var d = el("div", { class: "case" + (c.key === "jensen" ? " case-j" : "") });
      d.appendChild(el("div", { class: "side" }, c.label));
      d.appendChild(el("p", { class: "case-when" }, fmtDate(c.from) + "–" + fmtDate(c.to, true)));
      var dl = el("dl"), a = c.all || {};
      [["Stories in 19 days", fmtInt(a.stories)], ["Per day", dec(a.per_day, 1)], ["Mean tone", fmtScore(a.mean_score)], ["Negative", pct(a.pct_negative)], ["Loaded headlines", pct(a.pct_headlines_loaded)]]
        .forEach(function (f) { dl.appendChild(el("dt", null, f[0])); dl.appendChild(el("dd", null, f[1])); });
      d.appendChild(dl);
      box.appendChild(d);
    });
    var j = cases.filter(function (c) { return c.key === "jensen"; })[0] || {}, j8 = j.from_8_nov || {};
    var f7 = cases.filter(function (c) { return c.key !== "jensen"; }).map(function (c) { return sh(c.ceo.split(" ").slice(-1)[0]) + " " + dec((c.first_7_days || {}).per_day, 1); });
    $("ex-note").textContent = arr(B.outlets).map(function (o) { return sh(o.name); }).join(", ") + ". " + B.note + " " + B.alt_note +
      " From his letter Jensen drew " + fmtInt(j8.stories) + " stories, " + dec(j8.per_day, 1) + " a day (tone " + fmtScore(j8.mean_score) + "), against a first-week rate of " + f7.join(", ") + " a day.";
    var mb = clear($("ex-multiples"));
    arr(B.outlets).forEach(function (o) {
      var card = el("div", { class: "mult" });
      card.appendChild(el("h4", null, sh(o.name)));
      var ul = el("ul", { class: "hbars mult-bars" });
      hbars(ul, cases.map(function (c) {
        var s = (c.by_outlet || {})[o.slug] || {};
        return { label: c.label.split(",")[0], value: num(s.stories), cls: c.key === "jensen" ? "fill-j" : null,
          display: fmtInt(s.stories), sub: num(s.stories) ? "tone " + fmtScore(s.mean_score) : "no stories" };
      }));
      card.appendChild(ul);
      mb.appendChild(card);
    });
    var cl = clear($("ex-caveats"));
    arr(B.caveats).forEach(function (t) { cl.appendChild(el("li", null, t)); });
  }

  function boot() {
    var A = window.JensenApp; if (!A || !A.D) return;
    try { renderExits(A.D); } catch (e) { console.error(e); }
    Promise.resolve((window.TRACEHOUND_SITE || {}).language)
      .then(function (L) { if (!L) { var sec = $("facts"); if (sec) sec.hidden = true; return; } renderFacts(L, A.D); })
      .catch(function (err) { var s = $("fa-totals"); if (s) { clear(s); s.parentNode.insertBefore(el("p", { class: "err" }, "The language data could not be loaded (" + err.message + ")."), s); } });
  }
  if (window.JensenApp && window.JensenApp.D) boot(); else window.addEventListener("jensen:data", boot, { once: true });
})();
