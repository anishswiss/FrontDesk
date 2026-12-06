-- shops: one row per business the bot answers calls for.
CREATE TABLE IF NOT EXISTS "FrontDesk".shops (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'restaurant',   -- restaurant, grocery, salon, ...
    ethnicity TEXT NOT NULL DEFAULT 'indian',  -- picks STT / TTS defaults (shop_config.py)
    inbound_number TEXT UNIQUE NOT NULL,       -- Twilio number calls are forwarded to
    menu TEXT,                                 -- old plain-text menu (fallback)
    speech_hints TEXT[] NOT NULL DEFAULT '{}', -- Deepgram keyterms (menu words, names)
    stt_language TEXT,                         -- optional overrides of the ethnicity defaults
    tts_language TEXT,
    tts_voice_id TEXT
);
