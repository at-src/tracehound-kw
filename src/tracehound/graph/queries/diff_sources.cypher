// returns: one row per Source for diff: key, name and in_corpus, ordered by key
// params: none
// mode: read
MATCH (s:Source)
RETURN s.key AS key, s.name AS name, s.in_corpus AS in_corpus
ORDER BY key
