// does: creates the full-text index claim_text on Claim.label
// params: none
// mode: write
CREATE FULLTEXT INDEX claim_text IF NOT EXISTS FOR (c:Claim) ON EACH [c.label]
