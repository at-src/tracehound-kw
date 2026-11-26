// does: sets first_date (earliest date of the counted Documents carrying it, null when none is dated) and documents (distinct counted Documents carrying it) on every Claim
// params: none
// mode: write
MATCH (c:Claim)
OPTIONAL MATCH (c)<-[:CARRIES]-(d:Document {counted: true})
WITH c, min(d.date) AS first_date, count(DISTINCT d) AS documents
SET c.first_date = first_date,
    c.documents = documents
