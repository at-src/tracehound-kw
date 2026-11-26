// does: creates the uniqueness constraint on Text.doc_id, one Text node per document
// params: none
// mode: write
CREATE CONSTRAINT text_doc_id IF NOT EXISTS FOR (t:Text) REQUIRE t.doc_id IS UNIQUE
