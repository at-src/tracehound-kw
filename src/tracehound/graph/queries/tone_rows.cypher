// returns: one row per Document scored by at least one tone rater, ordered by id: id, tone, tone_scores (three integers in rater order, -99 for a missing score, since a list holding nulls is not a clean stored value; export reads -99 as no score), raters and spread
// params: none
// mode: read
MATCH (d:Document)
WHERE d.tone_raters > 0
RETURN d.id AS id, d.tone AS tone, d.tone_scores AS tone_scores, d.tone_raters AS raters, d.tone_spread AS spread
ORDER BY id
