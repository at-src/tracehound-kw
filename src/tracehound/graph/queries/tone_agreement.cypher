// returns: one row: rated (Documents scored by at least one tone rater), rated_by_three (those scored by all three raters, the base of both shares), exact (share of them with spread 0) and within_one (share with spread at most 1); both shares are null when rated_by_three is 0
// params: none
// mode: read
OPTIONAL MATCH (d:Document)
WHERE d.tone_raters > 0
WITH count(d) AS rated,
     sum(CASE WHEN d.tone_raters = 3 THEN 1 ELSE 0 END) AS three,
     sum(CASE WHEN d.tone_raters = 3 AND d.tone_spread = 0 THEN 1 ELSE 0 END) AS exact_n,
     sum(CASE WHEN d.tone_raters = 3 AND d.tone_spread <= 1 THEN 1 ELSE 0 END) AS within_n
RETURN rated, three AS rated_by_three,
       CASE WHEN three = 0 THEN null ELSE toFloat(exact_n) / three END AS exact,
       CASE WHEN three = 0 THEN null ELSE toFloat(within_n) / three END AS within_one
