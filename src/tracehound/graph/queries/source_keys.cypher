// returns: one row per Source: key and in_corpus, ordered by key
// params: none
// mode: read
MATCH (s:Source)
RETURN s.key AS key, s.in_corpus AS in_corpus
ORDER BY key
