// does: merges Document nodes from $rows under the merge rules (Component 1.5); the same rows give the same graph
// params: $rows
// mode: write
UNWIND $rows AS r
// The subquery runs once per row, so a later row for the same id sees what an earlier row wrote,
// in the same batch as in a later one.
CALL (r) {
MERGE (d:Document {id: r.id})
WITH d, r,
     (coalesce(d.status, '') IN ['ok', 'unreadable'] AND r.status = 'reference') AS keep
// keep: a reference row meeting a collected document fills only unset properties.
// Otherwise the row's value wins, and a null in the row leaves the stored value.
SET d.status      = CASE WHEN keep THEN d.status      ELSE r.status      END,
    d.counted     = CASE WHEN keep THEN d.counted     ELSE r.counted     END,
    d.type        = CASE WHEN keep THEN d.type        ELSE r.type        END,
    d.text_status = CASE WHEN keep THEN d.text_status ELSE r.text_status END,
    d.reason      = CASE WHEN keep THEN d.reason      ELSE r.reason      END,
    d.url              = coalesce(CASE WHEN keep THEN d.url END, r.url, d.url),
    d.canonical_url    = coalesce(CASE WHEN keep THEN d.canonical_url END, r.canonical_url, d.canonical_url),
    d.external_ids     = coalesce(CASE WHEN keep THEN d.external_ids END, r.external_ids, d.external_ids),
    d.profile          = coalesce(CASE WHEN keep THEN d.profile END, r.profile, d.profile),
    d.date             = coalesce(CASE WHEN keep THEN d.date END, r.date, d.date),
    d.published_at     = coalesce(CASE WHEN keep THEN d.published_at END, r.published_at, d.published_at),
    d.date_estimated   = coalesce(CASE WHEN keep THEN d.date_estimated END, r.date_estimated, d.date_estimated),
    d.headline         = coalesce(CASE WHEN keep THEN d.headline END, r.headline, d.headline),
    d.headline_rebuilt = coalesce(CASE WHEN keep THEN d.headline_rebuilt END, r.headline_rebuilt, d.headline_rebuilt),
    d.summary          = coalesce(CASE WHEN keep THEN d.summary END, r.summary, d.summary),
    d.authors          = coalesce(CASE WHEN keep THEN d.authors END, r.authors, d.authors),
    d.venue            = coalesce(CASE WHEN keep THEN d.venue END, r.venue, d.venue),
    d.found_by         = coalesce(CASE WHEN keep THEN d.found_by END, r.found_by, d.found_by),
    d.access           = coalesce(CASE WHEN keep THEN d.access END, r.access, d.access),
    d.generation       = coalesce(d.generation, r.generation),
    d.copies           = coalesce(CASE WHEN keep THEN d.copies END, r.copies, d.copies),
    d.copy_sources     = coalesce(CASE WHEN keep THEN d.copy_sources END, r.copy_sources, d.copy_sources),
    d.copy_urls        = coalesce(CASE WHEN keep THEN d.copy_urls END, r.copy_urls, d.copy_urls),
    d.earliest_copy_at = coalesce(CASE WHEN keep THEN d.earliest_copy_at END, r.earliest_copy_at, d.earliest_copy_at),
    d.subject_mentions = coalesce(CASE WHEN keep THEN d.subject_mentions END, r.subject_mentions, d.subject_mentions),
    d.word_count       = coalesce(CASE WHEN keep THEN d.word_count END, r.word_count, d.word_count),
    d.embedding        = CASE WHEN r.embedding IS NULL OR (keep AND d.embedding IS NOT NULL) THEN d.embedding
                              ELSE vector(r.embedding, 256, FLOAT32) END
}
