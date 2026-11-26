// does: creates the full-text index text_fulltext on Text.text
// params: none
// mode: write
CREATE FULLTEXT INDEX text_fulltext IF NOT EXISTS FOR (t:Text) ON EACH [t.text]
