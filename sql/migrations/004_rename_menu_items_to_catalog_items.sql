-- Rename catalog_items -> catalog_items. Keeps all rows, keys and constraints.
-- BACK UP FIRST:  pg_dump "$DATABASE_URL" > backup_before_catalog.sql
-- Run once:       psql "$DATABASE_URL" -f sql/migrations/004_rename_menu_items_to_catalog_items.sql

BEGIN;

ALTER TABLE "FrontDesk".catalog_items RENAME TO catalog_items;

-- Tidy the names Postgres generated for the old table (cosmetic; renaming a constraint
-- also renames the index behind it).
ALTER SEQUENCE "FrontDesk".menu_items_id_seq RENAME TO catalog_items_id_seq;
ALTER TABLE "FrontDesk".catalog_items RENAME CONSTRAINT menu_items_pkey TO catalog_items_pkey;
ALTER TABLE "FrontDesk".catalog_items
    RENAME CONSTRAINT menu_items_restaurant_id_category_name_key TO catalog_items_shop_id_category_name_key;
ALTER TABLE "FrontDesk".catalog_items
    RENAME CONSTRAINT menu_items_restaurant_id_fkey TO catalog_items_shop_id_fkey;

-- TEMPORARY compatibility view: the app's code still queries "catalog_items", so give it the
-- old name until the code is switched to catalog_items. A simple view like this accepts
-- INSERT / UPDATE (including ON CONFLICT) and SELECT, so the app keeps working unchanged.
CREATE VIEW "FrontDesk".catalog_items AS SELECT * FROM "FrontDesk".catalog_items;

COMMIT;

-- Once the code uses catalog_items, remove the view:
--   DROP VIEW "FrontDesk".catalog_items;
