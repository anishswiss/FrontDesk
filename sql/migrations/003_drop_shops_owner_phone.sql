-- Remove shops.owner_phone now that it lives in shop_communications.
-- IRREVERSIBLE. Run only AFTER 002, after the new code is deployed and an order alert
-- has been checked end to end. Back up first:  pg_dump "$DATABASE_URL" > backup.sql
--   psql "$DATABASE_URL" -f sql/migrations/003_drop_shops_owner_phone.sql

ALTER TABLE "FrontDesk".shops DROP COLUMN IF EXISTS owner_phone;
