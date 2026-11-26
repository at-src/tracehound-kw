# Part 3 review: Citations and graph analysis

Reviewed by the project's `reviewer` agent against `.kiro/specs/tracehound/` (tasks 3.1 to 3.14) and `.kiro/steering/`.

**Suite at review time:** 716 passed, 1 failed.

## Findings and resolution

| Severity | Finding | Resolution | Commit |
|---|---|---|---|
| Critical | The snapshot property test had no parameters for the new read queries, so the suite failed | The test supplies parameters for every Part 3 read query and its graphs now include citation edges | `232ef42` |
| High | Citation links were canonicalised without the owning profile, so links to a profile's secondary or `www.` domain missed the kept document and became source edges | One shared owning-profile lookup used by collect, citations, trace and seeds | `ffac409`, `b0877f6` |
| Medium | `upsert_cites_doc` did not refuse a self-loop | The query skips rows whose ends are the same node | `5310cb6` |
| Medium | No end-to-end test of the news adapter through cite, trace and rank | Integration test with two synthetic outlets: link to a secondary domain plus a credit, then trace and rank | `2729175` |
| Low | A URL match was labelled `external_id` when both were present | Labels follow the field that matched | `b0877f6` |
| Low | A credit to an unknown source was counted but not written | Known names create their source row; unknown names are dropped from counts and files | `b0877f6` |
| Low | Documents no longer readable kept old outgoing citations | The cite stage clears them | `b0877f6` |
| Low | Traversal checked against a hand-written search | Checked against networkx | `5310cb6` |

## Open for later parts

- A reference citation with an external id outside the corpus and no URL is dropped. The papers adapter (Part 8) needs these as reference documents.
- `shortest_path` returns one of several equal-length paths; which one is up to Relate.
- `LIMIT null` is replaced by a large constant, since Relate requires an integer.

**Final suite:** 723 passed.