// does: creates the lookup index on Document.canonical_url
// params: none
// mode: write
CREATE INDEX document_url IF NOT EXISTS FOR (d:Document) ON (d.canonical_url)
