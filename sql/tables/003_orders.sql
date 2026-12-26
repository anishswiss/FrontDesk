-- orders: one row per order the bot takes on a call.
CREATE TABLE IF NOT EXISTS "FrontDesk".orders (
    id SERIAL PRIMARY KEY,
    call_id TEXT UNIQUE,                       -- prevents duplicate orders
    shop_id INTEGER NOT NULL REFERENCES "FrontDesk".shops(id),
    customer_phone TEXT,
    customer_name TEXT,
    order_type TEXT,
    items_json JSONB NOT NULL,
    notes TEXT,
    sms_sent BOOLEAN NOT NULL DEFAULT FALSE,   -- owner alert delivered
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ                   -- NULL = still open; set when the owner completes it
);

-- Finds a caller's open order quickly (a repeat caller changing their order).
CREATE INDEX IF NOT EXISTS orders_open_by_caller
    ON "FrontDesk".orders (shop_id, customer_phone, created_at DESC)
    WHERE completed_at IS NULL;
