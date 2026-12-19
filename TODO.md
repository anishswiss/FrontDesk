# TODO

Open work for the FrontDesk order bot, roughly in priority order.
Tick a box (`[x]`) when done.

## Reliability

- [ ] **Durable owner-alert queue (outbox).** Add an `order_notifications` table (one row per
      order + channel: status, attempts, next_attempt_at, last_error). Insert the rows in the
      same transaction as the order. A background worker claims due rows with
      `FOR UPDATE SKIP LOCKED`, sends, and retries with exponential backoff; it gives up after
      N attempts or a permanent 4xx. Resend pending rows on startup. This also gives SMS a
      retry and replaces the single `sms_sent` flag with per-channel status.
- [ ] **Shops with no catalog rows are treated as unknown numbers.** `get_shop_with_menu_rows`
      uses an `INNER JOIN` on `catalog_items`, so a shop with zero items gets the apology and
      hang-up, and the `shops.menu` text fallback is never used. Use a `LEFT JOIN` (or load the
      shop first, then its menu).
- [ ] **Caller hangs up before confirming.** Nothing is recorded or sent. Send the owner a short
      "missed order attempt" alert with the caller's number.
- [ ] **Alert yourself when an owner alert finally fails** (see the TODO in `_notify_owner`).

## Security

- [ ] **README contains an ngrok authtoken.** Rotate that token and remove it from `README.md`
      (it is also in git history).

## Latency

- [ ] **Twilio REST fetch at call start** (`calls(call_sid).fetch()`) only learns the `To`
      number. Pipecat's built-in `POST /` TwiML can't carry `<Parameter>` values, so avoiding
      it means replacing the runner's route. Only worth it if the delay is measurable.
- [ ] **Measure greeting delay** now that the VAD and turn analyzers are created per call.
      If it is noticeable, load the model once and create only the analyzer state per call.

## Operations

- [ ] **Call log.** Record each call's outcome (ordered / refused / hung up / error) and
      duration, so you can see how often the menu check refuses orders and what a call costs.
- [ ] **Maximum call length.** Cap cost for stuck or abusive calls with a polite goodbye.
- [ ] **Repeat-caller duplicates.** A hang-up and call-back creates a second order and a second
      alert (the `call_id` check only covers one call). Only add a window check on phone number
      plus identical items if it actually happens.

## Order checks

- [ ] **Tune menu matching.** Watch the logs for valid orders refused because the model
      paraphrased every item. If it happens, lower the fuzzy cutoff (0.85) or tighten the
      prompt so the model uses exact menu names.
- [ ] **Quantity upper limit.** None for now (by choice). Revisit if misheard quantities show up.

## Cleanup and tests

- [ ] **Redundant `c.commit()`** in `set_active_prompt` (`conn()` already commits).
- [ ] **One config module** that validates env vars up front. Today `bot.py` and `orders.py`
      each create a Twilio client, and `orders.py` needs every env var just to be imported.
- [ ] **More unit tests:** `build_prompt`, `save_menu_items`, and `bot.py` (`test_bot.py` is
      nearly empty).
- [ ] **Integration test** `testget_shop_with_menu_text` only prints; make it assert the
      three returned values.
