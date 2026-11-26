// does: creates the cosine vector index document_embedding on Document.embedding, 256 dimensions (the default embedder)
// params: none
// mode: write
CREATE VECTOR INDEX document_embedding IF NOT EXISTS FOR (d:Document) ON (d.embedding)
OPTIONS {indexConfig: {`vector.dimensions`: 256, `vector.similarity_function`: 'cosine'}}
