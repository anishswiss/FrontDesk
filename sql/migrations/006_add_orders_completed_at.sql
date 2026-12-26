-- Add orders.completed_at: NULL while an order is open, set when the owner completes it.
-- Lets the bot find a repeat caller's still-open order (and ignore finished ones).
-- Non-destructive: one nullable column and one partial index; existing orders stay open (NULL).
-- Run once, BEFORE starting code that reads the column:
--   psql "$DATABASE_URL" -f sql/migrations/006_add_orders_completed_at.sql
--
-- Existing orders are all old, so if you don't want them treated as open, mark them done:
--   UPDATE "FrontDesk".orders SET completed_at = created_at WHERE completed_at IS NULL;

BEGIN;

ALTER TABLE "FrontDesk".orders ADD COLUMN IF NOT EXISTS completed_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS orders_open_by_caller
    ON "FrontDesk".orders (shop_id, customer_phone, created_at DESC)
    WHERE completed_at IS NULL;

COMMIT;
