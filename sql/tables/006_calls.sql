-- calls: one row per call that reaches the bot (written when the call ends).
-- Calls that drop before the media stream connects never reach the bot; see Twilio's call logs.
CREATE TABLE IF NOT EXISTS "FrontDesk".calls (
    id SERIAL PRIMARY KEY,
    call_sid TEXT UNIQUE NOT NULL,             -- Twilio call id (same value as orders.call_id)
    shop_id INTEGER REFERENCES "FrontDesk".shops(id),   -- NULL for an unknown number
    inbound_number TEXT,
    customer_phone TEXT,
    started_at TIMESTAMPTZ NOT NULL,
    ended_at TIMESTAMPTZ NOT NULL,
    duration_secs NUMERIC(8,1) NOT NULL,
    outcome TEXT NOT NULL,                     -- ordered, refused, hung_up, no_speech, idle, timeout, unknown_number, error
    last_stage TEXT NOT NULL,                  -- connecting, greeting, collecting, confirming, ordered
    caller_spoke BOOLEAN NOT NULL DEFAULT FALSE,
    order_attempts INTEGER NOT NULL DEFAULT 0, -- how many times the bot tried submit_order
    refused_reason TEXT,                       -- why the last submit was refused (if it was)
    error TEXT
);
CREATE INDEX IF NOT EXISTS calls_shop_started ON "FrontDesk".calls (shop_id, started_at DESC);
