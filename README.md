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

## CodeDiff and file changes

Install the dedicated reviewer as your usual user. It runs in this terminal and does
not change your main Neovim configuration. Use Neovim 0.11 or newer on Linux.

```bash
cd ~/.local/share/jarvis
sudo pacman -S --needed neovim gcc curl
bash scripts/install-codediff.sh
```

The installer verifies the pinned [CodeDiff 4.2.2](https://github.com/esmuellert/codediff.nvim/tree/v4.2.2)
archive and builds its native library locally under
`~/.local/share/jarvis-plugins/codediff.nvim`. Override with an absolute
`JARVIS_CODEDIFF` path to an existing compatible installation including its library.
Review never downloads a plugin. If setup fails the change is cancelled.

Start `jarvis -c` in the project directory. Ask for a complete replacement in one fenced
code block. If the last answer contains exactly one complete top-level block, type
`/replace src/main.rs` at the chat prompt. Paths are relative to the starting directory.
The chat reminder includes the target when Jarvis labels a recognised file.
The command reads the target and previews the block directly, without another model call.
It refuses ambiguous, unclosed or diff blocks. Check for omissions and placeholders.

You can also ask in plain language. The model can request a whole-file replacement,
one exact text substitution or a new file. All three share the same Python approval step.

- The current file is on the left and the proposal on the right. Use `]c` and `[c`
  to move between changes. Press `t` in CodeDiff for inline view and `gt` for the
  full Git-style unified diff and back. Terminals below 125 columns start on the
  unified diff. Check this view for end-of-file newline changes. The baseline
  includes your existing uncommitted work.
- Press `q` to return to Jarvis or `Q` to reject immediately. Closing the viewer alone
  never approves a change. Review uses clean, read-only Neovim buffers backed by
  anonymous Linux memory files via `/proc/self/fd`. No personal plugins or modelines
  run. A missing editor or failed launch cancels the change.
- Type exactly `yes` at the dedicated terminal prompt for that change. A chat message,
  piped data or HTTP field cannot approve a write. A refusal blocks further edits that turn.
- Jarvis rechecks the original file before replacement. It refuses empty results,
  symlinks, hard-linked targets, paths outside the workspace and edits to the memory tree.
  The limit is 1 MiB per UTF-8 file. There is no file deletion, recursive write or shell tool.
- An approved replacement can still remove content. Commit a checkpoint or back up
  untracked files first. Check `git diff -- src/main.rs` and use `git restore -p -- src/main.rs`
  to undo selected unstaged changes. Jarvis never commits for you. Replacement
  preserves ordinary mode bits but may change ownership, ACLs or extended attributes.

Assist workers have no workspace. The dispatcher rejects workspace calls even if a model
requests them. Source inspection remains read-only. This protects workspace edits at the
tool boundary. Jarvis still maintains its own shared memory and COROS credentials.
Check separately what your Home Assistant scripts and automations can do on the host.

## Optional private WhatsApp inbox

This uses an [unofficial Whatsmeow linked device](https://github.com/tulir/whatsmeow).
WhatsApp can restrict unofficial clients. Linking gives the receiver a normal device
session with wider capabilities than the reader. Only pair an account you are
authorised to process locally. Do not share the pairing QR, credentials or database.

### First installation on Arch

Run from your regular CLI account. The installer uses sudo for system setup. Use a
local filesystem with POSIX ACL support. Building requires Go 1.26+ and CGO.

```bash
cd ~/.local/share/jarvis
sudo pacman -S --needed go gcc qrencode acl
bash scripts/install-whatsapp.sh
sudo -u jarvis-wa /usr/local/libexec/jarvis-whatsapp pair
```

On the iPhone, open WhatsApp → Settings → Linked Devices → Link a Device and scan
the QR privately. Clear your terminal scrollback afterwards. Once paired, run

```bash
sudo systemctl enable --now jarvis-whatsapp.service
systemctl status jarvis-whatsapp.service
sudo journalctl -u jarvis-whatsapp.service -n 25 --no-pager
```

Have someone send a harmless test message after the receiver connects, then try

```bash
jarvis --whatsapp
jarvis --whatsapp "What did Ella send me today?"
jarvis --whatsapp --smart "Which requests in the wedding group need a reply?"
jarvis --whatsapp -c
```

The default question covers 24 hours. Use `/clear` to clear follow-up context or
`/exit` to leave chat. Sender matching uses the available contact or display name,
which can change or be spoofed. Check identities in WhatsApp before acting.

### Scope and storage

- The system service runs as `jarvis-wa` and receives new direct and group messages.
  It stores incoming text, media captions, document names and some media type labels.
  It skips history downloads, outbound messages, statuses, identified disappearing
  and view-once content. It does not download media or transcribe voice notes.
  Coverage can be incomplete during outages. Edits and revocations update the local
  copy when the corresponding protocol event arrives. No unread count is inferred.
- The receiver has no network listener or action endpoint. Its application code never
  sends chats, reacts, marks messages read or modifies remote conversations. The
  library still handles protocol acknowledgements and linked-device synchronisation.
  The receiver queries group names. Contact and group labels are best effort.
- The device database under `/var/lib/jarvis-whatsapp/private` belongs to the service
  account. The installing user receives read access to `inbox/messages.db` only.
  SQLite data is plaintext. The receiver prunes message rows older than 30 days
  while running. Group names, credentials and backups have separate lifetimes.
- `--whatsapp` is a separate CLI mode with only `whatsapp_search`, using SQLite
  read-only mode and query-only enforcement. It sends selected text and your question
  to local Ollama at 127.0.0.1:11434 using Jarvis-Fast or Jarvis-Smart. Keep these
  models local. No web, Home Assistant, file tools, shared memory, TTS or saved chat
  history are connected. Messages cannot call actions. CLI scrollback and local
  server logs may still contain private data. Other processes running as your CLI
  account have the same OS read access. The Assist registry has no WhatsApp tool.

### Maintenance

After a receiver code update, rerun `bash scripts/install-whatsapp.sh` and
`sudo systemctl restart jarvis-whatsapp.service`. Pair once per account. To stop
collection, run `sudo systemctl disable --now jarvis-whatsapp.service` and unlink
the device on the phone. Stopping the service leaves the local database on disk.
Avoid switching accounts on an existing inbox. A logout or permanent connection
failure stops automatic retries until you check the linked device and restart.
For offline tests run `(cd whatsapp && go test ./...)`.

## Shared memory

The default root is ~/Notes/Memory. Set JARVIS_MEMORY to override it for testing. The supplied Ben and Ella folders stay read only to Jarvis. All writes go into Jarvis/ below the root. Existing empty Markdown placeholders need no migration. The old cache.md is ignored.

| File | Purpose | Budget |
| --- | --- | --- |
| journal.md | Dated narrative entries grouping related turns, injected every turn | 3,600 characters including timestamps, oldest lines dropped |
| cache.json | Reusable mappings and procedures proposed, corrected or retired by Fast | 64 records and 32 KiB, at most three matches in context |
| facts.md | Durable shared notes and explicitly qualified recurring patterns | Searchable Markdown plus up to four related lines |
| training.md | Generated running and fitness table | Up to a year queried by default, older saved rows retained |

The journal typically costs around 900–1,300 English tokens, depending on the text. Cache hits mean a shortcut was supplied to the model once during a turn. Internal reliance cannot be observed. Python increments uses at review time and favours frequently used, recently accessed entries. Cached IDs are candidates for live verification. Keep hand-written training notes in separate files.

### Long-term facts

The reviewer normally emits no facts. It proposes named properties within topics in
`Jarvis/facts.md`. For example, a primary photo library belongs under photo storage.
A possible future disk purchase, an unsuccessful sync or a light being switched off
belongs in the journal. A reusable light grouping belongs in the cache.

Python checks for a supporting excerpt from a user message and filters common guesses,
changed quantities and dropped negations. A match cannot prove the interpretation is
correct. The recorded time is when the user made the statement. Older information is
marked historical. A tentative pattern requires excerpts from three distinct journal
dates. Review uses the last six entries, so infrequent patterns can be missed.

A correction with the same topic and key updates that entry. The reviewer sees relevant
prior keys. Different phrasing can still produce duplicates. New managed sections have a
`<!-- jarvis:topic -->` marker. Existing free-form notes stay searchable through
`memory_search` and are left outside automatic updates. Only managed rows are
automatically surfaced as related facts. Keep manual entries in separate sections.
No migration or model rebuild is required.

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
