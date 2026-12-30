-- Synthetic pgvector demo schema (#2488). No real PII — example.com / invalid CPF only.
-- Apply against a lab Postgres with CREATE EXTENSION privilege.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS kb (
    id serial PRIMARY KEY,
    body text NOT NULL,
    embedding vector(3) NOT NULL
);

CREATE TABLE IF NOT EXISTS memory (
    id serial PRIMARY KEY,
    content text NOT NULL,
    vec vector(3) NOT NULL
);

TRUNCATE kb, memory RESTART IDENTITY;

INSERT INTO kb (body, embedding) VALUES
    ('Synthetic KB chunk: contact@example.com', '[0.95,0.05,0.0]'),
    ('Generic product documentation placeholder', '[0.0,0.95,0.05]');

INSERT INTO memory (content, vec) VALUES
    ('Session memory line with phone 555-010-0199', '[0.9,0.1,0.0]'),
    ('Unrelated memory stub', '[0.1,0.8,0.1]');