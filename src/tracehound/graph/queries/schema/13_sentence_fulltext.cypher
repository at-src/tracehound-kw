// does: creates the full-text index sentence_fulltext on Sentence.text
// params: none
// mode: write
CREATE FULLTEXT INDEX sentence_fulltext IF NOT EXISTS FOR (s:Sentence) ON EACH [s.text]
