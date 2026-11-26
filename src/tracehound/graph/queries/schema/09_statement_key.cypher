// does: creates the uniqueness constraint on Statement.key
// params: none
// mode: write
CREATE CONSTRAINT statement_key IF NOT EXISTS FOR (st:Statement) REQUIRE st.key IS UNIQUE
