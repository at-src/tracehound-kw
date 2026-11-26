// returns: one row per Document scored by at least one tone rater, ordered by id: id, tone, tone_scores (three integers in rater order, -99 for a missing score), raters and spread
// params: none
// mode: read
MATCH (d:Document)
WHERE d.tone_raters > 0
RETURN d.id AS id, d.tone AS tone, d.tone_scores AS tone_scores, d.tone_raters AS raters, d.tone_spread AS spread
ORDER BY id
