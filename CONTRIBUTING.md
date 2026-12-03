# Contributing

## Adding an adapter

An adapter supplies every domain-specific decision for one domain: how documents are found and read, who published them, which copies count once, and how citations are found. The core runs unchanged for every adapter. Core modules import only `tracehound.adapters.base` and look adapters up by name; they never import an adapter's own module.

The interface is defined in `src/tracehound/adapters/base.py` as the `SourceAdapter` protocol. Its module docstring describes the same contract as this section.

### Attributes

Every adapter declares five attributes:

| Attribute | Type | Meaning |
|---|---|---|
| `domain` | `str` | A non-empty domain name, for example `"news"` or `"papers"`. Analyses declare the domains they apply to by this name. |
| `document_types` | `tuple[DocumentType, ...]` | Each type has a `name`, a `counted` flag (whether it counts in coverage figures) and a `description`. Must include a type named `primary`, for primary documents that coverage cites but that are not counted. |
| `analyses` | `frozenset[str]` | The analysis names from the analysis registry (`tracehound.analyse.registry`) that the adapter allows. An analysis runs only when the adapter allows it and it applies to the adapter's domain. |
| `citation_kinds` | `frozenset[str]` | The `CITES` kinds the adapter writes, a subset of `link`, `credit`, `first_credit` and `reference`. |
| `nouns` | `Nouns` | Singular and plural nouns the report uses for documents and sources, for example `Nouns(("story", "stories"), ("outlet", "outlets"))`. |

### Operations

Every adapter provides eight operations:

| Operation | Returns |
|---|---|
| `check_profile(raw, path)` | A list of problems with the adapter-specific part of one source profile; empty when valid. |
| `check_settings(raw)` | A list of problems with the `[adapter]` table of `run.toml`; empty when valid. |
| `discover(profile, window, subject, settings, relevance, adapter_settings, fetcher, known)` | The candidates for one source profile and date window, found from the source's own listings or index only. `known` lets `update` skip documents already in the graph. |
| `read(candidate, profile, window, fetcher)` | One candidate read into an extracted document, or an `Unreadable` result with the reason. |
| `source_for(doc, profile)` | The source that published the document (the outlet for news; the author or lab for papers). |
| `dedup_rules()` | Rules for the copy collapser, applied after the core's canonical-URL rule and before near-duplicate text. |
| `find_citations(doc, ctx)` | The citations from one document, given a `CitationContext`. |
| `cited_documents(citations, fetcher)` | Metadata, as `CitedDocument` values, for cited documents that are not collected. May be an empty list. |

One operation is optional, and the core calls it only when the adapter defines it: `citation_details(documents, fetcher, settings, profiles=None)` returns `CitationDetail` values (purpose, influence flag, up to three citation contexts) for reference citations, and the `cite` stage writes them onto the matching `CITES` relationships.

Problems returned by `check_profile` use the form `"field: message"`, for example `"discovery.sitemaps: must be a list of URLs"`. The profile checker turns the `field` prefix into the field that `tracehound sources --check` reports; a problem without the prefix is reported against the file as a whole.

Every network read goes through the shared fetcher passed to `discover`, `read` and `cited_documents`. An adapter never opens connections itself.

The news adapter's profile field `[extraction].drop_selectors` supports simple selectors only: a tag (`aside`), a class (`.related`), an id (`#comments`) or a tag with a class (`div.promo`).

### Registering an adapter

Adapters are registered under the `tracehound.adapters` entry-point group. The entry-point name is the adapter name used in `run.adapter` and in the `adapter` field of source profiles. The value points to a callable that takes no arguments and returns the adapter, usually the adapter class. In the adapter package's `pyproject.toml`:

```toml
[project.entry-points."tracehound.adapters"]
blogs = "tracehound_blogs.adapter:BlogsAdapter"
```

tracehound's own adapters are registered the same way in its `pyproject.toml`. The registry, in `tracehound.adapters.base`, is filled only from this group.

### Registration checks

When the registry loads an adapter, it runs `check_adapter` from `tracehound.adapters.base`. The checks are:

- `domain`, `document_types`, `analyses`, `citation_kinds`, `nouns`: the five attributes are present and well formed.
- `operations`: the eight operations are present and callable.
- `primary_type`: the document types include one named `primary`.
- `known_analyses`: every allowed analysis exists in the analysis registry.
- `analysis_domains`: every allowed analysis declares the adapter's domain or applies to every domain.
- `known_citation_kinds`: every declared citation kind is one the graph stores on `CITES` relationships.

An adapter that cannot be loaded, or that fails any check, is left out of the registry, and each failed check is reported by name. Every other adapter is kept. Two entry points with the same name are both left out.

`tracehound adapters` lists the registered adapters sorted by name, with their domain, document types, citation kinds and analyses, and reports each adapter that was left out with its reasons. With `--json` it prints the same fields as JSON.
