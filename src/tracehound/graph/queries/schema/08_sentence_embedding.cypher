// does: creates the cosine vector index sentence_embedding on Sentence.embedding, 256 dimensions (the default embedder)
// params: none
// mode: write
CREATE VECTOR INDEX sentence_embedding IF NOT EXISTS FOR (s:Sentence) ON (s.embedding)
OPTIONS {indexConfig: {`vector.dimensions`: 256, `vector.similarity_function`: 'cosine'}}
