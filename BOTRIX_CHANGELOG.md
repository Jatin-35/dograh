# BotrixAI Changelog

Our own changes on top of upstream Dograh, newest first. Upstream's release
notes live in `CHANGELOG.md`; we never edit that file, so upstream merges stay
conflict-free.

**How to read an entry**
- `abc1234`: the commit, on branch `botrix-main`.
- **Live**: deployed to the prod server. **Not deployed**: committed, not yet on prod.
- ⚠️ marks what has not been checked on a real call or against the real provider.

**Where prod is now:** everything up to `e45de412` (11 Dec 2026) is live, on
Dograh v1.50.0 (pipecat d03e2292). The Vectus lookup service (`vectus-api`) is a separate container
with its own deploys.

**Adding an entry:** add a line under today's date with every commit, and mark
it **Live** after the deploy.

---

## 2026-12-11: Soniox Base URL (regional endpoints) (`9828041e`), Not deployed
- **New "Base URL" field on the Soniox transcriber:** US (default), India, EU, Japan or a
  typed host. A bare host such as `stt-rt.in.soniox.com` is completed to the websocket URL.
  Each region needs the API key of a Soniox project in that region.
- The key check on save now asks that region's API (`api.in.soniox.com` for India), and
  never sends the key to a host that is not Soniox's.
- Tests: new cases in `test_soniox_provider.py`.
- ⚠️ Not checked against a real India, EU or Japan project (no regional key yet). Soniox
  says `stt-rt-v5` is removed on 15 Dec and routed to `stt-rt-v6`; our list has no v6 yet.

## 2026-12-11: RNNoise for interruptions only (`e45de412`), Live
- **New choice under Background Noise Reduction: "RNNoise for interruptions only"**
  (`noise_reduction: "rnnoise_vad"`), off by default. RNNoise cleans only what the voice
  detector hears; the transcriber and the recording keep the caller's audio as received.
  For agents with a separate transcriber; no effect on speech-to-speech models.
- **Why:** on Think Gas call 1421 faint sounds tripped the detector and cut the agent off
  mid-question (10 s and 16 s of silence). Replaying that call through the detector: 3 of 3
  false cuts as it is today, 0 of 3 with RNNoise, 11 of 12 real sounds still heard. Full
  RNNoise was tried live first and some words were misheard (cause not established).
- A recognised word still interrupts on the default strategy, since the transcriber hears
  the original audio. If the filter fails, the detector goes back to the original audio.
- Tests: `test_noise_reduction.py` (new cases for this mode).
- Live on Think Gas wf16 from 11 Dec; call 1432 (Soniox) ran with it and had no cut-offs.
- ⚠️ Not yet tested on a call with deliberate noise, speaking over the agent, or a soft
  voice. Other agents leave it off.

## 2026-12-10: Soniox commits text the VAD never ended (`5f9a8122`), Live
- **Same gap as Murf, same fix.** With our own turn detection Soniox commits a turn only
  when sent `finalize`, which we send on the local VAD's stop. Once interim text has held
  still for 0.8 s with no VAD speech under way, the service now sends `finalize` itself.
  Soniox's own turn detection is left alone. An idle commit logs `Soniox text held for
  0.8s ... committing it` at info.
- Tests: `test_soniox_stt_turn_end.py` (5), including one through the real user
  aggregator and stop strategy.
- ⚠️ Not checked against the real Soniox service; the tests use a fake.

## 2026-12-10: Murf commits text the VAD never ended (`4448f018`), Live
- **Fixes a ~22 s silence after interrupting the greeting** (call 1408, one word, "हिंदी").
  Murf runs in manual commit mode and returns a turn only on `Finalize`, sent on the VAD's
  stop. The greeting interrupt is triggered by a transcript, so Murf heard the word while
  the VAD gave no stop (or Murf answered an early `Finalize` with the empty final its docs
  describe, which we dropped). The 5 s watchdog then closed the turn empty.
- **Now:** once Murf's partial text has held still for 0.8 s with no VAD speech under way,
  the service sends `Finalize` itself. It never fires while the caller is speaking or
  after the VAD already ended the turn. Idle commits log `Murf text held for 0.8s ...
  committing it` at info, so how often it fires shows in the logs.
- Tests: four in `test_murf_stt.py`, plus `test_murf_stt_turn_end.py` (real service in
  front of the real aggregator and stop strategy, with a control that reproduces the stall).
- ⚠️ Not checked on a real call. Noise or the bot's own echo that Murf turns into text, with
  the VAD silent, would now be committed after 0.8 s and could start a stray turn.

## 2026-12-08: Murf voice defaults to Indian English (`4296dc17`), Live
- **Murf voice locale now defaults to `en-IN`** (was `en-US`), both for new voice settings
  and for agents with no locale saved. It only shapes how English-letter text is spoken:
  Indian-script text (Hindi in Devanagari, Punjabi, Tamil, …) is read in its own language
  by script, which a 7-language Think Gas test call confirmed with no locale set.
- An agent that already saved `en-US` keeps it; change it in the voice settings.
- Tests: `test_murf_tts_service_factory.py` defaults updated.

## 2026-12-08: Murf speech-to-text (Finch-Indic) (`0c9f42b9`), Live
- **Murf is now a transcriber** as well as a voice, on the same Murf API key. Model
  `finch_indic_1.0` (India-hosted), about $0.12/hour of audio.
- **Turns stay ours:** the session runs with `commit_mode=manual`, so Murf never ends a
  turn on a pause; when the local VAD hears the caller stop, Murf is sent `Finalize` and
  returns the turn's transcript. A `KeepAlive` keeps an idle session open.
- Settings per agent: languages (Hindi + English (India) by default, empty = auto-detect),
  transcript script (mixed / native / romanized), format numbers (on), background
  voice cancellation (advanced, off), dictionary word boost (advanced, 0.5). The agent's
  Dictionary words go as keywords. The key travels in the `api-key` header, never the URL.
- **Errors:** a rejected or revoked key (close 4001/4006) reports status 401 and out of
  credit (4003/4005) status 402, so a campaign pauses; both, and a refused setting
  (4002), stop reconnecting. Concurrency limit, idle timeout and Murf-side faults retry.
- Tests: `test_murf_stt.py` (26, incl. a fake Murf server: AudioConfig first, Finalize,
  partial/final, CloseStream, a 4001 refusal reported once without the key).
- Checked against the live Murf API (Murf-TTS Hinglish clip, 9.8 s, 8 kHz): session
  accepted with our settings (`commit_mode=manual`, `hi,en_IN`, keywords); the final came
  254 ms after Finalize, through the service as one finalized Hindi frame; "Polaris" and
  "Manveer" right; a wrong key reported once as status 401 (close 4001), no retries.
  Digits read one by one stayed words ("nine eight वन four…") even with number formatting.
- ⚠️ Not yet tried on a real phone call (real caller audio, noise, latency in a pipeline).

## 2026-12-03: Gemini 4 Live provider; Google Realtime defaults to 3.8, Live
- **Separate provider is now "Gemini 4 Live"** (internal id `gemini_live_38` unchanged, so
  saved agents keep working). Default model `gemini-4-live`; `gemini-3.8-live` still
  selectable. Fast mode only (no `thinking_level`), which Google documents as keeping
  3.8's turn lifecycle and blocking tool calls.
- **Fix: `gemini-4-live` sat silent.** pipecat treats only major version 3 as "Gemini 3",
  so 4.x fell back to 2.5 behaviour (no realtime nudge after the greeting, padded seed,
  compaction off). The 3.8 service now counts 3.x and newer as 3.x.
- **Fix: several parts in one Gemini message.** 4 Live can send several audio parts per
  message; pipecat played only the first. Each part is now handled.
- **Google Realtime defaults to Gemini 3.8 Live** (as upstream #833), 3.1 still selectable.
  Any 3.8+ model there now runs on the 3.8 service, so its tools are declared blocking
  (before, 3.8 typed into Google Realtime answered without waiting for tool results).
- Tests: 21 new (`test_gemini_4_live.py`); the Gemini flow tests re-run as `gemini-4-live`
  pass (greeting, tools, reconnect, refused resume, compaction, audio format); full
  suite 8,415 passed, 3 known-flaky failures (loop lag, OpenAI Live end node, MiniMax).
- ⚠️ No real Gemini 4 Live call yet (Hindi/Hinglish quality, tool calls, latency).
- Checked on prod 2026-12-03: every saved Gemini setting names its model (3.8 provider:
  1 agent version + org default on 3.8; Google Realtime: 3 on 3.1), so no existing agent
  changes model.

## 2026-12-02: Merged Dograh v1.50 (Checkpoint D, part 2), Live (deployed 2026-12-02)
Deployed 2026-12-02 ~21:22 (api + ui) at `472bc5f8`; health 1.50.0; the 4 migrations ran
with no errors. Live data checked: 38/38 tools in the new message format (no old fields
left), greeting settings 58 on / 16 off / 162 unset→off, "Transfer To Agent" →
`start_greeting`. Backup `~/backups/pre-v1.50-deploy-20261202-2111.dump`; rollback
images `:rollback-v149`.
- **Post-deploy test calls, passed:** Vectus Customer Care (1367): Gemini 3.8 moved to
  Main Agenda and called `vectus_tank_lookup` (HTTP 200) and spoke the result correctly,
  so the 3.8 tool path is confirmed live. Real Spaces outbound (1365): greeting, then the
  new 3-second nudge ("Hello, ji? Aap line pe hain?"), then normal conversation; Real
  Spaces inbound (1366). VoiceLink in and out. No errors in the logs since the deploy.
  ⚠️ Not yet called on v1.50: Think Gas, an agent with a Sarvam voice.
Branch `upgrade/dograh-v1.50`; pipecat 1.12 → 1.15 (d03e2292). API + UI deploy;
four migrations: `c82d4f6a9b10` (tool messages), `d6a83e2b19f0` (index),
`e5d1a7c3b902` (ours, greeting setting carry-over), `f7c2e9a1d4b8` (ours,
agent-transfer `play_greeting` → `greeting_mode`: upstream changed the field with
no migration, so an old "Transfer To Agent" tool failed v1.50's validation).
- **New greeting engine (upstream), "option A" (user's choice):** each agent keeps
  its greeting-interrupt setting, carried from our `allow_interrupt_greeting` into
  upstream's `allow_greeting_interrupt` by `e5d1a7c3b902` (new agents: off, as
  before). Normal agents with a protected greeting no longer drop what the caller
  says during it: it is answered right after. Interruption needs 2+ words on
  normal agents (`greeting_interrupt_min_words`); Gemini/realtime agents use the
  provider's own speech detection. The old field stays accepted but hidden.
- **Upstream features:** tool messages (a line when a tool starts, "still
  checking" variants when slow; old per-tool messages converted by
  `c82d4f6a9b10`), early caller speech kept during call opening, faster opening,
  3-second nudge after a silent greeting, spoken tool calls / model control text
  caught before TTS, agent-transfer greeting mode + introduction, transcriber
  settings follow an agent handover, post-call steps retried individually,
  Deepgram Flux voices, wider Sarvam v4 voice list, WhatsApp inbound calling.
- **Kept / adapted for BotrixAI:** Sarvam defaults (bulbul:v4-flash,
  simran_enhi_customer, our list first); Soniox keeps its language list across
  a handover (upstream's delta would wipe it); post-call job also retries the
  wallet charge and Webhook Sync follow-up (PBX write-back still last); our
  voices keep the `<function=...>` tag filter; handler-tool sync and the
  in-product assistant write the new tool-message format; pins kept
  (google-genai 2.24.0, Langfuse 3.9.3); aiohttp 3.14.4, sentencex 1.0.32,
  speechmatics-agent-stt 0.3.0, h2 added.
- **Bugs the merge would have shipped, fixed (each has a test in
  `test_v150_botrix_merge.py` or its own file):** Gemini 3.8 tool results used
  pipecat's old signature (every 3.8 tool call would fail); Inworld Realtime
  context and readiness hooks (every turn would fail / calls hung up at
  connect); Smart Turn override called a renamed pipecat method (Real Spaces);
  Anthropic and Inworld called a now-async pipecat method; Soniox `push_error`
  dropped pipecat's new `category` (out-of-credit stopped pausing campaigns);
  the engine's realtime greeting check still read the old field; Sarvam LLM got
  upstream's spoken-tool-call guard; two call-report log lines lost their
  traceback (`exc_info=` under loguru).
- **3-second nudge after the greeting kept as upstream (user's choice, 2026-12-03):**
  a caller silent for 3 s after the greeting is asked "are you still there?", and
  after another 3 s of silence the bot says goodbye and hangs up (~6-8 s total);
  once the caller has spoken, the agent's own idle timeout applies again.
- **Rollback without losing calls (tested):** while v1.50 still runs, `alembic
  downgrade` to `e5d1a7c3b902`, `d6a83e2b19f0`, `c82d4f6a9b10`, `b3c1d9e4f7a2` (in that
  order), then switch the images back. Tools come back byte-for-byte; agents keep
  the harmless new greeting key and v1.49 reads its own field. Restoring the backup
  stays the last resort.
- ⚠️ pipecat now treats Sarvam `bulbul:v4-flash` as supporting pitch/loudness
  (from Sarvam's docs; we had found otherwise): check one real Sarvam voice call.
- Tests: backend 8,386 passed (known flakes: loop_lag, OpenAI Live end-node,
  MiniMax cache, tool-message variants: all also flaky on clean upstream);
  UI 785 passed; tsc/eslint clean; upstream's own v1.50 tests run against this
  code: every failure is a deliberate BotrixAI difference.
- **End-to-end (2026-12-03):** real v1.49 image seeded with every old tool-message
  and greeting style, upgraded by the real v1.50 image: 36/36 conversions correct;
  15/15 call checks (greeting ON cut, OFF played then answered, converted tool
  message spoken, end call, all post-call steps). Logged-in browser on the built UI
  image: 13 screens OK, one greeting switch. **Prod copy (dump of 2 Dec 18:13):**
  all 38 tools and 236 agent versions converted correctly (58 on / 16 off / 162
  unset → off; 17 old HTTP messages were all blank; no audio messages); 40/40 agent
  service builds; all 8 cascaded agents greet, hear and reply; every agent's
  post-call job completes (extraction on Vectus Prod and Testing, WhatsApp rules
  evaluated). ⚠️ Live Gemini 3.8 (Think Gas, Vectus CC): connects and speaks in
  ~3 s, no errors, but text-only test turns never reached a tool; confirm the tool
  path with a real Vectus tank question after deploy.

## 2026-12-01: Merged Dograh v1.49 (Checkpoint D, part 1), Live (deployed 2026-12-02)
Deployed 2026-12-02 (api + ui) at `bb0dc1d9`, pipecat 93f62ca9; health reports 1.49.0.
The 4 migrations ran on prod with no errors: 15 provider connections and 13 named
model configurations were created. Pre-deploy backup: `~/backups/pre-v1.49-20261202-1228.dump`.
- **New model settings (upstream):** API keys are saved once as **provider
  connections**; model setups become **named configurations** that agents pick
  or inherit from the organization default. New **LLM fallback** (a backup model
  takes over if the main one fails), version names and history for published
  agents, Gemini as the QA model, Deepgram TTS speed, model-aware temperature.
- **⚠️ Data migration:** on deploy, every organization's and agent's saved model
  settings are converted into connections and named configurations
  (`b3c1d9e4f7a2`). The old settings stay on each row, so a rollback still works.
  Tested on a copy of the prod database first; identical results.
- **All our providers carried over:** Anthropic, Inception, Gemini 3.8 Live,
  Inworld Realtime, Boson Higgs, Murf, Vartaloop, Rumik, Vakyam, Soniox, 60db and
  Hopper. Gemini 3.8 Live and Inworld Realtime are their own connection types, so
  they need their own saved key (the migration creates them from existing agents).
- **Kept from our fork:** Inworld Realtime's own transcriber and voice (realtime
  setups keep STT/TTS only when Inworld's source is "custom", in the call, the UI
  and the migration); Anthropic and Inception still send no temperature; field
  labels, show-when rules and titled sections in the settings form; Vartaloop's
  language/gender voice labels; ambient sound and noise-reduction settings; our
  bad-key wording detection and telephony-outage counting for campaign pauses;
  managed SIP stays off; the in-place pre-call context update.
- **Campaign provider-error pause:** our port is replaced by upstream's final
  version of the same change (#882), with our additions kept. The hook is now
  attached by the service factories to every STT/TTS/LLM/realtime service a
  call builds (fallback and per-agent models included). The campaign-running
  check moved inside `dispatch_call`; a contact deferred before its call record
  exists now goes back in the queue.
- **Gemini Live compaction** (off on prod) runs once the bot's audio finishes,
  not only at turn end, so it still happens under v1.49's playback-aware
  node transitions and never drops a deferred transition.
- **Branding:** new screens and docs say BotrixAI, including the managed
  provider's title and the connections the migration and sign-up create
  (BotrixAI, Vartaloop, 60db, Gemini 3.8 Live).
- Tests rewritten for the new catalog: Soniox and Gemini 3.8 settings now go
  through `/model-connections` (`test_fork_provider_settings_catalog.py`), and
  Inworld's own STT/TTS through the new resolver. Known leftovers:
  `test_end_node_keeps_live_open_until_last_audio_reaches_caller` (fails on clean
  upstream too) and timing flakes in `test_answer_supervisor_late_speech`.
- Tests: backend full suite, UI 735 passed, type check and lint clean.
- **Pre-deploy deep test (2026-12-02),** on a copy of prod data in the real image,
  isolated from the internet: migration identical in-image; all 21 agent versions
  build their services (phone + browser); 48 API reads OK; simulated call on all 8
  cascaded agents (greeting, caller turn, LLM reply, hangup, extraction, conditional
  webhooks, client webhook queued); new screens checked in a browser as a real user.
  ⚠️ Live: Gemini 3.8 Live opened and spoke for Think Gas (en-IN) and Vectus
  Customer Care (hi-IN) through the new code.
- **Post-deploy test calls (2026-12-02), all passed:** VoiceLink inbound + outbound,
  Vectus Customer Care (Hindi, tank details), Real Spaces (outbound + inbound), Think Gas
  on Gemini 3.8 Live (language switch, step-by-step questions, ~1.5 s replies); the Models
  and Providers pages load. ⚠️ A real campaign has not been run on v1.49 yet.
- ⚠️ Known cosmetic issue: in Real Spaces call 1360 one bot line carries an earlier
  timestamp in the saved transcript than when it played; the call itself was fine.
- Fixes from that test: the Models page said "Dograh mode", and migrated
  connections were named "Openai" / "Azure 2"; they now read BotrixAI, OpenAI,
  Azure OpenAI, ElevenLabs and so on.

## 2026-12-01: Vartaloop Expressive voices and phone audio format, Live (with v1.49, 2026-12-02)
- **Voice dropdown shows language and gender** for every Vartaloop voice, e.g.
  "Saanvi · Hinglish · Female", "Anagha · Marathi · Female",
  "Becca · English (US) Expressive · Female". The saved value is still the plain id
  (`saanvi`), so existing agents are unchanged. Done with a generic `option_labels`
  map on the schema field that the settings form now reads; any provider can use it.
- **319 English (US) Expressive voices** (`x_becca`, `x_stanley`, ...) added to the
  voice list. They read mood and sound tags such as
  `<warm>...</warm>` or `<laughs>` when the agent's prompt asks for them; our
  filter only strips `<function=...>` tags, so these reach Vartaloop. The tags also
  show in transcripts and are billed as characters.
- **New "Audio format" setting:** `pcm16` (24 kHz, 12 paise per 1,000, the default and
  what every saved agent keeps), or `mulaw` / `alaw` (8 kHz phone audio, 10 paise),
  decoded back to PCM in the connector (audioop-lts, already pinned). For phone
  calls only.
- API and UI deploy (the UI change is only the expressive voice labels), no migrations.
  ⚠️ μ-law/A-law and the expressive voices not yet tried on a real call.

## 2026-12-01: Vartaloop settings brought up to date, Live (with v1.49, 2026-12-02)
- **Speed works again.** Vartaloop honours `speed` since 18 Nov (and since 30 Nov
  over a voice's built-in pace); the setting no longer says "No effect".
- **Voice list** now matches docs.vartaloop.ai/voices: Hinglish `charu`, `bela`,
  `barun` added, plus the 20 Marathi (alpha) voices. 70 voices in all. The 319
  English (US) Expressive `x_` voices are left out but can be typed in.
- **Number reading** gains `auto` (decides per sentence; Vartaloop's default for Marathi).
- Settings only; the connector already sends these fields. API deploy (UI rebuild
  optional: only the generated types changed). ⚠️ Marathi voices and `auto` not yet
  tried on a real call.

## 2026-11-24: Upstream PR dograh-hq/dograh#1006 review fix (`a66573a6`), Live (with v1.49, 2026-12-02)
- The AI reviewer on our upstream PR #1006 found that a non-finite usage value
  (`inf`) would crash the export or write invalid JSON, dropping a whole batch of
  trace steps. Usage enrichment now ignores such values and can never break the
  export. Edge case only; no effect on normal calls. API-only, no migrations.

## 2026-11-24: Voice and transcriber costs in Langfuse (`ad90fce6`), Live
- **Langfuse can now price TTS and STT.** Voice steps send their character count
  and transcriber steps their audio seconds as Langfuse usage (`characters`,
  `seconds`), added when traces are exported (`langfuse_usage.py`). Costs appear
  once a Langfuse model definition with a `characters` or `seconds` price
  matches the model name. Realtime providers (Gemini Live, Inworld Realtime) are
  not covered.
- **Murf and Vartaloop showed `model: unknown`** in traces, so no price could
  match. Murf now reports its model (`falcon-2`), Vartaloop `vartaloop-tts`.
- **60db reported its transcriber seconds only when a call ended**, too late to
  land on any transcriber step. It now reports them with each final transcript,
  as the built-in transcribers do.
- API-only deploy, no migrations. **Deployed 2026-11-24.** Verified on a real call:
  the Murf greeting's `tts` step showed `characters: 107` and cost $0.00107 with a
  Langfuse model `(?i)^falcon-2(\.1)?$` at $10 per 1M characters. A Langfuse price
  only applies to traces that arrive after it is created. ⚠️ STT `seconds` cost not
  yet checked on a trace.

## 2026-11-21: Campaign Stop button fix (`2250f227`), Live (with v1.49, 2026-12-02)
- **Stop campaign returned "Internal Server Error".** The campaign *was* stopped
  (state set to cancelled first); only the reply failed. Upstream v1.48 made
  `_build_campaign_response` async and our own Stop route still called it without
  `await`. Fixed, with a route-level test (the old tests only covered the service).
  API-only deploy, no migrations.

## 2026-11-20: Merged Dograh v1.48 (Checkpoint C, part 2), deployed (api + ui)
- **Deployed to prod 2026-11-20 ~15:35 UTC** from branch `upgrade/dograh-v1.48`
  (health 1.48.0). DB backup `~/backups/pre-v1.48-20261120-1521.dump`; rollback images
  `dograh-local/dograh-api:rollback-v146` / `dograh-ui:rollback-v146`. Migrations
  c4e21b7f80a9 (agent 5's live version: provisional_vad → default), 6d7b40a9c2e1,
  3a7b91c5d402 applied. Live-tested: Flux turn start, Gemini 3.1 + 3.8 with node
  transitions, VoiceLink in/out, MCP, greeting barge-in on Gemini and cascaded over
  the phone, and a 2-number VoiceLink campaign (dial, no-answer, retry scheduled).
  - Greeting barge-in can't be tested from a browser without headphones: the
    browser's echo cancellation silences the caller's mic while the bot speaks
    (measured: caller 0.002 RMS vs bot 0.15 during the greeting).
  - New end-to-end test `test_greeting_bargein_e2e.py` (cascaded, Flux-style,
    switch off).
- `6543888b` Merged upstream **v1.48** (pipecat ~1.10 → 1.12, FastMCP 3 → 4, MCP 1 → 2) on
  branch `upgrade/dograh-v1.48`.
- **New from upstream:**
  - **Campaign traffic splits** (A/B between agents or versions) and workflow
    version links.
  - **Speech caching** for MiniMax TTS (per agent, off by default).
  - **Call events export to BigQuery** (org setting).
  - **Transfer introduction** for Twilio transfers (off by default).
  - MCP tools `list_calls` and `get_call_transcript`.
  - Agent-to-agent handoff keeps the earlier conversation; hang-up during call
    setup no longer leaks an agent worker.
  - Deepgram Flux language hints; Cartesia sonic-3.6 default; form-encoded HTTP
    tool bodies; Prometheus metrics (off unless `ENABLE_PROMETHEUS_METRICS=true`).
- **Kept our way:**
  - Our **Soniox** and **Hopper** (upstream added its own of both; ours are
    supersets). Upstream's duplicate copies were removed.
  - **Gemini Realtime** default stays 3.1; **Gemini 3.8** stays its own provider.
  - **Greeting:** the caller stays muted until the greeting ends unless the
    start node allows greeting interruption. With the switch on, upstream's
    two-word barge-in applies; realtime (Gemini) greetings stay interruptible too.
  - **Empty-turn recovery:** ours, switched per agent. pipecat 1.12's own
    recovery is turned off so a cough gets one "please repeat", not two.
  - Campaign health counts every finished call, successes included.
  - MinIO image `quay.io/minio/minio` (upstream moved to its own build).
  - langfuse 3.9.3, google-auth 2.58.0, default Sarvam model `sarvam-105b`.
- **Changed on purpose:**
  - **Turn start:** the two-word minimum now applies to Deepgram Flux, Cartesia
    ink-2 and Soniox turn detection too (upstream #832). The UI note saying
    those transcribers decide the turn start was removed.
  - **Call screening:** the answer supervisor hears the pickup while the
    greeting plays (upstream #790).
- **Pins moved** (forced by pipecat 1.12 / FastMCP 4): fastmcp 4.0.10, mcp 2.3.0,
  aws-sdk-bedrock-runtime 0.9.0 + smithy/awscrt, sentencex 1.0.31, tzdata 2026.4.
- Tests: 6009 passed. Not ours: the Windows-only loop-lag test, upstream's
  OpenAI Live end-node test (fails on clean upstream too), two timing flakes.
- ⚠️ Not tested on real calls: everything above. Test calls must include a
  campaign, a greeting barge-in agent, a Flux/Soniox agent and an MCP client.

## 2026-11-20: Merged Dograh v1.47 (Checkpoint C, part 1), Live (deployed with v1.48)
- `768471ff` Merged upstream **v1.47** (pipecat 1.7 → ~1.10) on branch `upgrade/dograh-v1.48`.
- **New from upstream:**
  - **Transfer a call to another agent** (new "saved agent" transfer tool).
  - **Answer supervision** before the agent speaks (voicemail / screening).
  - **Exotel** telephony provider and **Speechify** voice.
  - **Campaign dispatcher rebuilt** for higher concurrency (parallel setup, claims
    that survive a crashed worker, recovery of calls with no callback).
  - Run id and provider call id available to tools (`initial_context`).
  - Gemini Live: mute sends silence, fresh-session fixes after a reconnect.
- **Kept our way:**
  - Separate **Gemini 3.8** provider; our Gemini compaction and refused-resume
    reconnect sit on top of upstream's Gemini fixes.
  - Caller-ID pool: one channel per live call, reserved and released per call.
  - Pause/stop takes effect before every dial; provider 401/402/403 pauses the
    campaign; only telephony outages count toward the failure rate.
  - Campaign health counted once at pipeline finish, never from carrier callbacks.
  - max_concurrency above the caller IDs' channels is still refused (400).
  - Webhook Sync lead updates, continuous campaigns, wallet.
- **Changed on purpose:**
  - **Turn start:** Deepgram Flux, Cartesia ink-2 and Soniox (with its turn
    detection on) now decide when the caller starts, as upstream does; mixing
    them with our 2-word rule could leave a turn that never ends. Other
    transcribers keep the 2-word rule. A note under "Turn start strategy" says so.
  - A missing telephony setup leaves Webhook Sync leads **queued** (called once
    fixed) instead of marking them failed.
  - Providers with no caller IDs can now dial campaigns.
  - Deepgram: our reconnect wrapper removed; pipecat now does the same.
- **Bugs the merge would have shipped, fixed before deploy:**
  - The API wouldn't start (Soniox and Rumik imports) and the image wouldn't build.
  - Every call would break before the greeting finished (greeting-interrupt check).
  - Deepgram and Sarvam transcription couldn't connect.
  - A muted caller's speech could replay to Gemini after a compaction reconnect.
  - A caller-ID channel leaked when setup failed before its mapping was saved.
  - A timeout-only telephony outage never paused a campaign.
- Tests: 5,050 backend tests pass (one Windows-only timing test aside), all UI
  tests pass; 16 new dispatcher tests for our campaign behaviour.
- ⚠️ Not yet tested on real calls: everything above. Deploy waits for v1.48.

## 2026-11-19: Upgraded to Dograh v1.46 (Checkpoint B), live
- `6e7ffdd4` Merged upstream **v1.45** (pipecat 1.5 → 1.7). `58666050` merged
  **v1.46**. `e7898766` build fixes (OpenCV 4.14 pin, five new pins, Linux
  lockfile).
- **New from upstream:**
  - **Call dispositions:** business outcomes per agent, mapping to your own codes.
  - **Telephony:** SIP trunks, setup checklist, and inactive configurations.
  - **Pre-call fetch** can be limited to inbound or outbound calls.
  - **Tools:** URL path parameters and nested JSON bodies.
  - **Noveum** tracing node.
  - **Termination funnel**, so call endings are recorded in order.
  - **Gemini 3.x** no longer gets a "nudge" after a tool result, which used to
    make the bot cut itself off.
- **Kept our way:**
  - Preset tool values beat the AI's values, so the caller's real number wins.
  - Dograh-managed SIP stays **off** unless `MANAGED_SIP_PROVISIONING_ENABLED=true`.
  - Campaign failures are counted once per call, never from busy or no-answer.
  - A rejected provider key still ends the call.
  - Gemini Live keeps the bot's words beside a tool call when reseeding.
  - langfuse stays on 3.9.3.
- **Bugs the merge would have shipped, fixed before deploy:**
  - Soniox couldn't connect.
  - Every call crashed when ending.
  - The API wouldn't start (VoiceLink/TATA spec).
  - Custom Tools got switched off on saving preferences.
  - VoiceLink/TATA calls were missing from call-history filters.
  - Agent settings validation broke.
- **Data migrations:** Gemini 2.5 → 3.5 Flash (changed 0 rows; none in use),
  telephony inactive flag, trunks, pre-call fetch mode. DB backup taken first:
  `~/backups/pre-v1.46-20261119-1617.dump` on the VM.
- Live-tested: Gemini 3.1 with a tool, Gemini 3.8, VoiceLink in/out, Soniox.
  ⚠️ Not tested: a campaign on a rejected key.

## 2026-11-19, live (api + ui)
- `4a45f0f5` **"Hire an Expert" renamed "Build My AI Agent"** in the sidebar
  button, the agent-builder nudge ("Our team builds it for you") and the
  billing message.
- `4a45f0f5` **Lead email subject** is now `BotrixAI Voicebot Lead – Build My AI Agent: <company>`
  (or `– Enterprise: …`). It was `[BotrixAI lead] …`.
- **Ops (no code), live:** SMTP set up on prod with Zoho (`smtp.zoho.in`, 465, SSL,
  from contact@botrixai.com). Lead emails go to contact@ and jatin@botrixai.com
  (`LEADS_EMAIL`), and Webhook Sync alert emails now go out too. Tested with a
  real form submission.
- **Ops (no code):** checked Langfuse's v4 migration. Nothing left to do; the
  "Action needed" banner clears by itself after 20 Nov.
- **Shelved, not committed:** the live-transcript spacing fix ("Prag ati" → "Pragati")
  for realtime agents. The patch is in `Desktop\dograh_shelved_2026-11-19`.

## 2026-11-18: Upgraded to Dograh v1.44 (Checkpoint A), live
- `e89207d7` Merged upstream **v1.43**. New run-creation flow; our Gemini Live
  fixes kept.
- `bc6ed9ad` Merged upstream **v1.44**. Added the **Atlas Cloud** (LLM) and
  **LMNT** (TTS) providers; moved the call-rate limiter; VoiceLink and TATA
  updated for the new phone-number check.
- `cdc06738` Kept TURN on by default (upstream's default would have switched it off).
- Live-tested: VoiceLink inbound and outbound, editor test call, realtime agent.
- ⚠️ Not tested: campaigns / Webhook Sync, website widget.
- Rollback images are tagged `dograh-local/dograh-{api,ui}:rollback` on the VM.

## 2026-11-16: Langfuse v4 and lead forms, live
- `bf17646c` **Langfuse v4:** v4 ingestion header; trace links include the
  project (the project id is found automatically); traces are **private by
  default**, with a per-org "Public trace links" switch. 628 old links were
  rewritten.
- `99802462` Call details (trace name, session and so on) now show on every
  step of a Langfuse trace.
- `e791adb6` **Hire an Expert / Enterprise forms** now email the team instead of
  going to Dograh. Toasts are accurate, and the phone field defaults to the
  visitor's country.

## 2026-11-11 to 15
- `04bdd2dc` `7b028bad` `da98805c` **Boson Higgs Realtime** speech-to-speech provider.
  ⚠️ It never called tools with real-sized prompts, so it can't be used for
  multi-node agents.
- `eeb36541` Embed: the "Enable Embedding" switch shows and saves correctly.
- `a33548af` **BotrixAI chat widget**: voice and chat on websites. Old Dograh
  embed codes still work. Follow-ups: `4df5d865` (widget calls count as inbound;
  visitors can't set run ids), `6a9daaf7`, `9003b701`.
- `484e5524` Live calls no longer fall back to the editor's sample values.
- `e7499ba1` TURN stays on when only `TURN_SECRET` is set.
- `de4c5c32` **Vartaloop** (renamed from Vartalaap): Indian English voices; the
  speed setting is marked as having no effect.

## 2026-10-29 to 11-07
- `5f56ce11` **60db** real-time transcriber for phone calls. ⚠️ No Hindi/Hinglish
  phone call yet.
- `8daac975` **Vartalaap** streaming voice (Hinglish and English).
- `7ce6ab51` Custom Tools: a refused deploy writes nothing; archived tools don't
  block a name.

## 2026-10-22 to 23: Inworld Realtime and Sarvam
- `a20f55bc` **Inworld Realtime** speech-to-speech provider, plus `508b8b9d`
  (key check), `64f14726` (holds replies; expected words, eagerness),
  `11ee378d` (low-latency, TTS-2 Flash, Soniox STT), `8770439c` (settings
  sections), `ee1d3a71` (our own turn-taking), `faeab406` and `22ddf438` (its
  own tab; pick the transcriber and voice separately), `86ab6857` (masked keys
  saved correctly). ⚠️ No real call recorded yet.
- `60e59f8c` Sarvam transcript style (transcribe / codemix / translit / verbatim).
- `b50fd512` Sarvam **bulbul:v4-flash**; deprecated bulbul:v2 moved to v3.
- `53173626` Custom Tools: env-var buttons stay inside the dialog.
- `c660c10e` `c8ae3487` vectus-api: **/products** lookup (bath-ware, household,
  garden), district fallback, Area Manager per product.

## 2026-10-16 to 21
- `27910ac1` **Soniox** transcriber (stt-rt-v5) with per-agent controls. Checked
  against the real API. ⚠️ No full test call yet.
- `cbbb744d` **Campaigns pause immediately** when a provider rejects the account
  (bad key, no credit). ⚠️ No live wrong-key test yet.
- `569cbdd2` **Inception (Mercury)** LLM. Live-tested: fast, but once invented a
  number, so not for Vectus.
- `196d0b5a` `825668ef` `0e5b7c9a` `d4bcf02e` **Ambient sound**: plays only while
  the caller waits, stops the instant the bot speaks; settings redesigned.
- `e45b3156` **Anthropic (Claude)** LLM provider. ⚠️ Not tested on the real API.
- `13738bce` **Turn-taking upgrade**: Silero v6.2 VAD, interrupts need 2 words,
  turn-end fixes, recovery from empty turns.
- `0af54078` Per-agent **Background Noise Reduction** (RNNoise), off by default.
- `b0d46a7f` **Murf** (falcon-2) voice. ⚠️ Hindi voices and latency untested.
- `98ddf567` OpenAI-compatible routers that refuse the model list are accepted.

## 2026-10-09 to 14
- `9662ed56` Gemini 3.8: short backchannels ("haan", "ok") no longer cut the bot off.
- `e4a5f7d0` Per-agent "Allow Interruption During Greeting".
- `12889f59` Editable base URL for Hopper.
- `fa9714cd` Gemini 3.8: per-agent turn-end silence.
- `ae853e60` `759df310` `5af1a611` `eb7a3cd4` vectus-api: **tank lookup** from
  Vectus's tank sheet, tuned on real calls.
- `636358bc` `bd9cadbf` vectus-api: area managers from the live Mavis table.
- `92ea7a40` `a0659655` Webhook Sync translates CRM values before storing and calling.
- `f898961c` Gemini Live: tool history sent as text on reseed.
- `df69463a` Extraction reads a JSON reply that is missing its closing braces.
- `e3dcf8ca` **Sarvam STT** on saaras:v4 (keyterms, finalized transcripts).
- `ef3d9038` Transfers: choose how the number is sent (keep a landline's 0).
- `362ea3e3` Editor badge links to our site.

## 2026-10-01 to 07
- `c258326a` Superadmin can invite people into existing organizations.
- `4cf46216` `6bbe92bf` Each domain (admin / app / client dashboard) keeps to its
  own users.
- `434fe819` `684828ee` `d89af84e` Webhook Sync: "Only keep mapped fields",
  phone preview, LeadSquared URL check.
- `bf669648` Gemini Live reconnects fresh when Google refuses a resume. ⚠️ Not
  tested against a real drop.
- `ef242b46` `da222c79` Scout: the pending action is never hidden; replies can be stopped.
- `e96e3f1b` Post-call QA uses the agent's endpoint and credentials.
- `bb3b71ae` `1c732836` `d526f264` **GPT-6 / Bedrock Luna** support for agents
  and Scout.
- `86904d7b` `decb5c41` **Webhook Sync phases 2–4**: leads dashboard,
  auto-calling, CRM callbacks, alerts.
- `d4030c75` Sarvam: sarvam-30b replaced, sarvam-105b-conversations added.
- `ccf76b0e` **Hopper** LLM (Gemma 4 31B).
- `c535bd4a` Gemini Live opens silently after a recorded greeting.
- `47a96244` **Gemini 3.8 Live** as its own provider; fixes deafness after node
  transitions.
- `662d146f` `af15648a` **Conditional Webhook** node, with each send's outcome
  in the run report.
- `bc55edf3` Code Editor renamed **Custom Tools**; each org can show or hide it.

## 2026-09-25 to 30
- `d2f5b40d` `02d1075a` Every Python package pinned after a rebuild broke Gemini
  Live (google-genai 2.24.0).
- `09d66aeb` `e06d3ef1` Phone-number formatting in templates (`digits` / `phone_digits`).
- `0dbc1d62` `5b391b98` `e710d895` `934d9a61` `7d6f188b` `7dc6f5bc` TATA
  SmartFlo fixes and an API-token login option. ⚠️ Not tested against real SmartFlo.
- `914715ea` **Webhook Sync phase 1**: receive CRM leads over a webhook.
- `adf7e968` `f72c3105` Channels per phone number for concurrent campaign calls.
- `18a6317f` Voice-prompting guide: section order, exit conditions, closing rules.
- `6de43eec` **Stopped routing users and data to Dograh** (docs links, leads, PostHog).
- `12df6f25` VoiceLink: unanswered calls show as "no-answer".
- `a66dd0ba` Gemini Live: old connections no longer trigger reconnects.
  (`02193def` was reverted in `fb18088b`.)
- `d47c7711` `a29bfb1c` **vectus-api** area-manager lookup, replacing knowledge-base
  answers (which invented numbers).

## 2026-09-15 to 22
- `21852039` VoiceLink: echo the offered subprotocol on inbound.
- `67b70c37` **Prepaid wallet billing**: per-minute, pulse and per-call.
- `42ce33c1` **Per-call reports, client KPI dashboard, phone masking**.
- `7dc69c4f` Code Editor hidden from client dashboards.
- `dc944a95` **TATA SmartFlo** telephony provider.
- `b4315db7` `4721ae7c` Gemini Live refreshes the session to cut audio-history cost.
- Docs white-labelled as BotrixAI (`e2740fcd`, `c6f806ea`, `4e07ad82`,
  `ec9c977e` and others), with VoiceLink docs added (`2c646d67`).
- `9bb878a6` `bcfe6b1d` `b3f45afb` Product and widget say BotrixAI; the code
  keeps the Dograh names.
- `6343c729` Custom tools get the workflow id they run under.
- `c063b506` Support chats no longer go to someone else's inbox.
- `f0aad75a` Code Editor: closed two ways one org could reach another's.
- `74c39f85` `1675fad2` **Code Editor**: custom Python tools, written and run on
  the platform.
- `3907bb8d` `36da5003` `293796cc` `37c99343` Scout edits one node or file in
  place and works in the Code Editor.
- `ebac81f5` `bb7d89ad` `9953b50e` Scout is per-org (off by default);
  oversized results no longer break threads.
- `87501b91` `2aa111cd` `312b1eac` Deploy fixes (MinIO image, source-build detection).

## 2026-09-04 to 13: VoiceLink and Scout
- `8c305bee` **Scout**, the in-editor AI assistant, plus fixes `72d6e6da` to `1c217fcd`.
- `324a3daf` `4435e5b8` `1bd8c975` **VoiceLink transfer** to a human agent
  (confirmed working).
- `701f477c` **Vakyam** voice provider.
- `0fc54191` `7515119c` **VoiceLink** telephony provider (inbound and outbound
  confirmed working).

## 2026-07-20 to 08-15: Fork setup
- `b85611ee` **Rumik Silk** voice provider.
- `e2c74385` `2191d97f` **Stop Campaign** action with a real cancelled state.
- `f317fb5d` Auth page redesign; Overview split by role.
- `ff1c7620` `cb4db2d4` Voice Agents page streaming and report timezone fixes.
- `cd11ff11` `f3fdcfc7` `803c8f0d` `2aa028e7` `69f4ec41` **Superadmin**:
  organization management, cross-org agent browser, impersonation.
- `665b9e23` `09016f2e` `8d4450b3` **Three domains**: admin, app, and
  restricted client dashboard.
- `38c4ce1c` Stack Auth wired into docker-compose.
- `1e1e7bd4` `f0f3461b` `817d579c` `6b76551f` Deploy and certificate fixes.
- `3832af7c` `dc7c3a0b` `e31c98bc` **Rebrand to BotrixAI**, favicon, Super Admin link.
