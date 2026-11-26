// does: creates the uniqueness constraint on Sentence.key
// params: none
// mode: write
CREATE CONSTRAINT sentence_key IF NOT EXISTS FOR (s:Sentence) REQUIRE s.key IS UNIQUE
