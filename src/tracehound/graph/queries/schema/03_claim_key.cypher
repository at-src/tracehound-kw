// does: creates the uniqueness constraint on Claim.key
// params: none
// mode: write
CREATE CONSTRAINT claim_key IF NOT EXISTS FOR (c:Claim) REQUIRE c.key IS UNIQUE
