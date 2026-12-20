-- 0028 — the chat's per-user limits (P-17, ADR-0010, docs/design/phase7-plan.md section 5).
--
-- One counter row per user and kind, shared by every API instance (ADR-0010: no Redis):
--   requests   chat requests in the current one-minute window;
--   tokens     model tokens (prompt + answer, from the provider's usage) in the current day;
--   in_flight  chat answers being generated now; a row not touched for 120 s is treated as
--              zero (an instance that died mid-answer cannot lock the user out).
-- No request content: user, kind, counters, timestamps. At most three rows per user, so no purge.
-- A table of its own (not app.rate_limit_state) because widening that table's CHECK would be a
-- destructive migration (0021); this one only adds.

CREATE TABLE app.chat_limit_state (
    user_id      uuid        NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
    kind         text        NOT NULL CHECK (kind IN ('requests', 'tokens', 'in_flight')),
    window_start timestamptz NOT NULL,
    amount       integer     NOT NULL CHECK (amount >= 0),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    -- Leads with user_id: the foreign key, the own-rows RLS predicate and every counter update.
    PRIMARY KEY (user_id, kind)
);
ALTER TABLE app.chat_limit_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.chat_limit_state FORCE ROW LEVEL SECURITY;

-- The runtime reads and writes its own rows only, like app.rate_limit_state.
GRANT SELECT, INSERT, UPDATE ON app.chat_limit_state TO lease_app_rw;
CREATE POLICY chat_limit_state_app_select ON app.chat_limit_state
    FOR SELECT TO lease_app_rw
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY chat_limit_state_app_insert ON app.chat_limit_state
    FOR INSERT TO lease_app_rw
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY chat_limit_state_app_update ON app.chat_limit_state
    FOR UPDATE TO lease_app_rw
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
