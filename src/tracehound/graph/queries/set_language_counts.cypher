// does: sets on Document r.id its loaded_words (JSON text of loaded word to count, over the headline and subject sentences), loaded_words_total and unnamed_sources (unnamed-source phrase matches over the whole text); rows whose document is missing are skipped
// params: $rows
// mode: write
UNWIND $rows AS r
MATCH (d:Document {id: r.id})
SET d.loaded_words       = r.loaded_words,
    d.loaded_words_total = r.loaded_words_total,
    d.unnamed_sources    = r.unnamed_sources
