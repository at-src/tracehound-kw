"""Data for the report site's interactive pages, built from ``report.json`` and ``graph.json``.

The site (``site/index.html`` with ``site.js``, ``explore.js``, ``language.js`` and ``search.js``) reads one
object, ``window.TRACEHOUND_SITE``, written to ``site-data.js``. It has three parts:

- ``data``: the run overview, headline findings, the turns of the story (claims in date order), daily counts,
  the source table, region figures and every document;
- ``graph``: claims with their seed, credited origin and adoption by source, sources with PageRank, network
  layout and roles, documents with the claims they carry, and the citations between them;
- ``language``: how documents carried each claim (asserted, hedged, denied, label), when framing was recorded.

Every figure here is a value from a saved query exported to ``report.json`` or ``graph.json``, or a count over
their rows. Nothing is read from the graph store, and no full text or subject sentence is included.
"""

from __future__ import annotations

import collections
import datetime
import statistics
from collections.abc import Mapping
from typing import Any

RESOLUTION = {"name": "outlet", "claim_date": "claim", "url": "url", "external_id": "url", "domain": "url",
              "host": "url"}
KIND = {"link": "link", "reference": "link", "credit": "credit", "first_credit": "first_credit"}
TEXT = {"full": "f", "partial": "p"}


def _day(value: Any) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _mean(values: list[float]) -> float | None:
    return round(statistics.fmean(values), 2) if values else None


def _pct(part: int, whole: int) -> int | None:
    return round(100 * part / whole) if whole else None


def _props(node: Mapping[str, Any]) -> dict[str, Any]:
    return dict(node.get("properties") or {})


def region_groups(sources: list[dict[str, Any]]) -> tuple[str, str]:
    """The labels of the two region groups the site colours: the most common region of sources in the run, and
    every other region together."""
    counts = collections.Counter(s.get("region") for s in sources if s.get("in_corpus") and s.get("region"))
    if not counts:
        return ("In the run", "Other")
    first = counts.most_common(1)[0][0]
    rest = sorted(r for r in counts if r != first)
    return (first, rest[0] if len(rest) == 1 else "Other regions")


def site_payload(report: Mapping[str, Any], graph: Mapping[str, Any]) -> dict[str, Any]:
    run = report.get("run") or {}
    sections = report.get("sections") or {}
    nouns = run.get("nouns") or {"document": ["document", "documents"], "source": ["source", "sources"]}

    nodes: dict[str, dict[str, dict[str, Any]]] = collections.defaultdict(dict)
    for n in graph.get("nodes") or []:
        p = _props(n)
        nodes[n["label"]][str(p.get("key") or p.get("id"))] = p
    docs = {k: d for k, d in nodes["Document"].items() if d.get("counted") and d.get("status") == "ok"}
    publisher: dict[str, str] = {}
    carries: dict[str, list[tuple[str, list[int]]]] = collections.defaultdict(list)
    cites: list[tuple[str, str, str, dict[str, Any]]] = []
    for r in graph.get("relationships") or []:
        p = _props(r)
        if r["type"] == "PUBLISHED":
            publisher.setdefault(r["to_key"], r["from_key"])
        elif r["type"] == "CARRIES" and r["from_key"] in docs:
            carries[r["from_key"]].append((r["to_key"], list(p.get("sentence_indexes") or [])))
        elif r["type"] == "CITES" and r["from_key"] in docs:
            cites.append((r["from_key"], r["to_key"], r["to_label"], p))

    if not nodes["Claim"]:
        _trace_documents(docs, cites, carries, nodes, sections)

    # Sources in the network: those that published counted documents and those cited.
    sources = nodes["Source"]
    order = sorted(docs, key=lambda d: (str(docs[d].get("date") or ""), d))
    sid = {d: i for i, d in enumerate(order)}
    claims_sorted = sorted(nodes["Claim"].values(), key=lambda c: (-int(c.get("documents") or 0), str(c["key"])))
    cidx = {c["key"]: i for i, c in enumerate(claims_sorted)}
    published = set(publisher.get(d) for d in docs)
    region_a, region_b = region_groups([s for k, s in sources.items() if k in published])

    def group(region: Any) -> str | None:
        if not region:
            return None
        return "US" if region == region_a else "Europe"

    doc_rows = {r["id"]: r for r in (sections.get("documents") or {}).get("rows") or []}
    related = (report.get("related") or {}).get("documents") or {}
    reliance = (report.get("reliance") or {}).get("documents") or {}
    stories = []
    for d in order:
        p = docs[d]
        carried = carries.get(d, [])
        tone = p.get("tone")
        story = {"id": sid[d], "d": p.get("date"), "o": publisher.get(d), "h": p.get("headline") or "",
                 "u": p.get("url"), "s": int(tone) if isinstance(tone, (int, float)) else None,
                 "c": sorted({cidx[k] for k, _ in carried if k in cidx}),
                 "p": sorted({cidx[k] for k, idx in carried if k in cidx and 0 in idx}),
                 "t": TEXT.get(p.get("text_status"), "n"),
                 "pr": round(float(p.get("pagerank") or 0) * 10000, 3),
                 "r": (doc_rows.get(d) or {}).get("reader")}
        entry = related.get(d) or {}
        rs = [[sid[r["id"]], r["shared"], [_item(x, sid, nodes["Document"]) for x in r["items"]]]
              for r in entry.get("shared_references") or [] if r["id"] in sid]
        rc = [[sid[r["id"]], r["together"], r["citing"]] for r in entry.get("co_cited") or [] if r["id"] in sid]
        if rs:
            story["rs"] = rs
        if rc:
            story["rc"] = rc
        rel = reliance.get(d)
        if rel:
            story["rl"] = [rel[k] for k in RELIANCE_FIELDS]
        stories.append(story)

    # Citations between documents, and to sources.
    carried_by = {d: {k for k, _ in carries.get(d, [])} for d in docs}
    edges = []
    in_w: collections.Counter = collections.Counter()
    out_w: collections.Counter = collections.Counter()
    in_pairs: dict[str, set] = collections.defaultdict(set)
    out_pairs: dict[str, set] = collections.defaultdict(set)
    pair_w: dict[tuple[str, str], collections.Counter] = collections.defaultdict(collections.Counter)
    for f, t, label, p in cites:
        if label == "Document" and t not in docs:
            # A linked document outside the run (a post, a press release, an official page) is drawn as its
            # publishing source, so a story that links to it still shows the tie.
            if not publisher.get(t) or f not in docs:
                continue
            t, label = publisher[t], "Source"
        kind = KIND.get(str(p.get("kind")), "link")
        shared = carried_by.get(f, set()) & carried_by.get(t, set()) if label == "Document" else carried_by.get(f, set())
        target_source = publisher.get(t) if label == "Document" else t
        edge = {"f": sid[f], "t": sid[t] if label == "Document" else t, "k": kind,
                "w": int(p.get("count") or 1), "c": sorted(cidx[k] for k in shared if k in cidx),
                "r": RESOLUTION.get(str(p.get("resolution")), "url")}
        if p.get("purpose"):
            edge["pu"] = sorted(str(x) for x in p["purpose"])
        if p.get("contexts"):
            edge["cx"] = str(p["contexts"][0])
        edges.append(edge)
        src = publisher.get(f)
        if src and target_source and target_source != src:
            pair_w[(src, target_source)][kind] += 1
    for (a, b), kinds in pair_w.items():
        w = sum(kinds.values())
        out_w[a] += w
        in_w[b] += w
        out_pairs[a].add(b)
        in_pairs[b].add(a)

    per_source = collections.Counter(publisher.get(d) for d in docs)
    with_text = collections.Counter(publisher.get(d) for d in docs if docs[d].get("text_status") in TEXT)
    ranking = {r["key"]: r for r in (sections.get("ranking") or {}).get("rows") or []}
    layout = {n["id"]: n for n in ((report.get("graph_view") or {}).get("nodes") or [])}
    gv = report.get("graph_view") or {}
    width, height = float(gv.get("width") or 1), float(gv.get("height") or 1)
    keys = sorted({k for k in per_source if k} | set(in_w) | set(out_w))

    # Claims: seed, credited origin, adoption.
    first_rows = {r["key"]: r for r in (sections.get("first_reporter") or {}).get("rows") or []}
    seeds_of: dict[str, list[str]] = collections.defaultdict(list)
    origins_of: dict[str, list[str]] = collections.defaultdict(list)
    claims_out = []
    for c in claims_sorted:
        key = c["key"]
        carriers = sorted((d for d in docs if key in carried_by[d]),
                          key=lambda d: (str(docs[d].get("date") or ""), d))
        if not carriers:
            continue
        carriers_set = set(carriers)
        fr = first_rows.get(key) or {}
        firsts = [x["id"] for x in fr.get("first") or [] if x.get("id") in docs]
        seed = firsts[0] if firsts else carriers[0]
        # A traced entry starts at the document it is traced from, whatever the dates of the documents reaching it.
        if c.get("traced") and key[len("doc-"):] in docs:
            seed = key[len("doc-"):]
        first_day = _day(docs[seed].get("date"))
        seed_src = publisher.get(seed)
        same_day = list(dict.fromkeys(publisher.get(d) for d in carriers
                                      if docs[d].get("date") == docs[seed].get("date") and publisher.get(d)))
        credits: collections.Counter = collections.Counter()
        first_credits: collections.Counter = collections.Counter()
        for f, t, label, p in cites:
            if key not in carried_by.get(f, set()) or p.get("kind") not in ("credit", "first_credit"):
                continue
            target = publisher.get(t) if label == "Document" else t
            if target and target != publisher.get(f):
                credits[target] += 1
                if p.get("kind") == "first_credit":
                    first_credits[target] += 1
        carrier_sources = {publisher.get(d) for d in carriers}
        credited = [{"src": s, "stories": n, "first_credits": first_credits[s], "eligible": s in carrier_sources}
                    for s, n in credits.most_common(6)]
        eligible = [x for x in credited if x["eligible"]]
        origin, basis = (eligible[0]["src"], "credited") if eligible else (seed_src, "first")
        if basis == "first":
            # No source is credited: when several of the claim's documents link to the same outside source
            # (a post, an announcement, an official page), the claim is traced from that source.
            linked: collections.Counter = collections.Counter()
            run_sources = set(publisher.get(d) for d in docs)
            for f, t, label, p in cites:
                if f not in carriers_set:
                    continue
                target = publisher.get(t) if label == "Document" and t not in docs else (t if label != "Document" else None)
                if target and target not in run_sources:
                    linked[target] += 1
            top = [(n, k) for k, n in linked.items() if n >= 2]
            if top:
                origin, basis = sorted(top, key=lambda x: (-x[0], x[1]))[0][1], "linked"
        # When the credited origin carried the claim on the first day, its earliest document is the seed: on a tie
        # of first-day carriers the one the others credit is the one the claim is traced from.
        if basis == "credited" and origin != seed_src:
            own = [d for d in carriers if publisher.get(d) == origin]
            if own and docs[own[0]].get("date") == docs[seed].get("date"):
                seed, seed_src = own[0], origin
                same_day = [origin] + [o for o in same_day if o != origin]
        seeds_of[seed_src].append(key)
        origins_of[origin].append(key)
        adoption = []
        by_src: dict[str, list[str]] = collections.defaultdict(list)
        for d in carriers:
            by_src[publisher.get(d)].append(d)
        for s, ds in by_src.items():
            day = _day(docs[ds[0]].get("date"))
            lag = (day - first_day).days if day and first_day else 0
            adoption.append({"o": s, "id": sid[ds[0]], "d": docs[ds[0]].get("date"), "lag": lag, "n": len(ds)})
        adoption.sort(key=lambda a: (a["o"] != seed_src, a["lag"], a["o"] or ""))
        others = [d for d in carriers if publisher.get(d) != origin]
        others_text = [d for d in others if docs[d].get("text_status") in TEXT]
        credit_origin = {f for f, t, label, p in cites if f in set(others_text)
                         and (t == origin or (label == "Document" and publisher.get(t) == origin))}
        tones = [float(docs[d]["tone"]) for d in carriers if isinstance(docs[d].get("tone"), (int, float))]
        claims_out.append({
            "key": key, "label": c.get("label"), "first_date": docs[seed].get("date"),
            "seed": {"id": sid[seed], "o": seed_src, "d": docs[seed].get("date")}, "same_day_outlets": same_day,
            "earlier_body_mentions": [], "n_earlier_body_mentions": 0, "origin": origin, "origin_basis": basis,
            "credited": credited, "stories": len(carriers),
            "primary": sum(1 for d in carriers if any(k == key and 0 in idx for k, idx in carries[d])),
            "outlets": len(by_src), "adoption": adoption,
            "lag_median": int(statistics.median([a["lag"] for a in adoption])) if adoption else 0,
            "outlets_day0": sum(a["lag"] == 0 for a in adoption), "outlets_by_day1": sum(a["lag"] <= 1 for a in adoption),
            "others": len(others), "others_with_text": len(others_text), "others_no_text": len(others) - len(others_text),
            "credit_origin": len(credit_origin), "credit_origin_on_claim": len(credit_origin),
            "pct_credit_of_text": _pct(len(credit_origin), len(others_text)),
            "mean_score": _mean(tones), "pct_negative": _pct(sum(t < 0 for t in tones), len(tones))})
        if c.get("seed"):
            claims_out[-1]["seed_doc"] = True
        root = reliance.get(key[len("doc-"):]) if c.get("traced") else None
        if root:
            claims_out[-1]["rl"] = [root[k] for k in RELIANCE_FIELDS]

    source_rows = []
    for k in keys:
        s = sources.get(k) or {"key": k, "name": k}
        r = ranking.get(k) or {}
        pos = layout.get(k) or {}
        kind = "document" if s.get("kind") == "primary" else "outlet"
        iw, ow = in_w[k], out_w[k]
        role = ("hybrid" if iw >= 5 and ow >= 5 and iw >= ow else "seed" if iw > ow else
                "amplifier" if ow > iw and ow >= 3 else "other")
        source_rows.append({
            "k": k, "kind": kind, "name": s.get("name") or k, "region": group(s.get("region")),
            "in_corpus": bool(s.get("in_corpus")), "pr": round(float(r.get("total") or s.get("pagerank") or 0), 6),
            "pr_unweighted": round(float(r.get("total_unweighted") or 0), 6),
            "pr_d50": round(float(r.get("total_d50") or 0), 6), "pr_d95": round(float(r.get("total_d95") or 0), 6),
            "in_w": iw, "in_outlets": len(in_pairs[k]), "out_w": ow, "out_outlets": len(out_pairs[k]),
            "stories": per_source[k], "with_text": with_text[k], "role": role, "seeds": seeds_of.get(k, []),
            "origins": origins_of.get(k, []),
            "xy": [round(float(pos.get("x", width / 2)) / width, 4), round(float(pos.get("y", height / 2)) / height, 4)]})
    ranked = sorted(source_rows, key=lambda s: -s["pr"])
    in_story = collections.Counter(e["t"] for e in edges if isinstance(e["t"], int))
    full = sum(1 for d in docs if docs[d].get("text_status") == "full")
    partial = sum(1 for d in docs if docs[d].get("text_status") == "partial")
    citing = {e["f"] for e in edges}
    graph_out = {
        "claims_index": [{"i": cidx[c["key"]], "key": c["key"], "label": c.get("label")} for c in claims_sorted],
        "sources": source_rows,
        "outlet_edges": [{"f": a, "t": b, "w": sum(k.values()), "kinds": dict(k)} for (a, b), k in sorted(pair_w.items())],
        "stories": stories, "edges": edges, "claims": claims_out,
        "pagerank": {"outlets": [{"k": s["k"], "pr": s["pr"], "rank": i + 1} for i, s in enumerate(ranked)],
                     "stories_top": [{"id": s["id"], "pr": s["pr"], "in": in_story[s["id"]]}
                                     for s in sorted(stories, key=lambda s: -s["pr"])[:100]],
                     "story_graph_sources_top": [],
                     "note": "Document PageRank values are multiplied by 10,000. Source PageRank totals add a source's "
                             "own score and its documents' scores."},
        "stats": {"stories": len(docs), "with_text": full + partial, "full_text": full, "partial_text": partial,
                  "no_text": len(docs) - full - partial, "edges": len(edges),
                  "edges_by_kind": dict(collections.Counter(e["k"] for e in edges)),
                  "edges_by_resolution": dict(collections.Counter(e["r"] for e in edges)),
                  "citing_stories": len(citing), "pct_citing_of_text": _pct(len(citing), full + partial) or 0,
                  "story_to_story_edges": sum(isinstance(e["t"], int) for e in edges), "outlet_pairs": len(pair_w),
                  "external_outlets_cited": sum(1 for s in source_rows if not s["in_corpus"]),
                  "stories_cited_by_another": len(in_story)},
        "network_layout": {"method": "tracehound force layout", "w": 1, "h": 1},
        "nouns": nouns,
    }
    purpose = (report.get("limits") or {}).get("citation_purpose")
    if purpose:
        graph_out["purpose"] = {k: purpose.get(k) for k in ("with_purpose", "unknown", "reliance", "base")}

    # The overview data.
    window = run.get("window") or {}
    first_day, last_day = _day(window.get("start")), _day(window.get("end"))
    days = []
    if first_day and last_day:
        day = first_day
        while day <= last_day:
            days.append(day.isoformat())
            day += datetime.timedelta(days=1)
    dated = sorted(str(d.get("date")) for d in docs.values() if d.get("date"))
    # The run's window sets the unit, so a few old documents (cited pages, archive dates) do not turn a
    # two-week story into year columns; runs without a window fall back to the span of their dates.
    if first_day and last_day:
        yearly = (last_day - first_day).days > 366
    else:
        yearly = bool(dated) and (_day(dated[-1]) - _day(dated[0])).days > 366
    if yearly:
        # Runs that span more than a year are counted by year: one bucket per year, dated 1 January.
        days = [f"{y:04d}-01-01" for y in range(int(dated[0][:4]), int(dated[-1][:4]) + 1)]
    elif dated:
        first_day, last_day = max(first_day or _day(dated[0]), _day(dated[0])), min(last_day or _day(dated[-1]), _day(dated[-1]))
        days = []
        day = first_day
        while day <= last_day and len(days) < 400:
            days.append(day.isoformat())
            day += datetime.timedelta(days=1)
    daily = {d: {"date": d, "total": 0, "by_region": {"US": 0, "Europe": 0}, "negative": 0, "neutral": 0,
                 "positive": 0, "scores": []} for d in days}
    for d in docs.values():
        row = daily.get(str(d.get("date"))[:4] + "-01-01" if yearly else str(d.get("date")))
        if row is None:
            continue
        row["total"] += 1
        grp = group((sources.get(publisher.get(d["id"])) or {}).get("region"))
        if grp:
            row["by_region"][grp] += 1
        tone = d.get("tone")
        if isinstance(tone, (int, float)):
            row["scores"].append(float(tone))
            row["negative" if tone < 0 else "positive" if tone > 0 else "neutral"] += 1
    daily_out = [{k: v for k, v in r.items() if k != "scores"} | {"mean_score": _mean(r["scores"])}
                 for r in daily.values()]
    if yearly:
        # Runs of 3 or more empty years fold into one entry marked as a gap, so the charts show the busy years.
        folded, i = [], 0
        while i < len(daily_out):
            j = i
            while j < len(daily_out) and not daily_out[j]["total"]:
                j += 1
            if j - i >= 3:
                folded.append(daily_out[i] | {"gap_to": daily_out[j - 1]["date"]})
                i = j
            else:
                folded.append(daily_out[i])
                i += 1
        daily_out = folded
    table = {r["key"]: r for r in (sections.get("sources") or {}).get("rows") or []}
    limits_rows = {r["key"]: r for r in ((report.get("limits") or {}).get("completeness") or {}).get("rows") or []}
    outlets = []
    for k in sorted(per_source, key=lambda k: -per_source[k]):
        if not k:
            continue
        s = sources.get(k) or {}
        t = table.get(k) or {}
        mine = [d for d in docs.values() if publisher.get(d["id"]) == k]
        tones = [float(d["tone"]) for d in mine if isinstance(d.get("tone"), (int, float))]
        first = min(mine, key=lambda d: (str(d.get("date")), d["id"]))
        lim = limits_rows.get(k) or {}
        found = int(lim.get("found") or 0)
        outlets.append({"slug": k, "name": s.get("name") or k, "country": s.get("region"), "region": group(s.get("region")),
                        "kind": s.get("kind"), "stories": len(mine), "about_huang": len(mine),
                        "mean_score": _mean(tones), "pct_negative": _pct(sum(x < 0 for x in tones), len(tones)),
                        "opinion_share": _pct(sum(d.get("type") == "opinion" for d in mine), len(mine)) or 0,
                        "first_scandal_story": {"date": first.get("date"), "headline": first.get("headline"),
                                                "url": first.get("url")},
                        "completeness": ("high" if found and int(lim.get("read_full") or 0) >= 0.8 * found else
                                         "medium" if found and int(lim.get("read_full") or 0) + int(lim.get("read_partial") or 0) >= 0.8 * found
                                         else "low"),
                        "aggregator_recall": None, "pages_read": int(lim.get("attempted") or 0),
                        "notes": lim.get("access_note") or s.get("access_note") or "",
                        "pagerank": t.get("pagerank"), "citations_made": t.get("citations_made"),
                        "citations_received": t.get("citations_received")})
    timeline = []
    for c in sorted(claims_out, key=lambda c: (str(c["first_date"]), -c["stories"])):
        seed = docs[order[c["seed"]["id"]]]
        timeline.append({"date": c["first_date"], "event": c["label"],
                         "first_outlet": ", ".join(dict.fromkeys(
                             (sources.get(o) or {}).get("name", o) for o in c["same_day_outlets"][:3])),
                         "first_headline": seed.get("headline"), "url": seed.get("url"),
                         "same_day_outlets": [(sources.get(o) or {}).get("name", o) for o in c["same_day_outlets"]],
                         "outlets_total": c["outlets"], "stories_total": c["stories"], "key": c["key"]})
    regions = {}
    for r in (sections.get("regions") or {}).get("rows") or []:
        grp = group(r.get("region"))
        if grp and grp not in regions:
            regions[grp] = {"stories": r.get("documents"), "median_score": r.get("median_tone"),
                            "pct_negative": None, "opinion_share": None}
    summary = ((sections.get("covers") or {}).get("rows") or [{}])[0]
    stories_list = []
    for d in order:
        p = docs[d]
        tone = p.get("tone")
        scores = p.get("tone_scores") or []
        stories_list.append({"id": sid[d], "date": p.get("date"), "outlet": (sources.get(publisher.get(d)) or {}).get("name"),
                             "slug": publisher.get(d), "region": group((sources.get(publisher.get(d)) or {}).get("region")),
                             "headline": p.get("headline"), "dek": p.get("summary"), "url": p.get("url"),
                             "type": p.get("type"), "topics": [cidx_key for cidx_key, _ in carries.get(d, [])][:3],
                             "about_huang": True,
                             "scores": {k: (v if isinstance(v, int) and v != -99 else None)
                                        for k, v in zip("abc", scores)},
                             "score": int(tone) if isinstance(tone, (int, float)) else None, "rationale": "",
                             "found_via": [p.get("found_by")], "date_estimated": bool(p.get("date_estimated")),
                             "reader": (doc_rows.get(d) or {}).get("reader")})
    data = {
        "meta": {"title": run.get("topic") or run.get("name"), "subject": run.get("subject"),
                 "window": {"from": window.get("start"), "to": window.get("end")},
                 "generated_at": run.get("created_at"), "outlets_scanned": len([k for k in per_source if k]),
                 "pages_read": len(docs), "stories_total": len(docs), "stories_about_huang": len(docs),
                 "event_date": run.get("event_date"), "nouns": nouns, "unit": "year" if yearly else "day",
                 "regions": {"US": region_a, "Europe": region_b},
                 "limits": _limits(report), "method": "", "credits": ""},
        "headline_findings": [{"title": f.get("title"), "detail": " ".join(f.get("details") or [])}
                              for f in report.get("findings") or []],
        "timeline": timeline, "daily": daily_out, "outlets": outlets, "topics": [], "framing": [],
        "election": None, "region_compare": regions if len(regions) == 2 else None, "stories": stories_list,
        "market": None, "baseline": None, "statements": None,
        "summary": summary,
    }
    return {"data": data, "graph": graph_out, "language": None}


TRACED = 8
# The order of a story's "rl" list: reach and upstream along all citations, then along reliance citations only.
RELIANCE_FIELDS = ("direct", "total", "others", "upstream", "reliance_direct", "reliance_total", "reliance_upstream")


def _item(x: str, sid: Mapping[str, int], documents: Mapping[str, Mapping[str, Any]]) -> int | str:
    """A shared item of ``shared_references``: the story id of a counted document, the headline of any other
    document, or the source key unchanged."""
    if x in sid:
        return sid[x]
    doc = documents.get(x)
    return str(doc.get("headline") or x) if doc is not None else x


def _trace_documents(docs, cites, carries, nodes, sections) -> None:
    """Runs without claims (papers, rulings, articles) follow their most reached documents instead: each becomes
    an entry carried by the document and by every document that reaches it along citations, within 6 hops."""
    citing: dict[str, set[str]] = collections.defaultdict(set)
    for f, t, label, _ in cites:
        if label == "Document" and t in docs and f != t:
            citing[t].add(f)
    reach = sorted((r for r in (sections.get("reach") or {}).get("rows") or [] if r.get("id") in docs
                    and int(r.get("total") or 0) > 0), key=lambda r: (-int(r["total"]), r["id"]))
    # The run's own seeds come first, so the page opens on the document the user asked about.
    seeds = sorted(d for d in docs if docs[d].get("found_by") == "seed")
    roots = seeds + [r["id"] for r in reach if r["id"] not in seeds]
    for root in roots[:max(TRACED, len(seeds))]:
        seen, frontier = {root}, {root}
        for _ in range(6):
            frontier = {f for t in frontier for f in citing.get(t, ())} - seen
            seen |= frontier
        key = "doc-" + root
        label = "Traced from: " + str(docs[root].get("headline") or root)
        nodes["Claim"][key] = {"key": key, "label": label, "documents": len(seen), "traced": True,
                               "seed": root in seeds}
        for d in seen:
            carries[d].append((key, [0] if d == root else []))


def _limits(report: Mapping[str, Any]) -> list[str]:
    """Plain sentences for the limits list, from the report's own limit blocks."""
    out = []
    for block in (report.get("view_limits") or []):
        out.append(str(block))
    return out


__all__ = ["region_groups", "site_payload"]