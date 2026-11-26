// does: sets on Document r.id its tone (median of the raters' scores, removed when no rater scored it), tone_raters, tone_spread (max minus min, removed when no rater scored it) and tone_scores (three integers in rater order, -99 for a rater without a score); rows whose document is missing are skipped
// params: $rows
// mode: write
UNWIND $rows AS r
MATCH (d:Document {id: r.id})
SET d.tone        = r.tone,
    d.tone_raters = r.tone_raters,
    d.tone_spread = r.tone_spread,
    d.tone_scores = r.tone_scores
