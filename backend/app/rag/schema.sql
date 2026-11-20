-- Knowledge base tables. Applied (idempotently) by the ingester.
-- {dims} is replaced with the configured embedding size.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS kb_documents (
    doc_id       text PRIMARY KEY,           -- "advisory:<file stem>" or "example:<id>"
    kind         text NOT NULL CHECK (kind IN ('advisory', 'example')),
    content_hash text NOT NULL,              -- changes when content or embedding model changes
    title        text NOT NULL,
    source_url   text,
    published    date,
    updated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS kb_chunks (
    id          bigserial PRIMARY KEY,
    doc_id      text NOT NULL REFERENCES kb_documents (doc_id) ON DELETE CASCADE,
    chunk_index int  NOT NULL,
    kind        text NOT NULL,
    title       text NOT NULL,
    section     text,
    content     text NOT NULL,
    source_url  text,
    publisher   text,
    published   date,
    lang        text NOT NULL,
    scam_types  text[] NOT NULL DEFAULT '{}',
    label       text,                        -- examples only: scam | genuine
    embedding   vector({dims}) NOT NULL,
    -- 'simple' config: no English stemming, so Hindi and Hinglish tokens are kept as-is.
    tsv tsvector GENERATED ALWAYS AS (
        to_tsvector('simple', title || ' ' || coalesce(section, '') || ' ' || content)
    ) STORED,
    UNIQUE (doc_id, chunk_index)
);

CREATE INDEX IF NOT EXISTS kb_chunks_embedding_idx
    ON kb_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS kb_chunks_tsv_idx ON kb_chunks USING gin (tsv);
