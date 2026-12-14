-- 0005 — audit log, sessions, failed-login counters, rate-limit state (ADR-0010).
-- None of these tables holds contract data. Design: docs/design/phase3a-plan.md sections 6, 7.

-- Append-only for every role that can reach it (INSERT only; no UPDATE, no DELETE grant).
-- Rows carry identifiers, codes, and counts — never contract text, personal data, or tokens.
CREATE TABLE app.audit_log (
    id            bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    occurred_at   timestamptz NOT NULL DEFAULT now(),
    actor_user_id uuid        REFERENCES app.users (id) ON DELETE RESTRICT,
    action        text        NOT NULL CHECK (action ~ '^[a-z_]+\.[a-z_]+$'),
    outcome       text        NOT NULL CHECK (outcome IN ('ok', 'denied', 'rejected', 'failed')),
    reason_code   text        CHECK (reason_code ~ '^[a-z_]{1,40}$'),
    target_type   text        CHECK (target_type ~ '^[a-z_]{1,40}$'),
    target_id     text        CHECK (char_length(target_id) <= 64),
    detail        jsonb
);
-- Investigation by time, and by actor then time (also the foreign key).
CREATE INDEX audit_log_occurred_at_idx ON app.audit_log (occurred_at);
CREATE INDEX audit_log_actor_occurred_idx ON app.audit_log (actor_user_id, occurred_at);
ALTER TABLE app.audit_log ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.audit_log FORCE ROW LEVEL SECURITY;

-- Only the SHA-256 of the session token is stored; the token exists in the browser cookie only.
-- The runtime role has no privilege here: sessions are reached through authz functions.
CREATE TABLE app.sessions (
    token_hash          bytea       PRIMARY KEY CHECK (octet_length(token_hash) = 32),
    user_id             uuid        NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
    created_at          timestamptz NOT NULL DEFAULT now(),
    last_used_at        timestamptz NOT NULL DEFAULT now(),
    absolute_expires_at timestamptz NOT NULL,
    idle_seconds        integer     NOT NULL CHECK (idle_seconds BETWEEN 1 AND 86400),
    -- Always <= absolute_expires_at, so "expired" is one comparison on one indexed column.
    idle_expires_at     timestamptz NOT NULL,
    CONSTRAINT sessions_idle_within_absolute CHECK (idle_expires_at <= absolute_expires_at)
);
-- Foreign key; the purge of expired rows.
CREATE INDEX sessions_user_id_idx ON app.sessions (user_id);
CREATE INDEX sessions_idle_expires_at_idx ON app.sessions (idle_expires_at);
ALTER TABLE app.sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.sessions FORCE ROW LEVEL SECURITY;

-- Failed logins, counted before a user is known. The subject is stored only as HMAC-SHA-256
-- under a key held by the API; the database never sees the subject or the key.
CREATE TABLE app.auth_failures (
    id           bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    subject_hmac bytea       NOT NULL CHECK (octet_length(subject_hmac) = 32),
    occurred_at  timestamptz NOT NULL DEFAULT now()
);
-- The lockout count (failures of one subject in the window); the purge.
CREATE INDEX auth_failures_subject_occurred_idx ON app.auth_failures (subject_hmac, occurred_at);
CREATE INDEX auth_failures_occurred_at_idx ON app.auth_failures (occurred_at);
ALTER TABLE app.auth_failures ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.auth_failures FORCE ROW LEVEL SECURITY;

-- One counter per user and limit: user, counters, timestamps. No request content.
CREATE TABLE app.rate_limit_state (
    user_id       uuid        NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
    limit_name    text        NOT NULL CHECK (limit_name IN ('api')),
    window_start  timestamptz NOT NULL,
    request_count integer     NOT NULL CHECK (request_count >= 0),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    -- Leads with user_id: the own-rows RLS predicate and the per-request counter update.
    PRIMARY KEY (user_id, limit_name)
);
-- The 24-hour purge.
CREATE INDEX rate_limit_state_updated_at_idx ON app.rate_limit_state (updated_at);
ALTER TABLE app.rate_limit_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.rate_limit_state FORCE ROW LEVEL SECURITY;
