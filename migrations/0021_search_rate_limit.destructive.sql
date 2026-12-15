-- 0021 — the search route's own per-user counter (Phase 5a; ADR-0010 addendum).
--
-- Named *.destructive.sql because it replaces a CHECK constraint (DROP CONSTRAINT), as the
-- constraint replacements of Phase 3b were. It deletes no data and narrows nothing: the allowed
-- limit names go from ('api') to ('api', 'search'). Same table, same own-rows policy, same
-- grants; lease_app_rw gets no new privilege.

ALTER TABLE app.rate_limit_state
    DROP CONSTRAINT rate_limit_state_limit_name_check,
    ADD CONSTRAINT rate_limit_state_limit_name_check CHECK (limit_name IN ('api', 'search'));
