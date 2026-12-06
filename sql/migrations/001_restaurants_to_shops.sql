-- Migrate restaurants -> shops. Keeps all existing rows, menus and orders.
-- BACK UP FIRST:  pg_dump "$DATABASE_URL" > backup_before_shops.sql
-- Run once:       psql "$DATABASE_URL" -f sql/migrations/001_restaurants_to_shops.sql
-- Run it BEFORE starting the new code (the app expects the shops table).
-- Already applied to the live database; kept here for history. It was written when the
-- tables were still in the default schema; they have since been moved to "FrontDesk".

BEGIN;

ALTER TABLE restaurants RENAME TO shops;

-- what kind of business, and which ethnicity profile drives STT / TTS settings
ALTER TABLE shops ADD COLUMN IF NOT EXISTS type TEXT NOT NULL DEFAULT 'restaurant';
ALTER TABLE shops ADD COLUMN IF NOT EXISTS ethnicity TEXT NOT NULL DEFAULT 'indian';

-- optional per-shop overrides of the ethnicity defaults (NULL = use the default)
ALTER TABLE shops ADD COLUMN IF NOT EXISTS stt_language TEXT;
ALTER TABLE shops ADD COLUMN IF NOT EXISTS tts_language TEXT;
ALTER TABLE shops ADD COLUMN IF NOT EXISTS tts_voice_id TEXT;

ALTER TABLE orders     RENAME COLUMN restaurant_id TO shop_id;
ALTER TABLE catalog_items RENAME COLUMN restaurant_id TO shop_id;

-- prompts live in their own table; history is kept, one active row per shop + kind
CREATE TABLE IF NOT EXISTS shop_prompts (
    id         SERIAL PRIMARY KEY,
    shop_id    INTEGER NOT NULL REFERENCES shops(id),
    kind       TEXT NOT NULL DEFAULT 'system',      -- 'system' or 'greeting'
    content    TEXT NOT NULL,
    active     BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_prompt_per_shop_kind
    ON shop_prompts (shop_id, kind) WHERE active;

COMMIT;
