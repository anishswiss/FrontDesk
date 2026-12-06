-- Add shop_communications and copy the owner contact details into it.
-- Non-destructive: shops.owner_phone is left in place (drop it later with 003).
-- BACK UP FIRST:  pg_dump "$DATABASE_URL" > backup_before_communications.sql
-- Run once, BEFORE starting the new code:
--   psql "$DATABASE_URL" -f sql/migrations/002_add_shop_communications.sql

BEGIN;

CREATE TABLE IF NOT EXISTS "FrontDesk".shop_communications (
    id SERIAL PRIMARY KEY,
    shop_id INTEGER NOT NULL REFERENCES "FrontDesk".shops(id),
    channel TEXT NOT NULL,                     -- 'telegram', 'sms', ...
    address TEXT NOT NULL,                     -- telegram chat id, phone number, email, ...
    active BOOLEAN NOT NULL DEFAULT TRUE,      -- FALSE = keep the row but don't send
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (shop_id, channel, address)
);

-- Telegram: the chat id that was hardcoded in business/orders.py, for every existing shop,
-- so alerts keep going to the same place. Change or add rows per shop afterwards.
INSERT INTO "FrontDesk".shop_communications (shop_id, channel, address, active)
SELECT id, 'telegram', '8363660656', TRUE FROM "FrontDesk".shops
ON CONFLICT (shop_id, channel, address) DO NOTHING;

-- SMS: the old shops.owner_phone. Inactive, because the app does not send SMS today
-- (setting active = TRUE would turn on Twilio SMS alerts for that shop).
INSERT INTO "FrontDesk".shop_communications (shop_id, channel, address, active)
SELECT id, 'sms', owner_phone, FALSE FROM "FrontDesk".shops
ON CONFLICT (shop_id, channel, address) DO NOTHING;

COMMIT;
