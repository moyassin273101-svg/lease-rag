-- 0038 — Chat archive (P-24; docs/design/p24-chat-archive-design.md, OPEN-29 as decided on
-- 2026-12-23, reviewed 2026-12-30).
--
-- A user's saved conversations: the conversation, its messages, one row per contract an answer
-- shows, and the cities an answer was computed over. Owner only: the one predicate of every
-- policy of the runtime role is "the row is mine"; there is no administrator, read-all or
-- operator branch. An archived answer is contract-derived data (CLAUDE.md rule 8): the API
-- re-checks on every read that the owner can still read every contract the answer shows and
-- still holds the whole scope it was computed over.
--
-- Kept 90 days from the last message (maint.purge_expired, restated with one more delete) and
-- deleted when the owner is deactivated (a trigger on app.users, so that every way of
-- deactivating a user reaches it). The two definer roles see only the columns they filter by
-- and only the rows they may delete: never content, title or results.
--
-- Additive: four tables, one function restated, one trigger. Nothing is dropped.

CREATE TABLE app.chat_conversations (
    id              uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_user_id   uuid        NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
    title           text        NOT NULL CHECK (char_length(title) BETWEEN 1 AND 80),
    message_count   integer     NOT NULL DEFAULT 0 CHECK (message_count BETWEEN 0 AND 100),
    created_at      timestamptz NOT NULL DEFAULT now(),
    last_message_at timestamptz NOT NULL DEFAULT now(),
    expires_at      timestamptz NOT NULL DEFAULT now() + interval '90 days',
    CONSTRAINT chat_conversations_id_owner_key UNIQUE (id, owner_user_id),
    -- The period cannot be set by the application: it follows the last message.
    CONSTRAINT chat_conversations_expiry CHECK (expires_at = last_message_at + interval '90 days')
);

CREATE TABLE app.chat_messages (
    conversation_id  uuid        NOT NULL,
    owner_user_id    uuid        NOT NULL,
    position         integer     NOT NULL CHECK (position BETWEEN 1 AND 100),
    speaker          text        NOT NULL CHECK (speaker IN ('user', 'assistant')),
    content          text        NOT NULL CHECK (char_length(content) BETWEEN 1 AND 8000),
    -- The results events of the answer, as sent.
    results          jsonb       NULL,
    -- The number of source rows the answer was written with. A contract that is deleted takes
    -- its rows with it; the answer then has fewer rows than this and stays hidden.
    source_count     integer     NOT NULL DEFAULT 0 CHECK (source_count BETWEEN 0 AND 400),
    -- What the answer was computed over: nothing (no tool ran), the caller's cities, or all.
    scope            text        NOT NULL DEFAULT 'none' CHECK (scope IN ('none', 'cities', 'all')),
    scope_city_count integer     NOT NULL DEFAULT 0 CHECK (scope_city_count BETWEEN 0 AND 1000),
    created_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT chat_messages_pkey PRIMARY KEY (conversation_id, position),
    CONSTRAINT chat_messages_owner_key UNIQUE (conversation_id, position, owner_user_id),
    CONSTRAINT chat_messages_conversation_fkey FOREIGN KEY (conversation_id, owner_user_id)
        REFERENCES app.chat_conversations (id, owner_user_id) ON DELETE CASCADE,
    CONSTRAINT chat_messages_results CHECK (
        results IS NULL OR (jsonb_typeof(results) = 'array' AND pg_column_size(results) <= 262144)),
    CONSTRAINT chat_messages_user_turn CHECK (
        speaker = 'assistant' OR (results IS NULL AND source_count = 0 AND scope = 'none')),
    CONSTRAINT chat_messages_scope_count CHECK (scope = 'cities' OR scope_city_count = 0),
    -- An answer with a source or a result always has a scope.
    CONSTRAINT chat_messages_scope_needed CHECK (
        scope <> 'none' OR (source_count = 0 AND results IS NULL))
);

CREATE TABLE app.chat_message_sources (
    conversation_id uuid    NOT NULL,
    position        integer NOT NULL,
    owner_user_id   uuid    NOT NULL,
    ordinal         integer NOT NULL CHECK (ordinal BETWEEN 1 AND 400),
    kind            text    NOT NULL CHECK (kind IN ('citation', 'result_row')),
    contract_id     uuid    NOT NULL REFERENCES app.contracts (id) ON DELETE CASCADE,
    page_number     integer NULL CHECK (page_number IS NULL OR page_number >= 1),
    CONSTRAINT chat_message_sources_pkey PRIMARY KEY (conversation_id, position, ordinal),
    CONSTRAINT chat_message_sources_message_fkey
        FOREIGN KEY (conversation_id, position, owner_user_id)
        REFERENCES app.chat_messages (conversation_id, position, owner_user_id) ON DELETE CASCADE,
    CONSTRAINT chat_message_sources_page CHECK (kind = 'citation' OR page_number IS NULL)
);

CREATE TABLE app.chat_message_scope_cities (
    conversation_id uuid    NOT NULL,
    position        integer NOT NULL,
    owner_user_id   uuid    NOT NULL,
    city_id         uuid    NOT NULL REFERENCES app.cities (id) ON DELETE CASCADE,
    CONSTRAINT chat_message_scope_cities_pkey PRIMARY KEY (conversation_id, position, city_id),
    CONSTRAINT chat_message_scope_cities_message_fkey
        FOREIGN KEY (conversation_id, position, owner_user_id)
        REFERENCES app.chat_messages (conversation_id, position, owner_user_id) ON DELETE CASCADE
);

-- ------------------------------------------------------------------ indexes
-- The RLS predicate, the list in its order, the count for the limit, the delete at deactivation.
CREATE INDEX chat_conversations_owner_recent_idx
    ON app.chat_conversations (owner_user_id, last_message_at DESC, id);
-- The purge.
CREATE INDEX chat_conversations_expires_idx ON app.chat_conversations (expires_at);
-- The RLS predicate of the three child tables (their primary keys start with the conversation).
CREATE INDEX chat_messages_owner_idx ON app.chat_messages (owner_user_id);
CREATE INDEX chat_message_sources_owner_idx ON app.chat_message_sources (owner_user_id);
CREATE INDEX chat_message_scope_cities_owner_idx ON app.chat_message_scope_cities (owner_user_id);
-- The foreign keys to contracts and cities (their cascades).
CREATE INDEX chat_message_sources_contract_idx ON app.chat_message_sources (contract_id);
CREATE INDEX chat_message_scope_cities_city_idx ON app.chat_message_scope_cities (city_id);

-- ------------------------------------------------------------------ row level security
ALTER TABLE app.chat_conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.chat_conversations FORCE ROW LEVEL SECURITY;
ALTER TABLE app.chat_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.chat_messages FORCE ROW LEVEL SECURITY;
ALTER TABLE app.chat_message_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.chat_message_sources FORCE ROW LEVEL SECURITY;
ALTER TABLE app.chat_message_scope_cities ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.chat_message_scope_cities FORCE ROW LEVEL SECURITY;

-- The runtime role: the owner, and nobody else.
GRANT SELECT, INSERT, DELETE ON app.chat_conversations TO lease_app_rw;
GRANT UPDATE (message_count, last_message_at, expires_at) ON app.chat_conversations TO lease_app_rw;
GRANT SELECT, INSERT ON app.chat_messages TO lease_app_rw;
GRANT SELECT, INSERT ON app.chat_message_sources TO lease_app_rw;
GRANT SELECT, INSERT ON app.chat_message_scope_cities TO lease_app_rw;

CREATE POLICY chat_conversations_owner_select ON app.chat_conversations
    FOR SELECT TO lease_app_rw
    USING (owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY chat_conversations_owner_insert ON app.chat_conversations
    FOR INSERT TO lease_app_rw
    WITH CHECK (owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY chat_conversations_owner_update ON app.chat_conversations
    FOR UPDATE TO lease_app_rw
    USING (owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY chat_conversations_owner_delete ON app.chat_conversations
    FOR DELETE TO lease_app_rw
    USING (owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);

CREATE POLICY chat_messages_owner_select ON app.chat_messages
    FOR SELECT TO lease_app_rw
    USING (owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY chat_messages_owner_insert ON app.chat_messages
    FOR INSERT TO lease_app_rw
    WITH CHECK (owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);

CREATE POLICY chat_message_sources_owner_select ON app.chat_message_sources
    FOR SELECT TO lease_app_rw
    USING (owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY chat_message_sources_owner_insert ON app.chat_message_sources
    FOR INSERT TO lease_app_rw
    WITH CHECK (owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);

CREATE POLICY chat_message_scope_cities_owner_select ON app.chat_message_scope_cities
    FOR SELECT TO lease_app_rw
    USING (owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY chat_message_scope_cities_owner_insert ON app.chat_message_scope_cities
    FOR INSERT TO lease_app_rw
    WITH CHECK (owner_user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);

-- The purge: expired conversations only, by the two columns it filters on.
GRANT SELECT (id, expires_at), DELETE ON app.chat_conversations TO lease_maint_definer;
CREATE POLICY chat_conversations_maint_select ON app.chat_conversations
    FOR SELECT TO lease_maint_definer
    USING (pg_has_role(session_user, 'lease_maint_x', 'MEMBER') AND expires_at <= now());
CREATE POLICY chat_conversations_maint_delete ON app.chat_conversations
    FOR DELETE TO lease_maint_definer
    USING (pg_has_role(session_user, 'lease_maint_x', 'MEMBER') AND expires_at <= now());

-- The deactivation: the conversations of an inactive user only, by the owner column.
GRANT SELECT (id, owner_user_id), DELETE ON app.chat_conversations TO lease_authz_definer;
CREATE POLICY chat_conversations_authz_select ON app.chat_conversations
    FOR SELECT TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER')
           AND EXISTS (SELECT 1 FROM app.users u WHERE u.id = owner_user_id AND NOT u.is_active));
CREATE POLICY chat_conversations_authz_delete ON app.chat_conversations
    FOR DELETE TO lease_authz_definer
    USING (pg_has_role(session_user, 'lease_app_rw', 'MEMBER')
           AND EXISTS (SELECT 1 FROM app.users u WHERE u.id = owner_user_id AND NOT u.is_active));

-- ------------------------------------------------------------------ the purge
-- maint.purge_expired of 0018 with one more delete and one more count. It reads no content.
GRANT CREATE ON SCHEMA maint TO lease_maint_definer;
SET LOCAL ROLE lease_maint_definer;

CREATE OR REPLACE FUNCTION maint.purge_expired() RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    c_origin CONSTANT timestamptz := TIMESTAMPTZ '2000-01-01 00:00:00+00';
    v_cutoff timestamptz := date_bin(interval '15 minutes', now(), TIMESTAMPTZ '2000-01-01 00:00:00+00')
                            - interval '15 minutes';
    v_sessions integer;
    v_windows integer;
    v_failures integer;
    v_limits integer;
    v_chats integer;
    v_result jsonb;
BEGIN
    WITH gone AS (
        DELETE FROM app.sessions s WHERE s.idle_expires_at <= now() RETURNING 1
    ) SELECT count(*) INTO v_sessions FROM gone;

    INSERT INTO app.audit_log (actor_user_id, action, outcome, detail)
    SELECT NULL, 'auth.login_failures', 'failed',
           jsonb_build_object('window_start', w.window_start, 'window_seconds', 900,
                              'failures', w.failures, 'sources', w.sources)
    FROM (
        SELECT date_bin(interval '15 minutes', f.occurred_at, c_origin) AS window_start,
               count(*) AS failures,
               count(DISTINCT f.source_hmac) AS sources
        FROM app.auth_failures f
        WHERE f.occurred_at < v_cutoff
        GROUP BY f.subject_hmac, date_bin(interval '15 minutes', f.occurred_at, c_origin)
    ) w
    ORDER BY w.window_start;
    GET DIAGNOSTICS v_windows = ROW_COUNT;

    WITH gone AS (
        DELETE FROM app.auth_failures f WHERE f.occurred_at < v_cutoff RETURNING 1
    ) SELECT count(*) INTO v_failures FROM gone;

    WITH gone AS (
        DELETE FROM app.rate_limit_state r
        WHERE r.updated_at < now() - interval '24 hours' RETURNING 1
    ) SELECT count(*) INTO v_limits FROM gone;

    -- P-24: conversations 90 days after their last message; messages, sources and scope rows
    -- go by cascade.
    WITH gone AS (
        DELETE FROM app.chat_conversations c WHERE c.expires_at <= now() RETURNING 1
    ) SELECT count(*) INTO v_chats FROM gone;

    v_result := jsonb_build_object(
        'sessions', v_sessions, 'auth_failures', v_failures,
        'auth_failure_windows', v_windows, 'rate_limit_state', v_limits,
        'chat_conversations', v_chats);
    INSERT INTO app.audit_log (actor_user_id, action, outcome, detail)
    VALUES (NULL, 'maint.purge', 'ok', v_result);
    RETURN v_result;
END
$$;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA maint FROM lease_maint_definer;

-- ------------------------------------------------------------------ the deactivation
-- A trigger, not a line in authz.update_user: whatever sets a user inactive deletes that
-- user's conversations in the same transaction. The audit row holds a count, no text.
GRANT CREATE ON SCHEMA authz TO lease_authz_definer;
SET LOCAL ROLE lease_authz_definer;

CREATE FUNCTION authz._drop_chats_of_deactivated_user() RETURNS trigger
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_gone integer;
BEGIN
    -- The lock of a turn being stored (infrastructure/chat_archive.py): either that turn is
    -- committed and the delete below sees it, or it waits and then finds the user inactive.
    PERFORM pg_catalog.pg_advisory_xact_lock(5038, pg_catalog.hashtext(NEW.id::text));
    WITH gone AS (
        DELETE FROM app.chat_conversations c WHERE c.owner_user_id = NEW.id RETURNING 1
    ) SELECT count(*) INTO v_gone FROM gone;
    IF v_gone > 0 THEN
        PERFORM authz._audit(authz._actor(), 'chat.conversations_delete', 'ok',
                             'user_deactivated', 'user', NEW.id::text,
                             jsonb_build_object('conversations', v_gone));
    END IF;
    RETURN NULL;
END
$$;

REVOKE ALL ON FUNCTION authz._drop_chats_of_deactivated_user() FROM PUBLIC;
-- The owner of app.users creates the trigger and needs the right to name the function.
GRANT EXECUTE ON FUNCTION authz._drop_chats_of_deactivated_user() TO lease_db_owner;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_authz_definer;

CREATE TRIGGER users_deactivation_drops_chats
    AFTER UPDATE OF is_active ON app.users
    FOR EACH ROW WHEN (OLD.is_active AND NOT NEW.is_active)
    EXECUTE FUNCTION authz._drop_chats_of_deactivated_user();
