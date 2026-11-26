# Part 6 review: Report

Reviewed by the project's `reviewer` agent against `.kiro/specs/tracehound/` (tasks 6.1 to 6.22) and `.kiro/steering/`, and by the `neutrality-checker` agent for the report's wording.

**Suites at review time:** default 1068 passed, 1 skipped (a symlink case Windows cannot create); integration 9 passed.

Site safety checks found no problem: data is inserted with `textContent`, `data.js` escapes script-ending sequences, external links are http/https only with `rel="noopener noreferrer"`, reader pages are escaped with no script or remote resource, and `serve` binds to 127.0.0.1 and stays inside the report folder.

## Findings and resolution

| Severity | Finding | Resolution | Commit |
|---|---|---|---|
| High | Read-only export recorded its analyses in the manifest only, which the spec did not describe | Spec updated: read-only stages record in the manifest and the export reads both; `graph_sha256` always matches the `.rl` file | spec commit |
| High | `run` skipped finished stages, contrary to the spec, and could leave later stages stale | `run` skips a finished stage only when nothing earlier finished after it; partial stages rerun; spec updated | `5086aad`, spec commit |
| Medium | Licence and notices for the vendored Relate WASM build came from the same release, not the package | Spec updated to allow the release's LICENSE and notices; `SOURCE.md` records each file's source and SHA-256 | spec commit |
| Low | Unreachable code in export; unused constant; graph.js link checks looser than app.js | Removed; link rules aligned | `5f05400` |
| Risk | `report` could rebuild an old export | Refused with USAGE when `graph_sha256` differs | `5086aad` |
| Risk | NaN in report data stopped the build | Written as null, shown as not measured | `5086aad` |
| Wording | Some tables showed source keys, claim and statement keys instead of names and labels | Names and quoted labels | `d69a364` |
| Wording | Hard-coded "source" where the run's noun belongs; several names for the Internet Archive | Run nouns; one archived wording | `d69a364` |
| Wording | Recall, reach and PageRank figures without a base | Bases added | `d69a364` |
| Wording | Two section titles did not match what they show | Retitled in code and spec | `d69a364`, spec commit |

## Relate WASM

`@relate/relate-wasm` 1.3.0 (Apache-2.0), with LICENSE from the repository at tag v1.3.0 and THIRDPARTY-NOTICES.md from the v1.3.0 release, vendored in `report/site/vendor/relate/` with `SOURCE.md`.

**Final suites:** default 1071 passed, 1 skipped; integration 9 passed. The site's JavaScript has not yet been run in a browser.