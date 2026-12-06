# SQL

- `tables/` — one file per table, numbered in dependency order (a table that references
  `shops` comes after it). Every file uses `IF NOT EXISTS`, so re-running is harmless.
- `migrations/` — one-off changes to an existing database, in the order they were applied.

Create everything on a fresh database:

```bash
for f in sql/tables/*.sql; do psql "$DATABASE_URL" -f "$f"; done
```

All tables live in the `"FrontDesk"` schema, not `public`, and every table name here and in
`business/orders.py` is qualified with it. (Neon's pooled connection rejects a `search_path`
connection option, so the code qualifies names instead.) To use another schema name, set
`DB_SCHEMA` in `.env` and update these files.

To check the live database against these files, list its constraints and indexes
(a plain column listing doesn't include them):

```sql
SELECT conrelid::regclass AS tbl, conname, pg_get_constraintdef(oid) AS def
FROM pg_constraint WHERE connamespace = '"FrontDesk"'::regnamespace ORDER BY 1, 2;

SELECT tablename, indexdef FROM pg_indexes WHERE schemaname = 'FrontDesk' ORDER BY 1, 2;
```

`init_db()` in `business/orders.py` still creates the same tables from its `SCHEMA` list.
When you change a table, update both that list and the matching file here.
