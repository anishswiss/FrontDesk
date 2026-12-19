-- Add the calls table (one row per call that reaches the bot).
-- Non-destructive: it only creates a new table and an index.
-- Run once, BEFORE starting the new code (the bot also works without it: a failed call-log
-- write is logged and never affects the call):
--   psql "$DATABASE_URL" -f sql/migrations/005_add_calls.sql

BEGIN;

CREATE TABLE IF NOT EXISTS "FrontDesk".calls (
    id SERIAL PRIMARY KEY,
    call_sid TEXT UNIQUE NOT NULL,
    shop_id INTEGER REFERENCES "FrontDesk".shops(id),
    inbound_number TEXT,
    customer_phone TEXT,
    started_at TIMESTAMPTZ NOT NULL,
    ended_at TIMESTAMPTZ NOT NULL,
    duration_secs NUMERIC(8,1) NOT NULL,
    outcome TEXT NOT NULL,
    last_stage TEXT NOT NULL,
    caller_spoke BOOLEAN NOT NULL DEFAULT FALSE,
    order_attempts INTEGER NOT NULL DEFAULT 0,
    refused_reason TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS calls_shop_started ON "FrontDesk".calls (shop_id, started_at DESC);

COMMIT;
