-- shop_communications: the ways to reach a shop's owner (order alerts go to every active row).
-- One row per method, so a new channel (email, WhatsApp, ...) needs no schema change:
-- just insert rows with a new `channel` value and teach the code to send it.
CREATE TABLE IF NOT EXISTS "FrontDesk".shop_communications (
    id SERIAL PRIMARY KEY,
    shop_id INTEGER NOT NULL REFERENCES "FrontDesk".shops(id),
    channel TEXT NOT NULL,                     -- 'telegram', 'sms', ...
    address TEXT NOT NULL,                     -- telegram chat id, phone number, email, ...
    active BOOLEAN NOT NULL DEFAULT TRUE,      -- FALSE = keep the row but don't send
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (shop_id, channel, address)         -- also indexes lookups by shop_id
);
