// returns: one row per Source that published counted Documents: key, name, region, kind, documents (the base), rated (documents with a tone, the base of median_tone), median_tone, carrying_edges (CARRIES edges of its documents, the base of the framing counts), asserted, hedged, denied, label, documents_with_loaded, documents_with_unnamed, citations_made (CITES edges from its counted documents), citations_received (CITES edges from counted documents to the source or its documents), pagerank (own score plus its counted documents' scores, null when none is ranked) and the completeness counts read_full, read_partial, unreadable and listed; ordered by key, at most $limit rows
// params: $limit
// mode: read
MATCH (s:Source)-[:PUBLISHED]->(d:Document {counted: true})
WITH s,
     count(d) AS documents,
     count(d.tone) AS rated,
     percentileDisc(d.tone, 0.5) AS median_tone,
     sum(CASE WHEN coalesce(d.loaded_words_total, 0) > 0 THEN 1 ELSE 0 END) AS documents_with_loaded,
     sum(CASE WHEN coalesce(d.unnamed_sources, 0) > 0 THEN 1 ELSE 0 END) AS documents_with_unnamed,
     count(d.pagerank) AS ranked_documents,
     sum(coalesce(d.pagerank, 0.0)) AS documents_pagerank
CALL (s) {
  OPTIONAL MATCH (s)-[:PUBLISHED]->(:Document {counted: true})-[k:CARRIES]->(:Claim)
  RETURN count(k) AS carrying_edges,
         sum(CASE WHEN k.how = 'asserted' THEN 1 ELSE 0 END) AS asserted,
         sum(CASE WHEN k.how = 'hedged' THEN 1 ELSE 0 END) AS hedged,
         sum(CASE WHEN k.how = 'denied' THEN 1 ELSE 0 END) AS denied,
         sum(CASE WHEN k.how = 'label' THEN 1 ELSE 0 END) AS label
}
CALL (s) {
  OPTIONAL MATCH (s)-[:PUBLISHED]->(:Document {counted: true})-[c:CITES]->()
  RETURN count(c) AS citations_made
}
CALL (s) {
  OPTIONAL MATCH (:Document {counted: true})-[c:CITES]->(s)
  RETURN count(c) AS received_by_source
}
CALL (s) {
  OPTIONAL MATCH (:Document {counted: true})-[c:CITES]->(:Document)<-[:PUBLISHED]-(s)
  RETURN count(c) AS received_by_documents
}
RETURN s.key AS key, s.name AS name, s.region AS region, s.kind AS kind,
       documents, rated, median_tone,
       carrying_edges, asserted, hedged, denied, label,
       documents_with_loaded, documents_with_unnamed,
       citations_made, received_by_source + received_by_documents AS citations_received,
       CASE WHEN s.pagerank IS NULL AND ranked_documents = 0 THEN null
            ELSE coalesce(s.pagerank, 0.0) + documents_pagerank END AS pagerank,
       coalesce(s.read_full, 0) AS read_full, coalesce(s.read_partial, 0) AS read_partial,
       coalesce(s.unreadable, 0) AS unreadable, coalesce(s.listed, 0) AS listed
ORDER BY key
LIMIT $limit
