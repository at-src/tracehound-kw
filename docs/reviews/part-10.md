# Part 10 review: Full local text, reader pages and Relate-native search

Reviewed by the project's `reviewer` agent against `.kiro/specs/tracehound/` (tasks 10.1 to 10.4, Requirement 13 as rewritten, Requirement 49, Properties 55 to 57) and `.kiro/steering/cypher.md`.

**Suites at review time:** default 929 passed, integration 6 passed. No Critical or High findings.

## Relate checks

Vector `SEARCH` on Relate 1.3 is exact; a property filter in the `MATCH` applies before `LIMIT`, and scores are (1 + cosine) / 2. Recorded in `docs/reviews/relate-checks.md`, rows 47 to 50 and note H.

## Findings and resolution

| Severity | Finding | Resolution | Commit |
|---|---|---|---|
| Medium | `similar_documents.cypher` listed in the design was missing | Added, with `search --like <doc id>` | `1b2460b` |
| Risk | Grouping fetched every leader's embedding per sentence and cut in Python | Candidates filtered in Cypher above the score floor | `fb0740b` |
| Risk | PageRank queries visited every node, including Text and Sentence nodes | PageRank matches only Document and Source nodes; results unchanged | `fb0740b` |
| Low | Every collect rewrote the text of all earlier documents | Text written only for new or changed documents | `1b2460b` |
| Low | Full-text hits tied at the limit followed index order | Merged hits ordered by score then id before the limit | `1b2460b` |
| Low | Tests read Text and Sentence rows through the store's private connection | Saved queries `text_of` and `sentences_of` | `4dee288` |
| Low | Unused parameter in the tone stage; wrong requirement numbers in two docstrings | Removed and corrected | `4dee288` |

## Open

- A new leader is marked with its own write, because the next search must see it.
- `13_sentence_fulltext` is maintained though no query uses it yet.

**Final suites:** default 935 passed, integration 6 passed.