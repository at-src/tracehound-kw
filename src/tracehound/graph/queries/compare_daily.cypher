// returns: one row per date of dated counted Documents, for run comparison: date, documents (the base) and estimated (those with an estimated date); ordered by date
// params: none
// mode: read
MATCH (d:Document {counted: true})
WHERE d.date IS NOT NULL
RETURN d.date AS date, count(d) AS documents,
       sum(CASE WHEN coalesce(d.date_estimated, false) THEN 1 ELSE 0 END) AS estimated
ORDER BY date
