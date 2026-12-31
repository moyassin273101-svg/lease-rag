"""Every route declares its access rule, or is on the short public list.

Needs no database: the application is built with database settings but never started.
"""

from collections.abc import Sequence

from fastapi import FastAPI, Response
from fastapi.routing import APIRoute

from lease_rag.api.auth import _clear_session_cookie, _set_session_cookie
from lease_rag.api.deps import DetachedRequirement, Requirement
from lease_rag.config import Settings
from lease_rag.dev import seed
from lease_rag.domain.permissions import Permission
from lease_rag.main import create_app

DATABASE = {
    "db_host": "db.internal.example",
    "db_app_password": "synthetic-not-a-real-password",
    "auth_hmac_key": "k" * 32,
}
# No session: liveness, readiness, and the development login itself.
PUBLIC = {"/health/live", "/health/ready"}
DEV_PUBLIC = {"/auth/dev-users", "/auth/dev-login"}
# A valid session, no particular permission.
SESSION_ONLY = {"/me", "/auth/logout"}
EXPECTED: dict[str, Permission | tuple[Permission, ...]] = {
    "/contracts": Permission.CONTRACT_READ,
    "/admin/users/{user_id}/password": Permission.USER_MANAGE,
    "/contracts/{contract_id}": Permission.CONTRACT_READ,
    "/search": Permission.CONTRACT_READ,
    "/contracts/{contract_id}/versions": Permission.CONTRACT_ASSIGN_CITY,
    "/contracts/{contract_id}/pages/{page_number}/image": Permission.CONTRACT_READ,
    "/admin/page-images/backfill": Permission.CONTRACT_REPROCESS,
    "/admin/pending": Permission.CONTRACT_ASSIGN_CITY,
    "/admin/pending/{contract_id}/confirm": Permission.CONTRACT_ASSIGN_CITY,
    "/admin/needs-attention": Permission.CONTRACT_ASSIGN_CITY,
    "/admin/terms": Permission.CONTRACT_CONFIRM_TERMS,
    "/admin/contracts/{contract_id}/terms": Permission.CONTRACT_CONFIRM_TERMS,
    "/admin/contracts": Permission.CONTRACT_READ_DETAILS,
    "/chat": (Permission.CONTRACT_READ, Permission.CONTRACT_READ_ALL),
    "/chat/conversations": (Permission.CONTRACT_READ, Permission.CONTRACT_READ_ALL),
    "/chat/conversations/{conversation_id}": (
        Permission.CONTRACT_READ,
        Permission.CONTRACT_READ_ALL,
    ),
    "/cities": (
        Permission.CONTRACT_ASSIGN_CITY,
        Permission.CITY_MANAGE,
        Permission.USER_MANAGE_CITIES,
    ),
    "/admin/cities": Permission.CITY_MANAGE,
    "/admin/cities/{city_id}": Permission.CITY_MANAGE,
    "/admin/users": (Permission.USER_MANAGE, Permission.USER_MANAGE_CITIES),
    "/admin/users/{user_id}": (Permission.USER_MANAGE, Permission.USER_MANAGE_CITIES),
    # P-23. POST /uploads binds the detached form (DetachedRequirement): the same declaration.
    "/uploads": Permission.CONTRACT_UPLOAD,
    "/uploads/{upload_id}": Permission.CONTRACT_UPLOAD,
    "/admin/uploads": Permission.CONTRACT_ASSIGN_CITY,
    "/admin/uploads/{upload_id}": Permission.CONTRACT_ASSIGN_CITY,
    "/admin/uploads/{upload_id}/pages/{page_number}/image": Permission.CONTRACT_ASSIGN_CITY,
    "/admin/uploads/{upload_id}/accept": Permission.CONTRACT_ASSIGN_CITY,
    "/admin/uploads/{upload_id}/reject": Permission.CONTRACT_ASSIGN_CITY,
}


def api_routes(routes: Sequence[object]) -> list[APIRoute]:
    """Every endpoint, also when the framework keeps an included router as one entry."""
    found: list[APIRoute] = []
    for route in routes:
        if isinstance(route, APIRoute):
            found.append(route)
        else:
            inner = getattr(route, "original_router", None)
            assert inner is not None, f"a route of an unknown kind: {route!r}"
            found.extend(api_routes(inner.routes))
    return found


def paths(app: FastAPI) -> set[str]:
    return {route.path for route in api_routes(app.routes)}


Declared = list[Permission | tuple[Permission, ...] | None]


def declared(app: FastAPI) -> dict[str, list[Declared]]:
    """For every path, the declarations of EACH of its routes (one per method set): a path
    served by GET and POST is two routes, and both are checked."""
    rules: dict[str, list[Declared]] = {}
    for route in api_routes(app.routes):
        pending, found = [route.dependant], []
        while pending:
            dependant = pending.pop()
            if isinstance(dependant.call, Requirement):
                found.append(dependant.call.permission)
                # The transaction commits before the response is sent (see deps.py).
                assert dependant.scope == "function", f"{route.path}: bind with scope='function'"
            pending.extend(dependant.dependencies)
        rules.setdefault(route.path, []).append(found)
    return rules


def test_every_route_declares_a_permission_or_is_on_the_public_list() -> None:
    app = create_app(
        Settings(environment="development", dev_auth=True, db_sslmode="disable", **DATABASE)
    )
    rules = declared(app)
    # The schema is a second, independent list of what the application serves.
    assert sorted(app.openapi()["paths"]) == sorted(rules)
    assert set(rules) == PUBLIC | DEV_PUBLIC | SESSION_ONLY | set(EXPECTED)
    for path, routes in rules.items():
        for found in routes:
            if path in PUBLIC | DEV_PUBLIC:
                assert found == [], path
            elif path in SESSION_ONLY:
                assert found == [None], path
            else:
                assert found == [EXPECTED[path]], path
    # Two methods on one path are two routes.
    assert len(rules["/admin/cities"]) == 2
    assert len(rules["/uploads"]) == 2


def test_only_the_upload_route_binds_the_detached_form() -> None:
    """The route that reads a large body holds no transaction meanwhile (P-23, design 2.2);
    every other route keeps the transaction of its Requirement until it returns."""
    app = create_app(Settings(**DATABASE))
    detached = set()
    for route in api_routes(app.routes):
        pending = [route.dependant]
        while pending:
            dependant = pending.pop()
            if isinstance(dependant.call, DetachedRequirement):
                detached.add((route.path, tuple(sorted(route.methods))))
            pending.extend(dependant.dependencies)
    assert detached == {("/uploads", ("POST",))}


# P-18: the password login. /auth/login is public (it is the login); /auth/password needs a
# session and is one of the routes open while a temporary password is pending.
PASSWORD_PUBLIC = {"/auth/login"}
PASSWORD_SESSION_ONLY = {"/auth/password"}
# The only routes a user with a temporary password may call (deps.Requirement).
WHILE_PASSWORD_CHANGE_PENDING = {"/me", "/auth/logout", "/auth/password"}


def test_the_password_login_routes_replace_the_development_login() -> None:
    app = create_app(
        Settings(
            environment="development",
            dev_auth=True,
            password_login=True,
            db_sslmode="disable",
            **DATABASE,
        )
    )
    rules = declared(app)
    assert set(rules) == PUBLIC | PASSWORD_PUBLIC | SESSION_ONLY | PASSWORD_SESSION_ONLY | set(
        EXPECTED
    )
    assert rules["/auth/login"] == [[]]
    assert rules["/auth/password"] == [[None]]
    assert not set(rules) & DEV_PUBLIC  # not offered, even in development


def test_only_three_routes_answer_while_a_temporary_password_is_pending() -> None:
    app = create_app(Settings(password_login=True, **DATABASE))
    open_routes = set()
    for route in api_routes(app.routes):
        pending = [route.dependant]
        while pending:
            dependant = pending.pop()
            if isinstance(dependant.call, Requirement) and (
                dependant.call.while_password_change_pending
            ):
                open_routes.add(route.path)
            pending.extend(dependant.dependencies)
    assert open_routes == WHILE_PASSWORD_CHANGE_PENDING


def test_production_has_no_development_login_route() -> None:
    app = create_app(Settings(**DATABASE))
    assert paths(app) == PUBLIC | SESSION_ONLY | set(EXPECTED)
    assert sorted(app.openapi()["paths"]) == sorted(PUBLIC | SESSION_ONLY | set(EXPECTED))
    assert not hasattr(app.state, "authenticator")


def test_without_a_database_only_health_exists() -> None:
    app = create_app(Settings())
    assert paths(app) == PUBLIC


def test_session_cookie_is_secure_http_only_and_strict_by_default() -> None:
    response = Response()
    _set_session_cookie(response, Settings(**DATABASE), "synthetic-session-value")
    attributes = {part.strip() for part in response.headers["set-cookie"].split(";")[1:]}
    assert attributes == {"HttpOnly", "Max-Age=28800", "Path=/api", "SameSite=strict", "Secure"}
    cleared = Response()
    _clear_session_cookie(cleared, Settings(**DATABASE))
    assert "Max-Age=0" in cleared.headers["set-cookie"]
    assert "Secure" in cleared.headers["set-cookie"]


def test_the_development_seed_refuses_to_run_outside_development(monkeypatch) -> None:
    for environment in (None, "production", "test"):
        if environment is None:
            monkeypatch.delenv("LEASE_ENVIRONMENT", raising=False)
        else:
            monkeypatch.setenv("LEASE_ENVIRONMENT", environment)
        # No database setting is present: reaching the database would raise, not return 1.
        assert seed.main() == 1
