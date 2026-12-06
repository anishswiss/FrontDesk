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
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
