// does: creates the uniqueness constraint on Document.id
// params: none
// mode: write
CREATE CONSTRAINT document_id IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE
