-- catalog_items: what a shop offers, one row per item (formerly catalog_items).
-- A dish for a restaurant, a service for a salon, a product for a store.
CREATE TABLE IF NOT EXISTS "FrontDesk".catalog_items (
    id SERIAL PRIMARY KEY,
    shop_id INTEGER NOT NULL REFERENCES "FrontDesk".shops(id),
    category TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    price_cents INTEGER NOT NULL,
    available BOOLEAN NOT NULL DEFAULT TRUE,   -- FALSE = sold out / hidden from the bot
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (shop_id, category, name)
);
