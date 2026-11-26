// does: creates the uniqueness constraint on Run.id
// params: none
// mode: write
CREATE CONSTRAINT run_id IF NOT EXISTS FOR (r:Run) REQUIRE r.id IS UNIQUE
