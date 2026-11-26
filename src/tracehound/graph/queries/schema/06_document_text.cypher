// does: creates the full-text index document_text on Document.headline and Document.summary
// params: none
// mode: write
CREATE FULLTEXT INDEX document_text IF NOT EXISTS FOR (d:Document) ON EACH [d.headline, d.summary]
