// returns: one row over the reference CITES relationships from counted Documents: with_purpose (those with at least one purpose), unknown (those without one), reliance (those whose purpose includes methodology or result), base (all of them, the base of the other three) and labelled (those with purpose_from set, that is, looked up for a purpose)
// params: none
// mode: read
OPTIONAL MATCH (:Document {counted: true})-[c:CITES]->()
WHERE c.kind = 'reference'
WITH c, size(coalesce(c.purpose, [])) > 0 AS known,
     any(x IN coalesce(c.purpose, []) WHERE x IN ['methodology', 'result']) AS relied
RETURN sum(CASE WHEN c IS NOT NULL AND known THEN 1 ELSE 0 END) AS with_purpose,
       sum(CASE WHEN c IS NOT NULL AND NOT known THEN 1 ELSE 0 END) AS unknown,
       sum(CASE WHEN c IS NOT NULL AND relied THEN 1 ELSE 0 END) AS reliance,
       count(c) AS base,
       sum(CASE WHEN c.purpose_from IS NOT NULL THEN 1 ELSE 0 END) AS labelled
