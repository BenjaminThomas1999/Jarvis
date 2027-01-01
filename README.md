# Jarvis

A local Ollama assistant for Ben and Ella. The CLI and Home Assistant share the same Python conversation engine, tool registry, memory and models. Jarvis responds to requests. It does not patrol the cameras, run scheduled training syncs or start conversations.

## Install on Arch Linux

Unpack the ZIP outside the live repository. Back up local changes first. These commands install into the existing Git checkout without copying any credentials or removing existing files. The tracked code, prompts, models, tests, service template and README will be replaced. Compare customised prompts with the backup.

```bash
# Run inside the extracted jarvis directory
dest="$HOME/.local/share/jarvis"
mkdir -p "$dest"
backup=$(mktemp -d "$HOME/jarvis-backup.XXXXXXXX")
cp -a "$dest/." "$backup/"
printf 'Private backup at %s\n' "$backup"
cp -a *.py jarvis jarvis-server tools prompts models tests systemd requirements.txt README.md "$dest/"
cat .gitignore >> "$dest/.gitignore"
cd "$dest"
chmod +x jarvis jarvis-server
test -x .venv/bin/python || python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
```

Python 3.11+ and a running Ollama service are required. Keep the backup private. The bundled files exclude the original token, voice recording, virtual environment and personal notes. Keep your own home_assistant_api_key.txt at the root with mode 600. Keep jarvis_voice.wav there for the existing optional audio mode. Check git status and tracked secrets before committing.

### Build both models

```bash
ollama pull gemma4:12b
ollama pull qwen4:35b-a3b
ollama create Jarvis-Fast -f models/Jarvis-Fast.Modelfile
ollama create Jarvis-Smart -f models/Jarvis-Smart.Modelfile
./jarvis "What can you do?"
./jarvis -c
./jarvis -v "Which automations are enabled?"
./jarvis --smart "Review my home automation design"
```

The model files set Markdown defaults. Fast uses Gemma 4 12B with a 16,384-token context, a 3,072-token output cap and temperature 0.35. Smart uses Qwen 4 35B-A3B with 32,768 context, 6,144 output and temperature 0.6. These are starting settings for a 16 GB RX 9070 XT and 32 GB RAM. Compare warm requests with Ollama's own metrics. Model swaps and context allocation can dominate latency. Use ollama ps to inspect placement.

Each turn starts on Fast unless you use --smart. Fast can request escalation after gathering evidence. A blank Fast response also escalates. Smart sees the same conversation and tool results. An identical Home Assistant action is suppressed within the turn. The next turn defaults to Fast again.

Text is the default. Rich renders Markdown. In chat use /clear to clear conversational context, /exit or Ctrl+D to finish. Completed turns still enter the journal on exit. Use -o audio for the existing llama-tts and pw-play path. With -v Jarvis enables thinking and prints Ollama's optional thinking stream, tool names and model choices to stderr. This changes latency. -vv adds diagnostic counts. Keep verbose logs private. The HTTP response and saved dialogue omit the separate thinking field.

## Shared memory

The default root is ~/Notes/Memory. Set JARVIS_MEMORY to override it for testing. The supplied Ben and Ella folders stay read only to Jarvis. All writes go into Jarvis/ below the root. Existing empty Markdown placeholders need no migration. The old cache.md is ignored.

| File | Purpose | Budget |
| --- | --- | --- |
| journal.md | One dated summary per answered turn, injected every turn | 3,600 characters including timestamps, oldest lines dropped |
| cache.json | Reusable mappings and procedures proposed, corrected or retired by Fast | 64 records and 32 KiB, at most three matches in context |
| facts.md | Durable shared notes and explicitly qualified recurring patterns | Searchable Markdown plus up to four related lines |
| training.md | Generated running and fitness table | Up to a year queried by default, older saved rows retained |

The journal typically costs around 900–1,300 English tokens, depending on the text. Cache hits mean a shortcut was supplied to the model once during a turn. Internal reliance cannot be observed. Python increments uses at review time and favours frequently used, recently accessed entries. Cached IDs are candidates for live verification. The review prompt asks for three distinct observation days before recording a tentative pattern. This is a model instruction, not a statistical guarantee. Review or correct facts.md directly as needed. Keep hand-written training notes in separate files.

The CLI prints and flushes its answer before calling Fast for memory review, then returns control to the shell. Chat buffers completed turns until exit. HTTP reviews start after 15 minutes of inactivity per conversation, in a separate process. Idle time causes no other model activity. Pending turns are in RAM and can be lost on restart or a crash. Review processes use short batches and locked atomic file replacements. A failed review falls back to brief excerpts. Shared memory is visible to both interfaces and household users. Keep sensitive requests out of the journal by avoiding secrets in questions.

## Home Assistant and server

The HA REST client uses 127.0.0.1 port 8123. Check the permission list in tools/home_assistant.py. It retains the existing mobile_app_* policy and automation/script access. Discover exact IDs, inspect accepted and verification fields separately and check actual state after delayed actions. The built-in notification response cannot establish phone delivery.

Check the current listener and supervisor before switching. Run only one server.

```bash
ss -ltnp 'sport = :8765'
systemctl --user status jarvis-api.service
```

If the current unit launches the repository's jarvis --server, restarting that unit once is enough. For a new dedicated user unit, stop the previous listener first and run the following from ~/.local/share/jarvis.

```bash
mkdir -p ~/.config/systemd/user
cp -i systemd/jarvis-api.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable jarvis-api.service
systemctl --user restart jarvis-api.service
curl -fsS http://127.0.0.1:8765/api/chat \\
  -H 'Content-Type: application/json' \\
  -d '{"message":"Hello","conversation_id":"test"}'
```

For foreground use run ./jarvis-server. POST /api/chat takes message and an optional conversation_id. Reuse the returned ID for follow-ups. The server holds 64 sessions and 12 dialogue turns per session. Requests use fresh workers, so Python tool and prompt updates apply on the next request. Restart after editing server.py or service settings. Rebuild models after Modelfile changes. The API is unauthenticated on loopback. Local processes can use tools and shared memory. Keep the endpoint off the public reverse proxy. Home Assistant with host networking can reach it directly.

## Frigate

Try “What happened near the side door in the last hour?” or “Was Polly in the kitchen this morning?” Jarvis can combine HA states with event times, labels and zone information. Names are classifier guesses. Multiple cameras can show the same event.

- frigate_search queries the Frigate event log via GET /api/events on http://127.0.0.1:5000 by default. Set FRIGATE_URL for another local base URL. Results cover retained events, with a 200-record fetch cap per window. Narrow by camera, zone, label, name, minutes or ISO before. The tool searches detection events, not container diagnostic logs.
- live_seconds opens a temporary subscription to frigate/events on 127.0.0.1 port 1883 for up to ten seconds. Multiple updates per event ID are combined. MQTT cannot recover missed messages on its own. Optional environment variables are MQTT_PORT, MQTT_USER and MQTT_PASSWORD.
- frigate_snapshot reads camera-eventID.jpg or the corresponding clean PNG, PNG or WebP under ~/.homeassistant/frigate/storage/clips (override JARVIS_CLIPS). The service user needs read access. Gemma inspects resized images locally when the model requests clarification. No image is saved to memory. Relevant findings can enter a summary. No RTSP password is needed.

## Running and COROS

On the desktop, initiate authorisation yourself. A browser opens for COROS sign-in and returns to a temporary callback on 127.0.0.1 port 18765. Jarvis never fills login forms or handles challenges. Only the explicit login command may open a browser.

```bash
./jarvis --coros-login
./jarvis --coros-sync
./jarvis "How consistent have my runs been? Am I faster at a similar heart rate?"
```

The optional connection uses the official [COROS MCP OAuth flow](https://github.com/coroslab/COROS-MCP/blob/main/docs/en/developers.md). Tokens live under ~/.config/jarvis/coros outside Git. COROS grants a broad scope. The client restricts remote calls to querySportRecords, queryActivitySummary and queryEvoLab. There is no workout-writing tool. Login is separate from ordinary prompts. Set COROS_MCP_URL only if you need an official regional endpoint.

A running question instructs the model to refresh on demand. Explicit sync bypasses the conversational model. The default lookback is 365 days, queried in 31-day windows. Up to ten missing heart-rate summaries are fetched per refresh when activity identifiers are available. COROS results can be incomplete or differ in format. The parser expects English numbered activity summaries with metric distances. Recognised load and fitness metrics are retained when returned. Check first results against the app. No GPS tracks are stored. A failed connection falls back to saved history.

For reliable backfill, download FIT files from [COROS Training Hub](https://support.coros.com/hc/en-us/articles/25002333092500-Requesting-a-Bulk-Export-of-COROS-Data), extract them into a private folder and run the following.

```bash
./jarvis --import-fit ~/Downloads/coros-runs
```

The importer reads running session summaries only. Matching date, rounded kilometres and min/km are merged, so identical same-day runs can collapse and differences in moving time can produce duplicates. Review training.md after mixing sources. Analysis compares 28-day windows and median pace in five-bpm bands. Account for hills, weather, session type, missing data and sample sizes. These comparisons describe logged training and cannot establish a medical or physiological conclusion.

## Where to change things

| Component | Role |
| --- | --- |
| assistant.py | Dialogue, escalation and the 20-call tool budget |
| cli.py, server.py, worker.py | Terminal, local HTTP bridge and per-request execution |
| settings.py, recall.py | Local defaults, retrieval, review and persistence |
| tools/__init__.py | Ollama schemas and dispatch |
| tools/memory.py, tools/source.py | BM25 Markdown search and read-only project inspection |
| tools/home_assistant.py, tools/frigate.py | HA policy and camera observations |
| tools/coros.py, tools/coros_auth.py | Fitness metrics, FIT import and explicit OAuth |
| tools/web.py | Local SearXNG on port 8080 and web-page extraction |
| prompts/ | Tool-specific instructions and the separate review prompt |

Ask “Show me where Jarvis restricts Home Assistant actions” to exercise source_read. It searches permitted project files with line numbers. It cannot modify files or read arbitrary paths. Do not embed credentials in code or prompts.

Tests run offline against fixtures, a mock Ollama HTTP endpoint, a loopback MQTT test broker and synthetic FIT data. Validate model availability, actual device IDs, Frigate retention, local clip permissions and COROS authorisation on your machine.
