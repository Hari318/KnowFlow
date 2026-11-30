-- Hybrid search: keyword (full-text) index on document chunks.
-- Run once per database (local pgAdmin, then Neon). Safe to run before deploying the code.

ALTER TABLE document_chunks
  ADD COLUMN content_tsv tsvector
  GENERATED ALWAYS AS (to_tsvector('english', content)) STORED;

CREATE INDEX idx_document_chunks_content_tsv
  ON document_chunks USING GIN (content_tsv);