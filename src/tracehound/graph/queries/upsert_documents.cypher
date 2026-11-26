// does: merges Document nodes from $rows; sets every listed property, so the same rows give the same graph
// params: $rows
// mode: write
UNWIND $rows AS r
MERGE (d:Document {id: r.id})
SET d.url = r.url, d.canonical_url = r.canonical_url, d.external_ids = r.external_ids,
    d.profile = r.profile, d.date = r.date,
    d.published_at = r.published_at, d.date_estimated = r.date_estimated,
    d.headline = r.headline, d.headline_rebuilt = r.headline_rebuilt, d.summary = r.summary,
    d.authors = r.authors, d.venue = r.venue,
    d.type = r.type, d.status = r.status, d.counted = r.counted, d.found_by = r.found_by,
    d.access = r.access,
    d.text_status = r.text_status, d.reason = r.reason,
    d.generation = coalesce(d.generation, r.generation),
    d.copies = r.copies, d.copy_sources = r.copy_sources, d.copy_urls = r.copy_urls,
    d.earliest_copy_at = r.earliest_copy_at,
    d.subject_mentions = r.subject_mentions, d.word_count = r.word_count,
    d.embedding = vector(r.embedding, 256, FLOAT32)
