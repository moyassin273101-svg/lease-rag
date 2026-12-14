-- 0012 — failed logins also counted per client address (finding F-51).
-- Design: docs/design/phase3b-plan.md sections 4.1 and 8.5. The address itself is never
-- stored: only its HMAC-SHA-256 under the API's key, domain-separated from the subject HMAC.
-- Precondition: app.auth_failures is empty (new NOT NULL column); rows live at most 30 minutes.

ALTER TABLE app.auth_failures
    ADD COLUMN source_hmac bytea NOT NULL CHECK (octet_length(source_hmac) = 32);
-- The per-source lockout count (failures of one source in the window).
CREATE INDEX auth_failures_source_occurred_idx ON app.auth_failures (source_hmac, occurred_at);
