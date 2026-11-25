---
inclusion: fileMatch
fileMatchPattern: ["sources/**", "src/tracehound/collect/**", "src/tracehound/adapters/**"]
---

# Sources and collection

## Source profiles

Each source has one profile file in `sources/`. A profile records:

- `key` (short, lowercase, stable), display name, region, kind (news service, newspaper, broadcaster, magazine).
- Domains that belong to it, including mobile and regional variants.
- Where to discover stories, in order of preference: news sitemap, sitemap index, RSS feeds, topic pages, archive pages.
- Extraction notes for the site, if `trafilatura` needs help.
- Access notes: blocked, paywalled, partial text. These are facts about the site, never workarounds.

A new source needs only a new profile. No code changes elsewhere.

## Discovery

- Use the source's own listings only. No search engines.
- Keep the date window strict: a story outside the window is skipped and counted.
- Record, per source, which discovery methods were tried and what each returned.

## Fetching

- Go through the shared fetcher: honest user agent, `robots.txt`, per-host rate limits, back-off on 429 and 503, cached responses in the run folder.
- Never retry a blocked or paywalled page with tricks. Record it as missing with the reason.

## Extraction and cleaning

- `trafilatura` for text and metadata. Keep headline, summary, date, URL, links and text separately.
- Flag dates that were estimated and headlines rebuilt from URL slugs.
- Remove duplicates: same canonical URL, wire copies and video or podcast versions with the same headline count once.

## Completeness

Every run produces a per-source completeness record: stories found, stories read in full, read partly, not readable, and why. Reports show this record. Missing data is reported, never hidden.
