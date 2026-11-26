# Part 2 review: Collection core and news adapter

Reviewed by the project's `reviewer` agent against `.kiro/specs/tracehound/` (tasks 2.1 to 2.32) and `.kiro/steering/`.

**Suite at review time:** 631 passed, integration tests included.

## Findings

| Severity | Finding | Rule |
|---|---|---|
| High | `collect/run.py` branched on the news domain and imported `adapters/news_seeds.py` by name | Requirement 5.6, 5.8; structure.md |
| Medium | Seed and upstream pages outside every profile could be looked up in the archive, charged to one shared budget | Requirement 48.4 |
| Medium | `structure.md` did not list the Part 2 modules | structure.md, task 1.1 |
| Low | The bare word "captcha" in an article body classified the page as `bot_check` | sources.md, completeness |
| Low | Archive budgets lived in a module-level dict, so two runs in one process could share one | Requirement 48.4 |
| Low | `Fetcher` accepted any user agent as an argument | Requirement 7.1 |
| Risk | An unreachable `robots.txt` (5xx, timeout, network error, too large) was treated as allow-all for the run | RFC 9309; Requirements 7.2, 48.1 |
| Risk | A 403 without markers was archive-eligible, while the steering treats 403 as an access control | security.md, sources.md, tech.md |
| Low | CDX prefix lookups build `https://` prefixes only, a recall gap for http-only sources | none |
| Low | `drop_selectors` support simple selectors only | none |

Known test-only choices judged acceptable: the integration test replaces `fetch.SystemClock` and the Wayback endpoints with local ones, and all its traffic stays on 127.0.0.1.

## Resolution

| Finding | Resolution | Commit |
|---|---|---|
| Core imported a news module | `NewsAdapter` exposes `seed_reader`; the driver uses only the generic adapter hook; a subprocess test checks the imports of a `collect` run | `151a8aa` |
| Archive lookups off the profile's domains | The fallback applies only to URLs on the profile's own domains | `2217c7b` |
| 403 archive-eligible | 403 removed from the eligible statuses in code, design, Requirement 7.7 and 48.4, and task 2.26 | `2217c7b`, spec commit |
| Unreachable `robots.txt` | Treated as disallow-all for the run; design Component 2.1, Algorithm A1 and new Requirement 7.16 | `261d126`, spec commit |
| CAPTCHA false positive | 2xx pages are classed `bot_check` only on challenge markers or the profile's markers | `c89b8cf` |
| Shared archive budgets, free user agent | Budgets belong to one `collect` call; the fetcher always sends the fixed user agent | `37c4f6d` |
| `structure.md` out of step | Updated with the collection modules, tests and fakes; `drop_selectors` limit noted in `CONTRIBUTING.md` | `624fb78` |
| https-only CDX prefixes | Left open: a recall limit, not a safety issue | none |

**Final suite:** 644 passed.