/*
 * tracehound report: the filterable list of every document (Requirements 29.1-29.8).
 *
 * window.TracehoundDocuments.render(container, data, block, app) draws one row
 * per document of data.sections.documents with filters by source, region,
 * type, status, access, date range, side of the event date (when there is
 * one), tone range (when tone ran) and text over headline and source. The
 * filter options come from block.filters, built with the site. Filter state
 * is kept in the URL fragment as "#documents?name=value&..."; unknown names
 * and values are ignored. Rows are shown in pages of block.filters.page_size.
 * Everything is inserted with textContent.
 */
(function () {
  "use strict";

  var NAMES = ["source", "region", "type", "status", "access", "from", "to", "side", "tone_min", "tone_max", "q", "page"];
  var PREFIX = "#documents?";
  var DATE = /^\d{4}-\d{2}-\d{2}$/;

  function norm(row) {
    return {
      source: row.source ? String(row.source) : "unknown",
      region: row.region ? String(row.region) : "unknown",
      type: row.type ? String(row.type) : "unknown",
      status: row.status ? String(row.status) : "unknown",
      access: row.access ? String(row.access) : "direct"
    };
  }

  function side(row, eventDate) {
    if (!row.date) { return "undated"; }
    return row.date < eventDate ? "before" : "after";
  }

  function valuesOf(list) {
    return (list || []).map(function (o) { return typeof o === "object" ? o.value : o; });
  }

  // The filter state read from a fragment; names and values the filters do not offer are ignored.
  function parseState(hash, filters) {
    var state = { page: 1 };
    if (typeof hash !== "string" || hash.indexOf(PREFIX) !== 0) { return state; }
    var allowed = {
      source: valuesOf(filters.sources), region: filters.regions || [], type: filters.types || [],
      status: filters.statuses || [], access: filters.access || []
    };
    hash.slice(PREFIX.length).split("&").forEach(function (pair) {
      var at = pair.indexOf("=");
      if (at < 1) { return; }
      var name, value;
      try {
        name = decodeURIComponent(pair.slice(0, at));
        value = decodeURIComponent(pair.slice(at + 1).replace(/\+/g, " "));
      } catch (e) {
        return;
      }
      if (NAMES.indexOf(name) < 0) { return; }
      if (allowed[name]) {
        if (allowed[name].indexOf(value) >= 0) { state[name] = value; }
      } else if (name === "from" || name === "to") {
        if (DATE.test(value)) { state[name] = value; }
      } else if (name === "side") {
        if (filters.event_date && ["before", "after", "undated"].indexOf(value) >= 0) { state.side = value; }
      } else if (name === "tone_min" || name === "tone_max") {
        var n = Number(value);
        if (filters.tone && value !== "" && isFinite(n) && n >= filters.tone_min && n <= filters.tone_max) { state[name] = n; }
      } else if (name === "q") {
        if (value.length <= 200) { state.q = value; }
      } else if (name === "page") {
        var p = parseInt(value, 10);
        if (p >= 1 && String(p) === value) { state.page = p; }
      }
    });
    return state;
  }

  function stateHash(state) {
    var parts = [];
    NAMES.forEach(function (name) {
      var v = state[name];
      if (v === undefined || v === null || v === "" || (name === "page" && v === 1)) { return; }
      parts.push(encodeURIComponent(name) + "=" + encodeURIComponent(String(v)));
    });
    return parts.length ? PREFIX + parts.join("&") : "";
  }

  function matches(row, state, filters) {
    var n = norm(row);
    var keys = ["source", "region", "type", "status", "access"];
    for (var i = 0; i < keys.length; i += 1) {
      if (state[keys[i]] && n[keys[i]] !== state[keys[i]]) { return false; }
    }
    if (state.from && (!row.date || row.date < state.from)) { return false; }
    if (state.to && (!row.date || row.date > state.to)) { return false; }
    if (state.side && filters.event_date && side(row, filters.event_date) !== state.side) { return false; }
    if (state.tone_min !== undefined && (row.tone === null || row.tone === undefined || row.tone < state.tone_min)) { return false; }
    if (state.tone_max !== undefined && (row.tone === null || row.tone === undefined || row.tone > state.tone_max)) { return false; }
    if (state.q) {
      var hay = [row.headline || "", row.source_name || "", row.source || ""].join(" ").toLowerCase();
      if (hay.indexOf(state.q.toLowerCase()) < 0) { return false; }
    }
    return true;
  }

  function render(container, data, block, app) {
    var L = app.labels;
    var el = app.el;
    var filters = block.filters || {};
    var rows = (((data || {}).sections || {}).documents || {}).rows || [];
    var pageSize = filters.page_size || 200;
    var state = parseState(window.location.hash, filters);

    var form = el("div", "filters");
    var controls = {};

    function select(name, label, options) {
      var wrap = el("label", null, label);
      var s = el("select");
      var all = el("option", null, L.all);
      all.value = "";
      s.appendChild(all);
      options.forEach(function (o) {
        var opt = el("option", null, o.label);
        opt.value = o.value;
        s.appendChild(opt);
      });
      wrap.appendChild(s);
      form.appendChild(wrap);
      controls[name] = s;
    }

    function input(name, label, type, attrs) {
      var wrap = el("label", null, label);
      var i = el("input");
      i.type = type;
      Object.keys(attrs || {}).forEach(function (k) { if (attrs[k] !== null && attrs[k] !== undefined) { i.setAttribute(k, String(attrs[k])); } });
      wrap.appendChild(i);
      form.appendChild(wrap);
      controls[name] = i;
    }

    function simple(list, unknownLabel) {
      return (list || []).map(function (v) { return { value: v, label: v === "unknown" ? unknownLabel : v }; });
    }

    select("source", L.filter_source, filters.sources || []);
    select("region", L.filter_region, simple(filters.regions, L.unknown));
    select("type", L.filter_type, simple(filters.types, L.unknown));
    select("status", L.filter_status, simple(filters.statuses, L.unknown));
    select("access", L.filter_access, simple(filters.access, L.unknown));
    input("from", L.filter_from, "date", { min: filters.date_min, max: filters.date_max });
    input("to", L.filter_to, "date", { min: filters.date_min, max: filters.date_max });
    if (filters.event_date) {
      select("side", L.filter_side, [
        { value: "before", label: L.side_before },
        { value: "after", label: L.side_after },
        { value: "undated", label: L.side_undated }
      ]);
    }
    if (filters.tone) {
      input("tone_min", L.filter_tone_min, "number", { min: filters.tone_min, max: filters.tone_max, step: "0.5" });
      input("tone_max", L.filter_tone_max, "number", { min: filters.tone_min, max: filters.tone_max, step: "0.5" });
    }
    input("q", L.filter_text, "search", { maxlength: 200 });
    var clear = el("button", "clear", L.clear);
    clear.type = "button";
    form.appendChild(clear);
    container.appendChild(form);

    var count = el("p", "doc-count");
    container.appendChild(count);
    var pagerTop = el("div", "pager");
    container.appendChild(pagerTop);
    var tableWrap = el("div", "table-wrap");
    container.appendChild(tableWrap);

    function setControls() {
      Object.keys(controls).forEach(function (name) {
        var v = state[name];
        controls[name].value = v === undefined || v === null ? "" : String(v);
      });
    }

    function readControls() {
      var next = { page: 1 };
      Object.keys(controls).forEach(function (name) {
        var v = controls[name].value;
        if (v === "") { return; }
        if (name === "tone_min" || name === "tone_max") {
          var n = Number(v);
          if (isFinite(n)) { next[name] = Math.max(filters.tone_min, Math.min(filters.tone_max, n)); }
        } else {
          next[name] = v;
        }
      });
      return next;
    }

    function writeHash() {
      var hash = stateHash(state);
      var url = window.location.pathname + window.location.search + hash;
      try {
        window.history.replaceState(null, "", hash ? url : window.location.pathname + window.location.search);
      } catch (e) {
        if (hash) { window.location.hash = hash; }
      }
    }

    function headerRow(withTone) {
      var tr = el("tr");
      var heads = [L.headline, L.source, L.region, L.date, L.type, L.status, L.found_by, L.access];
      if (withTone) { heads.push(L.tone); }
      heads.push(L.copies, L.reach);
      heads.forEach(function (h) { tr.appendChild(el("th", null, h)); });
      var thead = el("thead");
      thead.appendChild(tr);
      return thead;
    }

    function docRow(row, withTone) {
      var tr = el("tr");
      var first = el("td", "doc-cell");
      first.appendChild(el("p", "doc-headline", row.headline || L.untitled));
      if (row.summary) { first.appendChild(el("p", "doc-summary", row.summary)); }
      var links = el("p", "doc-links");
      [app.readerLink(row.reader, L.read_saved), app.externalLink(row.url, L.original), app.openInGraph(row.id)].forEach(function (n) {
        if (n) { links.appendChild(n); links.appendChild(document.createTextNode(" ")); }
      });
      if (links.childNodes.length) { first.appendChild(links); }
      tr.appendChild(first);
      var n = norm(row);
      var textStatus = row.text_status ? " (" + L.text_status + ": " + row.text_status + ")" : "";
      var cells = [
        row.source_name || row.source || L.unknown,
        n.region === "unknown" ? L.unknown : n.region,
        row.date ? row.date + (row.date_estimated ? " (" + L.estimated + ")" : "") : L.empty,
        n.type === "unknown" ? L.unknown : n.type,
        (n.status === "unknown" ? L.unknown : n.status) + textStatus,
        row.found_by || L.empty,
        n.access === "archived" ? n.access + " (" + L.archived + ")" : n.access
      ];
      if (withTone) {
        cells.push(row.tone === null || row.tone === undefined ? L.not_measured
          : app.score(row.tone) + " (" + app.fill(L.raters, { n: row.tone_raters === null || row.tone_raters === undefined ? 0 : row.tone_raters }) + ")");
      }
      cells.push(app.int(row.copies || 0), app.int(row.direct || 0) + " / " + app.int(row.total || 0));
      cells.forEach(function (c) { tr.appendChild(el("td", null, c)); });
      return tr;
    }

    function pager(holder, pages) {
      while (holder.firstChild) { holder.removeChild(holder.firstChild); }
      if (pages <= 1) { return; }
      var prev = el("button", null, L.previous);
      prev.type = "button";
      prev.disabled = state.page <= 1;
      prev.addEventListener("click", function () { state.page -= 1; update(true); });
      var next = el("button", null, L.next);
      next.type = "button";
      next.disabled = state.page >= pages;
      next.addEventListener("click", function () { state.page += 1; update(true); });
      holder.appendChild(prev);
      holder.appendChild(el("span", null, app.fill(L.page, { page: app.int(state.page), pages: app.int(pages) })));
      holder.appendChild(next);
    }

    function update(write) {
      var shown = rows.filter(function (r) { return matches(r, state, filters); });
      var pages = Math.max(1, Math.ceil(shown.length / pageSize));
      if (state.page > pages) { state.page = pages; }
      count.textContent = app.fill(L.showing, { shown: app.int(shown.length), total: app.int(rows.length) });
      pager(pagerTop, pages);
      while (tableWrap.firstChild) { tableWrap.removeChild(tableWrap.firstChild); }
      if (!shown.length) {
        tableWrap.appendChild(el("p", "note", L.no_match));
      } else {
        var withTone = !!filters.tone;
        var table = el("table", "doc-table");
        table.appendChild(headerRow(withTone));
        var body = el("tbody");
        shown.slice((state.page - 1) * pageSize, state.page * pageSize).forEach(function (r) { body.appendChild(docRow(r, withTone)); });
        table.appendChild(body);
        tableWrap.appendChild(table);
      }
      if (write) { writeHash(); }
    }

    Object.keys(controls).forEach(function (name) {
      var c = controls[name];
      c.addEventListener(c.tagName === "SELECT" ? "change" : "input", function () {
        state = readControls();
        update(true);
      });
    });
    clear.addEventListener("click", function () {
      state = { page: 1 };
      setControls();
      update(true);
    });
    window.addEventListener("hashchange", function () {
      if (window.location.hash.indexOf(PREFIX) !== 0) { return; }
      state = parseState(window.location.hash, filters);
      setControls();
      update(false);
    });

    setControls();
    update(false);
  }

  window.TracehoundDocuments = { render: render, parseState: parseState, matches: matches, stateHash: stateHash };
})();
