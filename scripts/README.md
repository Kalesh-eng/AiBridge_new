# Running AIBridge on a Mac

One command starts everything, restarts anything that crashes, and starts it all again after you log in.

```bash
cd ~/Desktop/AiBridge/AiBridge_new
conda activate <your AIBridge env>      # once, so setup finds the right Python
./scripts/aibridge.sh setup             # once: finds Python, npm, ngrok, Ollama, Postgres
./scripts/aibridge.sh start             # start everything
./scripts/aibridge.sh status            # check it's all healthy
```

| Command | What it does |
|---|---|
| `start [service]` | start everything, or one service |
| `stop [service]` | stop everything (Postgres keeps running), or one service |
| `restart [service]` | e.g. `restart backend` after applying a patch |
| `status` | each service's health, the ngrok address and the Telegram webhook |
| `logs <service>` | follow a log (`backend`, `frontend`, `ngrok`, `watchdog`, `ollama`) |
| `uninstall` | stop everything and remove the auto-start entries |

Services: `postgres` (Homebrew service), `ollama`, `backend` (port 8888), `frontend` (port 5180), `ngrok`, `watchdog`.

- Runs under macOS launchd: a crashed service comes back within ~10 seconds; everything starts at login.
- The backend waits for Postgres before starting.
- The watchdog runs every minute: restarts the backend if it stops answering for 3 minutes, re-points the
  Telegram webhook at the current ngrok address, and reopens the Ollama app if it was closed.
- The backend runs without `--reload`: after changing code, `./scripts/aibridge.sh restart backend`
  (or set `BACKEND_RELOAD=1` in `~/.aibridge/aibridge.conf`).
- Settings: `~/.aibridge/aibridge.conf`. Logs: `~/Library/Logs/AIBridge/`.
- Don't also run `uvicorn` / `npm run dev` / `ngrok` by hand: the ports would clash.
