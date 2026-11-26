// does: sets on each CARRIES relationship from Document r.doc_id to Claim r.claim_key its how (the framing of the earliest carrying sentence: asserted, hedged, denied or label) and the counts of carrying sentences per framing (asserted, hedged, denied, label); rows whose relationship is missing are skipped
// params: $rows
// mode: write
UNWIND $rows AS r
MATCH (:Document {id: r.doc_id})-[k:CARRIES]->(:Claim {key: r.claim_key})
SET k.how      = r.how,
    k.asserted = r.asserted,
    k.hedged   = r.hedged,
    k.denied   = r.denied,
    k.label    = r.label
