"""Database connection: settings, the connection pool and conn()."""
import asyncio
import logging
import os
from contextlib import asynccontextmanager

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

load_dotenv()
log = logging.getLogger("orderbot")

DATABASE_URL = os.environ["DATABASE_URL"]
# The tables live in this Postgres schema, not "public". Every query below qualifies its
# tables with it, because Neon's pooler won't accept a search_path connection option.
DB_SCHEMA = os.getenv("DB_SCHEMA", "FrontDesk")
S = f'"{DB_SCHEMA}"'                     # quoted, because the name is mixed-case
DB_CONNECT_TIMEOUT = int(os.getenv("DB_CONNECT_TIMEOUT", "10"))   # seconds to open a new DB connection
DB_ACQUIRE_TIMEOUT = float(os.getenv("DB_ACQUIRE_TIMEOUT", "3"))  # seconds to wait for a free pooled connection
DB_ACQUIRE_ATTEMPTS = int(os.getenv("DB_ACQUIRE_ATTEMPTS", "3"))  # tries before giving up


def adb():
    """One-off async connection: `async with await adb() as c:`. Used only by init_db,
    which runs in its own short-lived event loop (a pool can't be shared across loops)."""
    return psycopg.AsyncConnection.connect(
        DATABASE_URL, row_factory=dict_row, connect_timeout=DB_CONNECT_TIMEOUT
    )


# ---------- connection pool ----------
# Opened lazily on first use, inside whichever event loop is running (the bot's, the admin
# script's, or a test's). A pool belongs to one loop, so if the loop changes (e.g. each
# IsolatedAsyncioTestCase test gets a new one) a fresh pool is created.
_pool: AsyncConnectionPool | None = None
_pool_loop: asyncio.AbstractEventLoop | None = None


async def get_pool() -> AsyncConnectionPool:
    global _pool, _pool_loop
    loop = asyncio.get_running_loop()
    if _pool is None or _pool_loop is not loop:
        _pool = AsyncConnectionPool(
            DATABASE_URL,
            kwargs={"row_factory": dict_row, "connect_timeout": DB_CONNECT_TIMEOUT},
            min_size=1,
            max_size=int(os.getenv("DB_POOL_MAX", "5")),
            timeout=10,                              # max wait for a free connection
            max_idle=300,                            # close extra idle connections after 5 min
            check=AsyncConnectionPool.check_connection,  # replace connections the server dropped
            open=False,
        )
        _pool_loop = loop
    await _pool.open()                               # no-op if already open
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


@asynccontextmanager
async def conn():
    """`async with conn() as c:` borrows a pooled connection (dict rows). It commits on a
    normal exit, rolls back on an exception, and returns the connection to the pool.

    Only *getting* the connection is retried (a few short attempts), which is always safe,
    even for writes, because nothing has run yet. The caller's block runs exactly once."""
    pool = await get_pool()
    for attempt in range(1, DB_ACQUIRE_ATTEMPTS + 1):
        cm = pool.connection(timeout=DB_ACQUIRE_TIMEOUT)
        try:
            c = await cm.__aenter__()
            break
        except psycopg.OperationalError as e:       # includes PoolTimeout
            if attempt == DB_ACQUIRE_ATTEMPTS:
                log.error("No DB connection after %d attempts: %r", attempt, e)
                raise
            log.warning("No DB connection (attempt %d/%d): %r; retrying",
                        attempt, DB_ACQUIRE_ATTEMPTS, e)
            await asyncio.sleep(0.5 * attempt)
    try:
        yield c
    except BaseException as e:
        await cm.__aexit__(type(e), e, e.__traceback__)   # rolls back, returns it to the pool
        raise
    else:
        await cm.__aexit__(None, None, None)              # commits, returns it to the pool
