-- The hosted server's database (D1). The show tables are src/show_store.py's
-- SCHEMA, which tests/test_cloudflare_schema.py keeps in step with this file.
CREATE TABLE IF NOT EXISTS shows (
    id TEXT PRIMARY KEY,
    name TEXT,
    external_ref TEXT,
    doc TEXT NOT NULL,
    rev INTEGER NOT NULL DEFAULT 0,
    updated_by TEXT,
    updated_at REAL NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS shows_external_ref ON shows(external_ref)
    WHERE external_ref IS NOT NULL;
CREATE TABLE IF NOT EXISTS show_versions (
    show_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    doc TEXT NOT NULL,
    saved_by TEXT,
    saved_at REAL NOT NULL,
    note TEXT,
    PRIMARY KEY (show_id, version)
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    show_id TEXT NOT NULL,
    kinds TEXT NOT NULL,
    state TEXT NOT NULL,
    requested_by TEXT,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    error TEXT,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS jobs_show ON jobs(show_id, created_at);
CREATE TABLE IF NOT EXISTS outputs (
    id TEXT PRIMARY KEY,
    show_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    filename TEXT NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL,
    blob_key TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS outputs_show ON outputs(show_id, created_at);
CREATE INDEX IF NOT EXISTS outputs_job ON outputs(job_id);
-- Sign-in (cloudflare/src/oauth.ts). Codes and refresh tokens are kept
-- only as SHA-256 hashes.
CREATE TABLE IF NOT EXISTS oauth_codes (
    code_hash TEXT PRIMARY KEY,
    client_id TEXT NOT NULL,
    redirect_uri TEXT NOT NULL,
    code_challenge TEXT NOT NULL,
    email TEXT NOT NULL,
    resource TEXT NOT NULL,
    scope TEXT,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_refresh (
    token_hash TEXT PRIMARY KEY,
    client_id TEXT NOT NULL,
    email TEXT NOT NULL,
    resource TEXT NOT NULL,
    scope TEXT,
    expires_at INTEGER NOT NULL
);
-- Identity assertions already used, by issuer and jti, until they expire.
CREATE TABLE IF NOT EXISTS oauth_jti (
    iss TEXT NOT NULL,
    jti TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    PRIMARY KEY (iss, jti)
);
