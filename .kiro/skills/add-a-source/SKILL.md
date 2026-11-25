---
name: add-a-source
description: Step-by-step procedure for adding a news outlet to tracehound as a source profile in sources/, finding its sitemaps and feeds, recording access limits and checking the profile. Use when adding, fixing or reviewing a source profile.
---

# Adding a source

A source is one TOML file in `sources/`. Adding a source needs no code changes. Format rules are in `.kiro/steering/sources.md`; this skill is the procedure.

## 1. Choose the key

Short, lowercase, stable, ASCII, words joined by hyphens: `example-wire`, `daily-example`. Check `sources/` for an existing profile under another key first.

## 2. Read robots.txt

Fetch `https://<domain>/robots.txt`. Note `Sitemap:` lines and any `Disallow` rules that cover article or sitemap paths. If tracehound's user agent or all agents are disallowed from article pages, record the source as blocked and stop after step 6.

## 3. Find discovery points, in this order

1. **News sitemap** (`<news:news>` entries), often listed in robots.txt or at `/news-sitemap.xml`. Best: recent stories with dates.
2. **Sitemap index**, usually `/sitemap.xml` or `/sitemap_index.xml`, with dated child sitemaps.
3. **RSS or Atom feeds:** look for `<link rel="alternate" type="application/rss+xml">` on the homepage and section pages.
4. **Topic or tag pages** for the subject, and **archive pages** by date.

For each candidate, fetch it once and note whether it works, how many entries it lists and whether entries have dates. Fetch at most 20 pages in total, two seconds apart.

## 4. Check one article

Pick one recent article from the best discovery point. Confirm that `trafilatura` gets the headline, date and body text. If it doesn't, add short extraction notes to the profile (for example which date field is reliable). If the text is cut off by a paywall, record `partial` or `paywalled` access; never work around it.

## 5. Write the profile

Fields: key, display name, region, kind, domains (including `www.` and mobile variants), aliases used in attribution ("according to …"), discovery entries in preference order, extraction notes, access notes. Use the exact field names in `.kiro/steering/sources.md` and the design's profile schema.

## 6. Check it

Run `tracehound sources --check <key>` through `.venv`. Fix every problem it reports. A profile is finished only when the check passes.

## 7. Fixture (optional)

If a test needs the profile, add a small synthetic sitemap or feed under `tests/fixtures/sources/<key>/` with invented headlines and URLs. Never copy real article text.
