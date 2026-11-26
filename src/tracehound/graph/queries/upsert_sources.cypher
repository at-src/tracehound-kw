// does: merges Source nodes from $rows by key and sets name, region, kind, in_corpus, access_status and access_note, so the same rows give the same graph
// params: $rows
// mode: write
UNWIND $rows AS r
MERGE (s:Source {key: r.key})
SET s.name = r.name, s.region = r.region, s.kind = r.kind, s.in_corpus = r.in_corpus,
    s.access_status = r.access_status, s.access_note = r.access_note
