// does: marks the PageRank members with pr_member: every counted Document, and every node a counted Document cites
// params: none
// mode: write
MATCH (d:Document {counted: true})
SET d.pr_member = true
WITH count(d) AS ignored
MATCH (:Document {counted: true})-[:CITES]->(t:Document|Source)
WITH DISTINCT t
SET t.pr_member = true
