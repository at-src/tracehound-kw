// does: creates the uniqueness constraint on Source.key
// params: none
// mode: write
CREATE CONSTRAINT source_key IF NOT EXISTS FOR (s:Source) REQUIRE s.key IS UNIQUE
