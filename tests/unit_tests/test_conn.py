"""Tests for the retry inside business.orders.conn(), using a fake pool (no database)."""
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import psycopg
from psycopg_pool import PoolTimeout

import business.orders as orders


class FakePool:
    """connection() fails with PoolTimeout `failures` times, then hands out a fake connection."""

    def __init__(self, failures):
        self.failures = failures
        self.attempts = 0
        self.events = []          # "commit" / "rollback" / "returned"

    @asynccontextmanager
    async def connection(self, timeout=None):
        self.attempts += 1
        if self.attempts <= self.failures:
            raise PoolTimeout("no connection available")
        try:
            yield "FAKE-CONN"
            self.events.append("commit")
        except BaseException:
            self.events.append("rollback")
            raise
        finally:
            self.events.append("returned")


class TestConnRetry(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # no real sleeping between attempts
        patcher = patch("business.orders.asyncio.sleep", new=AsyncMock())
        patcher.start()
        self.addCleanup(patcher.stop)

    async def _use(self, pool):
        with patch("business.orders.get_pool", new=AsyncMock(return_value=pool)):
            ran = 0
            async with orders.conn() as c:
                ran += 1
                self.assertEqual(c, "FAKE-CONN")
            return ran

    async def test_works_first_time(self):
        pool = FakePool(failures=0)
        self.assertEqual(await self._use(pool), 1)
        self.assertEqual(pool.attempts, 1)
        self.assertEqual(pool.events, ["commit", "returned"])

    async def test_recovers_after_failures(self):
        pool = FakePool(failures=orders.DB_ACQUIRE_ATTEMPTS - 1)
        self.assertEqual(await self._use(pool), 1)              # caller's block ran once
        self.assertEqual(pool.attempts, orders.DB_ACQUIRE_ATTEMPTS)

    async def test_gives_up_after_last_attempt(self):
        pool = FakePool(failures=99)
        with self.assertRaises(psycopg.OperationalError):
            await self._use(pool)
        self.assertEqual(pool.attempts, orders.DB_ACQUIRE_ATTEMPTS)

    async def test_error_in_caller_block_rolls_back_and_is_not_retried(self):
        pool = FakePool(failures=0)
        with patch("business.orders.get_pool", new=AsyncMock(return_value=pool)):
            with self.assertRaises(ValueError):
                async with orders.conn():
                    raise ValueError("query failed")
        self.assertEqual(pool.attempts, 1)                      # not retried
        self.assertEqual(pool.events, ["rollback", "returned"])


if __name__ == "__main__":
    unittest.main()
