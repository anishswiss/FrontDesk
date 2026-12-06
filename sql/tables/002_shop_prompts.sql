-- shop_prompts: prompt history per shop; exactly one active row per shop + kind.
CREATE TABLE IF NOT EXISTS "FrontDesk".shop_prompts (
    id SERIAL PRIMARY KEY,
    shop_id INTEGER NOT NULL REFERENCES "FrontDesk".shops(id),
    kind TEXT NOT NULL DEFAULT 'system',       -- 'system' or 'greeting'
    content TEXT NOT NULL,
    active BOOLEAN NOT NULL DEFAULT FALSE,     -- one active row per shop + kind
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS one_active_prompt_per_shop_kind
    ON "FrontDesk".shop_prompts (shop_id, kind) WHERE active;
