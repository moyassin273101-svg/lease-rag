-- P-17 PR-2 (HANDOFF §4, 2026-12-20): GET /api/cities is also open to user:manage_cities, the
-- user administrator, who picks the cities of a user's grants from it.
--
-- authz.list_cities (0024) stays as it is: it returns every city with its spelling variants and
-- flags, and only to city:manage or contract:assign_city. authz.list_active_cities returns less:
-- the active cities without the reserved city, as id, code, name and name_ar (the fields of
-- CityOut, which the frontend's city parser requires), and only to a caller
-- holding one of contract:assign_city, city:manage or user:manage_cities. Any other caller gets
-- no row. Same pattern as 0024: SECURITY DEFINER owned by lease_authz_definer, EXECUTE for
-- lease_app_rw only. Not destructive: one new function.

GRANT CREATE ON SCHEMA authz TO lease_authz_definer;
SET LOCAL ROLE lease_authz_definer;

CREATE FUNCTION authz.list_active_cities() RETURNS TABLE (id uuid, code text, name text, name_ar text)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT c.id, c.code, c.name, c.name_ar
    FROM app.cities c
    WHERE c.is_active
      AND NOT c.is_system
      AND (authz._holds(authz._actor(), 'contract:assign_city')
           OR authz._holds(authz._actor(), 'city:manage')
           OR authz._holds(authz._actor(), 'user:manage_cities'))
    ORDER BY c.code
$$;

REVOKE ALL ON FUNCTION authz.list_active_cities() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION authz.list_active_cities() TO lease_app_rw;

SET LOCAL ROLE lease_db_owner;
REVOKE CREATE ON SCHEMA authz FROM lease_authz_definer;
