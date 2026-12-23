# Test cases for .semgrep/lease-rag.yml. NOT application code: every "ruleid" line is a
# deliberately bad example and every "ok" line a good one. Nothing here is imported or run.
# All names and values are made up; there is no real query, credential, or contract data.
# Run: semgrep --test --config .semgrep/lease-rag.yml .semgrep/tests/lease-rag.py


# ------------------------------------------------------------ lease-rag-sql-built-from-strings
def sql_examples(cur, conn, text, contract_id, table, column):
    # ruleid: lease-rag-sql-built-from-strings
    cur.execute(f"SELECT id FROM app.contracts WHERE id = '{contract_id}'")
    # ruleid: lease-rag-sql-built-from-strings
    cur.execute("SELECT id FROM app.contracts WHERE id = '%s'" % contract_id)
    # ruleid: lease-rag-sql-built-from-strings
    cur.execute("SELECT id FROM app.contracts WHERE id = '{}'".format(contract_id))
    # ruleid: lease-rag-sql-built-from-strings
    cur.execute("SELECT id FROM " + table + " WHERE id = %s", (contract_id,))
    # ruleid: lease-rag-sql-built-from-strings
    cur.executemany(f"INSERT INTO {table} (id) VALUES (%s)", [(contract_id,)])
    # ruleid: lease-rag-sql-built-from-strings
    conn.execute(text(f"SELECT {column} FROM app.contracts"))
    # ruleid: lease-rag-sql-built-from-strings
    conn.fetch("SELECT id FROM app.contracts ORDER BY " + column)

    query = f"SELECT id FROM app.contracts WHERE id = '{contract_id}'"
    # ruleid: lease-rag-sql-built-from-strings
    cur.execute(query)

    # ok: lease-rag-sql-built-from-strings
    cur.execute("SELECT id FROM app.contracts WHERE id = %s", (contract_id,))
    # ok: lease-rag-sql-built-from-strings
    conn.execute(text("SELECT id FROM app.contracts WHERE id = :id"), {"id": contract_id})
    constant = "SELECT id FROM app.contracts WHERE id = %s"
    # ok: lease-rag-sql-built-from-strings
    cur.execute(constant, (contract_id,))
    # ok: lease-rag-sql-built-from-strings
    label = f"contract {contract_id}"
    return label


# ------------------------------------------------------------ lease-rag-role-name-check
def role_examples(user, role, claims, permissions):
    # ruleid: lease-rag-role-name-check
    if user.role == "admin":
        pass
    # ruleid: lease-rag-role-name-check
    if user.role != "viewer":
        pass
    # ruleid: lease-rag-role-name-check
    if "admin" in user.roles:
        pass
    # ruleid: lease-rag-role-name-check
    if user.role in ("admin", "manager"):
        pass
    # ruleid: lease-rag-role-name-check
    if role == "admin":
        pass
    # ruleid: lease-rag-role-name-check
    if user.role.name == "admin":
        pass
    # ruleid: lease-rag-role-name-check
    if claims["role"] == "admin":
        pass
    # ruleid: lease-rag-role-name-check
    if user.is_admin:
        pass
    # ruleid: lease-rag-role-name-check
    if user.is_superuser:
        pass
    # ruleid: lease-rag-role-name-check
    if user.has_role("admin"):
        pass

    # ok: lease-rag-role-name-check
    if "contract:read" in permissions:
        pass
    # ok: lease-rag-role-name-check
    if user.is_active:
        pass
    # ok: lease-rag-role-name-check
    if user.status == "active":
        pass
    # ok: lease-rag-role-name-check
    return user.has_permission("contract:read")


# ------------------------------------------------------------ lease-rag-session-level-set
def context_examples(cur, conn, text, user_id):
    # ruleid: lease-rag-session-level-set
    cur.execute("SET app.user_id = 'x'")
    # ruleid: lease-rag-session-level-set
    cur.execute("SET SESSION app.user_id = 'x'")
    # ruleid: lease-rag-session-level-set
    cur.execute("set search_path to app")
    # ruleid: lease-rag-session-level-set, lease-rag-db-access-outside-data-layer
    cur.execute("SELECT set_config('app.user_id', %s, false)", (user_id,))
    # ruleid: lease-rag-session-level-set
    conn.execute(text("SELECT set_config('app.user_id', :uid, FALSE)"), {"uid": user_id})

    # ok: lease-rag-session-level-set
    # ruleid: lease-rag-db-access-outside-data-layer
    cur.execute("SELECT set_config('app.user_id', %s, true)", (user_id,))
    # ok: lease-rag-session-level-set
    conn.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": user_id})
    # ok: lease-rag-session-level-set
    cur.execute("UPDATE app.contracts SET status = %s WHERE id = %s", ("active", user_id))
    # ok: lease-rag-session-level-set
    note = "Set the value to something"
    return note


# ------------------------------------------------------------ lease-rag-db-access-outside-data-layer
async def data_layer_examples(asyncpg, database, app, connection, lock, user_id, settings):
    # ruleid: lease-rag-db-access-outside-data-layer
    direct = await asyncpg.connect(host=settings.db_host)
    # ruleid: lease-rag-db-access-outside-data-layer
    pool = await asyncpg.create_pool(host=settings.db_host)
    # ruleid: lease-rag-db-access-outside-data-layer
    async with pool.acquire() as raw:
        await raw.fetch("SELECT id FROM app.contracts")
    # ruleid: lease-rag-db-access-outside-data-layer
    async with app.state.database._pool.acquire() as raw:
        await raw.fetch("SELECT id FROM app.contracts")
    # ruleid: lease-rag-db-access-outside-data-layer
    hidden = database._pool
    # ruleid: lease-rag-db-access-outside-data-layer
    await connection.execute("SELECT set_config('app.user_id', $1, true)", str(user_id))
    statement = "SELECT set_config('app.user_id', $1, true)"
    # ruleid: lease-rag-db-access-outside-data-layer
    await connection.fetchval(statement, str(user_id))

    # ok: lease-rag-db-access-outside-data-layer
    async with database.user_transaction(user_id) as tx:
        await tx.fetch("SELECT id FROM app.contracts")
    # ok: lease-rag-db-access-outside-data-layer
    await database.auth.resolve_session(b"hash")
    # ok: lease-rag-db-access-outside-data-layer
    await lock.acquire()
    # ok: lease-rag-db-access-outside-data-layer
    note = "the context is set with set_config('app.user_id', $1, true) in db.py"
    return direct, hidden, note


# ------------------------------------------------------------ lease-rag-sensitive-data-in-logs
def logging_examples(logger, log, request, response, password, api_token, user, payload, count):
    # ruleid: lease-rag-sensitive-data-in-logs
    logger.info("body: %s", request.body)
    # ruleid: lease-rag-sensitive-data-in-logs
    logger.debug("headers: %s", request.headers)
    # ruleid: lease-rag-sensitive-data-in-logs
    log.info("payload %s", request.json())
    # ruleid: lease-rag-sensitive-data-in-logs
    logger.info("query %s", request.query_params)
    # ruleid: lease-rag-sensitive-data-in-logs
    logger.warning("answer: %s", response.text)
    # ruleid: lease-rag-sensitive-data-in-logs
    logger.info("login with %s", password)
    # ruleid: lease-rag-sensitive-data-in-logs
    logger.info(f"calling provider with {api_token}")
    # ruleid: lease-rag-sensitive-data-in-logs
    logger.error("failed for %s", user.password_hash)
    # ruleid: lease-rag-sensitive-data-in-logs
    logger.info("auth %s", payload["Authorization"])
    # ruleid: lease-rag-sensitive-data-in-logs
    logger.info("request", extra={"secret": user.name})

    # ok: lease-rag-sensitive-data-in-logs
    logger.info("request", extra={"method": request.method, "status": response.status_code})
    # ok: lease-rag-sensitive-data-in-logs
    logger.info("loaded %d chunks for contract %s", count, user.id)
    # ok: lease-rag-sensitive-data-in-logs
    logger.warning("rate limit hit", extra={"user_id": user.id, "count": count})
    # ok: lease-rag-sensitive-data-in-logs
    size = len(request.headers)
    return size


# ------------------------------------------------------------ lease-rag-no-eval-exec
def code_examples(expression, source, literal_eval):
    # ruleid: lease-rag-no-eval-exec
    eval(expression)
    # ruleid: lease-rag-no-eval-exec
    exec(source)

    # ok: lease-rag-no-eval-exec
    return literal_eval(expression)


# ------------------------------------------------------------ lease-rag-no-shell-true
def process_examples(runner, command, arguments):
    # ruleid: lease-rag-no-shell-true
    runner.run(command, shell=True)
    # ruleid: lease-rag-no-shell-true
    runner.Popen(command, shell=True, cwd="/work")

    # ok: lease-rag-no-shell-true
    runner.run(arguments, check=True)
    # ok: lease-rag-no-shell-true
    runner.run(arguments, shell=False, check=True)


# ------------------------------------------------------------ lease-rag-no-tls-verify-false
def http_examples(http_client, make_client, url, ca_bundle):
    # ruleid: lease-rag-no-tls-verify-false
    http_client.get(url, verify=False)
    # ruleid: lease-rag-no-tls-verify-false
    http_client.post(url, json={}, verify=False, timeout=5)
    # ruleid: lease-rag-no-tls-verify-false
    make_client(verify=False)

    # ok: lease-rag-no-tls-verify-false
    http_client.get(url, timeout=5)
    # ok: lease-rag-no-tls-verify-false
    http_client.get(url, verify=ca_bundle)
    # ok: lease-rag-no-tls-verify-false
    make_client(verify=True)


# ------------------------------------------------------------ lease-rag-no-pil-imagemath
# ruleid: lease-rag-no-pil-imagemath
from PIL import ImageMath
# ruleid: lease-rag-no-pil-imagemath
import PIL.ImageMath
# ruleid: lease-rag-no-pil-imagemath
from PIL.ImageMath import lambda_eval
# ok: lease-rag-no-pil-imagemath
from PIL import Image, ImageDraw, ImageFilter


def imagemath_examples(a, b):
    # ruleid: lease-rag-no-pil-imagemath
    ImageMath.lambda_eval(lambda args: args["a"] // args["b"], a=a, b=b)
    # ruleid: lease-rag-no-pil-imagemath
    PIL.ImageMath.unsafe_eval("a % b", a=a, b=b)
    # ok: lease-rag-no-pil-imagemath
    Image.open(a)


class LocalImageMath:
    pass


def local_examples(ImageMath):  # a parameter, not Pillow's module
    # ok: lease-rag-no-pil-imagemath
    ImageMath.resize(1)
