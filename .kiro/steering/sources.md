---
inclusion: fileMatch
fileMatchPattern: ["sources/**", "src/tracehound/collect/**", "src/tracehound/adapters/**"]
---

# Sources and collection

## Source profiles

Each source has one profile file in `sources/`. A profile records:

- `key` (short, lowercase, stable), display name, region, kind (news service, newspaper, broadcaster, magazine).
- Domains that belong to it, including mobile and regional variants.
- Where to discover stories, in order of preference: news sitemap, sitemap index, RSS feeds, topic pages, archive pages, site search pages.
- Extraction notes for the site, if `trafilatura` needs help.
- Access notes: blocked, paywalled, partial text. These are facts about the site, never workarounds.

A new source needs only a new profile. No code changes elsewhere.

## Discovery

- Use the source's own listings, and its own site search pages where `robots.txt` allows them. No search engines.
- With the opt-in archive fallback (off by default), a source's listings and pages that its `robots.txt` allows but that could not be read directly for a reason other than an access control (for example HTTP 403, 404 or 410, a 5xx after back-off, a timeout, or a removed listing page) are read from the Internet Archive's public Wayback availability and CDX API instead. A URL that the source's `robots.txt` disallows is recorded as missing with outcome `robots` and is not looked up in the archive. Documents found this way are marked as archived.
- Keep the date window strict: a story outside the window is skipped and counted.
- Record, per source, which discovery methods were tried and what each returned.

## Fetching

- Go through the shared fetcher: honest user agent, `robots.txt` followed, per-host rate limits, back-off on 429 and 503, cached responses in the run folder.
- Never retry a blocked or paywalled page with tricks: no other headers, cookies or user agents, and no archive service that requires a CAPTCHA. Paywalled, login, CAPTCHA and bot-check pages are not read from archives. Record them as missing with the reason.

## Extraction and cleaning

- `trafilatura` for text and metadata. Keep headline, summary, date, URL, links and text separately.
- Flag dates that were estimated and headlines rebuilt from URL slugs.
- Remove duplicates: same canonical URL, wire copies and video or podcast versions with the same headline count once.

## Completeness

Every run produces a per-source completeness record: stories found, stories read in full, read partly, not readable, and why, with documents read from archived copies counted separately. Reports show this record. Missing data is reported, never hidden.
