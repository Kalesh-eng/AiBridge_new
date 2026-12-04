#!/bin/bash
# AIBridge: start, stop and watch every service on a Mac with one command.
#
#   ./scripts/aibridge.sh setup              find Python/npm/ngrok/Ollama/Postgres once (run inside your conda env)
#   ./scripts/aibridge.sh start [service]    start everything (or one service); restarts on crash and after login
#   ./scripts/aibridge.sh stop [service]     stop everything (Postgres keeps running) or one service
#   ./scripts/aibridge.sh restart [service]  e.g. after applying a patch: restart backend
#   ./scripts/aibridge.sh status             what's running and healthy, ngrok address, Telegram webhook
#   ./scripts/aibridge.sh logs <service>     follow a service's log
#   ./scripts/aibridge.sh uninstall          stop everything and remove the auto-start entries
#
# Services: postgres (via Homebrew services), ollama, backend, frontend, ngrok, watchdog.
# Each runs under macOS launchd with KeepAlive: if it crashes it is started again within ~10 seconds, and
# everything starts by itself when you log in. The watchdog checks every minute that the backend answers
# (restarts it if it hangs) and that Telegram points at the current ngrok address.
#
# Settings live in ~/.aibridge/aibridge.conf (edit freely; run setup again to re-detect). Logs: ~/Library/Logs/AIBridge
# Works with the stock macOS bash 3.2.

set -u
SCRIPT="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
ROOT="$(cd "$(dirname "$SCRIPT")/.." && pwd)"
CONF_DIR="${AIBRIDGE_HOME:-$HOME/.aibridge}"
CONF="$CONF_DIR/aibridge.conf"
LOG_DIR="${AIBRIDGE_LOG_DIR:-$HOME/Library/Logs/AIBridge}"
AGENTS_DIR="${AIBRIDGE_LAUNCH_AGENTS:-$HOME/Library/LaunchAgents}"
PREFIX="com.aibridge"
DOMAIN="gui/$(id -u)"
MANAGED="ollama backend frontend ngrok watchdog"
TG_API="${AIBRIDGE_TELEGRAM_API:-https://api.telegram.org}"

say()  { printf '%s\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
bad()  { printf '  \033[31m✗\033[0m %s\n' "$*"; }
die()  { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

load_conf() {
  [ -f "$CONF" ] || return 1
  # shellcheck disable=SC1090
  . "$CONF"
  : "${BACKEND_PORT:=8888}" "${FRONTEND_PORT:=5180}" "${PG_PORT:=5432}" "${BACKEND_RELOAD:=0}"
  : "${OLLAMA_MODE:=off}" "${NGROK_DOMAIN:=}" "${NGROK:=}" "${PG_FORMULA:=}" "${PG_ISREADY:=}"
  export PATH="$RUN_PATH"
  return 0
}

need_conf() { load_conf || { say "First run: detecting your setup…"; cmd_setup; load_conf || die "setup failed"; }; }

env_value() {  # value of KEY in backend/.env, without quotes
  [ -f "$ROOT/backend/.env" ] || return 0
  grep -E "^[[:space:]]*$1[[:space:]]*=" "$ROOT/backend/.env" | tail -1 | cut -d= -f2- \
    | sed -e 's/[[:space:]]*#.*$//' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e "s/^[\"']//" -e "s/[\"']$//"
}

# ------------------------------------------------------------------ setup
cmd_setup() {
  mkdir -p "$CONF_DIR" "$LOG_DIR"
  say "Detecting…"

  local py=""
  for cand in "${CONDA_PREFIX:+$CONDA_PREFIX/bin/python}" "$(command -v python3 2>/dev/null)" "$(command -v python 2>/dev/null)"; do
    [ -n "$cand" ] && [ -x "$cand" ] && "$cand" -c "import uvicorn, fastapi" >/dev/null 2>&1 && { py="$cand"; break; }
  done
  [ -n "$py" ] || die "No Python with uvicorn+fastapi found. Activate your AIBridge conda env, then run setup again."
  ok "Python: $py"

  local npm node
  npm="$(command -v npm 2>/dev/null || true)"; node="$(command -v node 2>/dev/null || true)"
  [ -n "$npm" ] && [ -n "$node" ] || die "npm/node not found on PATH."
  ok "Node: $node"

  local ngrok domain=""
  ngrok="$(command -v ngrok 2>/dev/null || true)"
  if [ -n "$ngrok" ]; then
    domain="${NGROK_DOMAIN_OVERRIDE:-$(curl -s --max-time 2 http://127.0.0.1:4040/api/tunnels 2>/dev/null \
      | "$py" -c 'import sys,json
try:
    t=json.load(sys.stdin)["tunnels"]; print(next(x["public_url"] for x in t if x["public_url"].startswith("https")).split("://")[1])
except Exception: pass' 2>/dev/null)}"
    if [ -z "$domain" ] && [ -t 0 ]; then
      printf "  Your fixed ngrok address (e.g. fraction-tidy-garden.ngrok-free.dev; empty = random each time): "
      read -r domain
    fi
    ok "ngrok: $ngrok${domain:+ → https://$domain}"
  else
    warn "ngrok not installed: Telegram/WhatsApp won't reach this Mac (brew install ngrok)"
  fi

  local ollama_mode="off" ollama
  ollama="$(command -v ollama 2>/dev/null || true)"
  if [ -d /Applications/Ollama.app ]; then
    ollama_mode="app"; ok "Ollama: the Ollama app (opened at start)"
  elif [ -n "$ollama" ]; then
    ollama_mode="launchd"; ok "Ollama: $ollama"
  else
    warn "Ollama not installed: only cloud AI providers will work"
  fi

  local pg_formula="" pg_isready="" brew
  brew="$(command -v brew 2>/dev/null || true)"
  if [ -n "$brew" ]; then
    pg_formula="$("$brew" services list 2>/dev/null | awk '/^postgresql/ {print $1; exit}')"
    [ -n "$pg_formula" ] && pg_isready="$("$brew" --prefix "$pg_formula" 2>/dev/null)/bin/pg_isready"
  fi
  [ -x "$pg_isready" ] || pg_isready="$(command -v pg_isready 2>/dev/null || true)"
  local pg_port; pg_port="$(env_value PG_PORT)"; pg_port="${pg_port:-5432}"
  if [ -n "$pg_formula" ]; then ok "Postgres: Homebrew $pg_formula on port $pg_port"
  else warn "Postgres: not a Homebrew service; it must be started some other way (port $pg_port)"; fi

  local run_path="" d
  for d in "$(dirname "$py")" "$(dirname "$node")" "$(dirname "$npm")" ${ngrok:+"$(dirname "$ngrok")"} \
           ${ollama:+"$(dirname "$ollama")"} ${brew:+"$(dirname "$brew")"} /usr/local/bin /usr/bin /bin /usr/sbin /sbin; do
    case ":$run_path:" in *":$d:"*) ;; *) run_path="${run_path:+$run_path:}$d" ;; esac
  done

  cat > "$CONF" <<EOF
# AIBridge service settings (written by: aibridge.sh setup). Edit and run: aibridge.sh restart
ROOT="$ROOT"
PYTHON="$py"
RUN_PATH="$run_path"
BACKEND_PORT=8888
BACKEND_RELOAD=0          # 1 = reload on code changes (development)
FRONTEND_PORT=5180
NGROK="$ngrok"
NGROK_DOMAIN="$domain"    # fixed ngrok address, without https://
OLLAMA_MODE=$ollama_mode         # launchd | app | off
PG_FORMULA="$pg_formula"
PG_ISREADY="$pg_isready"
PG_PORT=$pg_port
EOF
  ok "Saved $CONF"
}

# -------------------------------------------------------------- launchd
plist_path() { printf '%s/%s.%s.plist' "$AGENTS_DIR" "$PREFIX" "$1"; }

write_plist() {
  local svc="$1" extra=""
  if [ "$svc" = "watchdog" ]; then
    extra="  <key>StartInterval</key><integer>60</integer>"
  else
    extra="  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>"
  fi
  mkdir -p "$AGENTS_DIR" "$LOG_DIR"
  cat > "$(plist_path "$svc")" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$PREFIX.$svc</string>
  <key>ProgramArguments</key>
  <array><string>/bin/bash</string><string>$SCRIPT</string><string>run</string><string>$svc</string></array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>$RUN_PATH</string><key>AIBRIDGE_HOME</key><string>$CONF_DIR</string></dict>
  <key>RunAtLoad</key><true/>
$extra
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$LOG_DIR/$svc.log</string>
  <key>StandardErrorPath</key><string>$LOG_DIR/$svc.log</string>
</dict>
</plist>
EOF
}

is_loaded() { launchctl print "$DOMAIN/$PREFIX.$1" >/dev/null 2>&1; }
svc_pid() { launchctl print "$DOMAIN/$PREFIX.$1" 2>/dev/null | awk '/^[[:space:]]*pid =/ {print $3; exit}'; }

enabled() {
  case "$1" in
    ollama) [ "$OLLAMA_MODE" = "launchd" ] ;;
    ngrok) [ -n "$NGROK" ] ;;
    *) return 0 ;;
  esac
}

start_one() {
  local svc="$1"
  case "$svc" in
    postgres) start_postgres; return ;;
    ollama)
      if [ "$OLLAMA_MODE" = "app" ]; then open -ga Ollama 2>/dev/null && ok "ollama (app) opened"; return; fi ;;
  esac
  enabled "$svc" || { warn "$svc: not set up, skipped"; return; }
  write_plist "$svc"
  is_loaded "$svc" && launchctl bootout "$DOMAIN/$PREFIX.$svc" 2>/dev/null
  if launchctl bootstrap "$DOMAIN" "$(plist_path "$svc")" 2>/dev/null; then ok "$svc started"
  else bad "$svc failed to start (see: aibridge.sh logs $svc)"; fi
}

stop_one() {
  local svc="$1"
  if [ "$svc" = "postgres" ]; then
    [ -n "$PG_FORMULA" ] && brew services stop "$PG_FORMULA" >/dev/null 2>&1 && ok "postgres stopped"; return
  fi
  if is_loaded "$svc"; then launchctl bootout "$DOMAIN/$PREFIX.$svc" 2>/dev/null; ok "$svc stopped"; fi
}

start_postgres() {
  if pg_ready; then ok "postgres already running (port $PG_PORT)"; return; fi
  if [ -n "$PG_FORMULA" ]; then
    brew services start "$PG_FORMULA" >/dev/null 2>&1
    local i=0; while [ $i -lt 20 ] && ! pg_ready; do sleep 1; i=$((i + 1)); done
    if pg_ready; then ok "postgres started"; else bad "postgres didn't start: tail $(brew --prefix 2>/dev/null)/var/log/$PG_FORMULA.log"; fi
  else
    bad "postgres isn't running on port $PG_PORT and isn't a Homebrew service; start it yourself"
  fi
}

pg_ready() {
  if [ -n "$PG_ISREADY" ] && [ -x "$PG_ISREADY" ]; then "$PG_ISREADY" -q -h localhost -p "$PG_PORT"; return; fi
  nc -z localhost "$PG_PORT" >/dev/null 2>&1
}

services_for() {  # "all" or one name -> list
  if [ -z "${1:-}" ] || [ "$1" = "all" ]; then printf 'postgres %s' "$MANAGED"; return; fi
  case " postgres $MANAGED " in *" $1 "*) printf '%s' "$1" ;; *) die "unknown service '$1' (postgres $MANAGED)" ;; esac
}

# ------------------------------------------------------------ commands
cmd_start() {
  need_conf
  say "Starting AIBridge…"
  local s; for s in $(services_for "${1:-}"); do start_one "$s"; done
  [ -z "${1:-}" ] && { say ""; say "Give it ~20 seconds, then: $0 status"; }
}

cmd_stop() {
  need_conf
  local list s
  if [ -z "${1:-}" ] || [ "$1" = "all" ]; then list="$MANAGED"; else list="$(services_for "$1")"; fi
  for s in $list; do stop_one "$s"; done
  [ -z "${1:-}" ] && say "  (Postgres left running; stop it with: $0 stop postgres)"
}

cmd_restart() {
  need_conf
  local s
  for s in $(services_for "${1:-}"); do
    if [ "$s" = "postgres" ]; then [ -n "$PG_FORMULA" ] && brew services restart "$PG_FORMULA" >/dev/null && ok "postgres restarted"; continue; fi
    if is_loaded "$s"; then launchctl kickstart -k "$DOMAIN/$PREFIX.$s" >/dev/null 2>&1 && ok "$s restarted"
    else start_one "$s"; fi
  done
}

http_code() { curl -s -o /dev/null -m 4 -w '%{http_code}' "$1" 2>/dev/null; }

tunnel_url() {
  curl -s -m 2 http://127.0.0.1:4040/api/tunnels 2>/dev/null | "$PYTHON" -c 'import sys,json
try:
    t=json.load(sys.stdin)["tunnels"]; print(next(x["public_url"] for x in t if x["public_url"].startswith("https")))
except Exception: pass' 2>/dev/null
}

cmd_status() {
  need_conf
  say "AIBridge services"
  if pg_ready; then ok "postgres     running on port $PG_PORT"; else bad "postgres     not answering on port $PG_PORT"; fi

  case "$OLLAMA_MODE" in
    off) warn "ollama       not installed" ;;
    *) if [ "$(http_code http://127.0.0.1:11434/api/tags)" = "200" ]; then ok "ollama       running"
       else bad "ollama       not answering on 11434"; fi ;;
  esac

  local pid code
  pid="$(svc_pid backend)"; code="$(http_code "http://127.0.0.1:$BACKEND_PORT/docs")"
  if [ "$code" = "200" ]; then ok "backend      running (pid ${pid:-?}) http://localhost:$BACKEND_PORT"
  elif [ -n "$pid" ]; then warn "backend      starting or stuck (pid $pid, http $code): $0 logs backend"
  else bad "backend      not running: $0 logs backend"; fi

  pid="$(svc_pid frontend)"; code="$(http_code "http://127.0.0.1:$FRONTEND_PORT/")"
  if [ "$code" = "200" ]; then ok "frontend     running http://localhost:$FRONTEND_PORT"
  elif [ -n "$pid" ]; then warn "frontend     starting (pid $pid)"
  else bad "frontend     not running: $0 logs frontend"; fi

  if [ -n "$NGROK" ]; then
    local url; url="$(tunnel_url)"
    if [ -n "$url" ]; then ok "ngrok        $url"; else bad "ngrok        no tunnel: $0 logs ngrok"; fi
    local token; token="$(env_value TELEGRAM_BOT_TOKEN)"
    if [ -n "$token" ]; then
      local info; info="$(curl -s -m 5 "$TG_API/bot$token/getWebhookInfo")"
      local hook err
      hook="$(printf '%s' "$info" | "$PYTHON" -c 'import sys,json; print(json.load(sys.stdin)["result"].get("url",""))' 2>/dev/null)"
      err="$(printf '%s' "$info" | "$PYTHON" -c 'import sys,json; print(json.load(sys.stdin)["result"].get("last_error_message",""))' 2>/dev/null)"
      if [ -n "$url" ] && [ "$hook" = "$url/messaging/telegram/webhook" ]; then ok "telegram     webhook → $hook${err:+ (last error: $err)}"
      else warn "telegram     webhook is '${hook:-not set}' (the watchdog fixes this within a minute)"; fi
    fi
  fi
  if is_loaded watchdog; then ok "watchdog     on (checks every minute)"; else warn "watchdog     off"; fi
  say "Logs: $LOG_DIR"
}

cmd_logs() {
  need_conf
  local svc="${1:-backend}"
  [ -f "$LOG_DIR/$svc.log" ] || die "no log yet for $svc ($LOG_DIR)"
  tail -n "${LINES_SHOWN:-60}" -f "$LOG_DIR/$svc.log"
}

cmd_uninstall() {
  need_conf
  local s; for s in $MANAGED; do stop_one "$s"; rm -f "$(plist_path "$s")"; done
  ok "auto-start removed (settings kept in $CONF_DIR)"
}

# ------------------------------------------------- run (used by launchd)
wait_for_postgres() {
  local i=0
  while ! pg_ready; do
    [ $i -eq 0 ] && say "$(date '+%F %T') waiting for Postgres on port $PG_PORT…"
    i=$((i + 1)); [ $i -ge 120 ] && { say "Postgres still down after 2 minutes; exiting (launchd will retry)"; exit 1; }
    sleep 1
  done
}

set_webhook() {  # point Telegram at the current tunnel
  local token url want current
  token="$(env_value TELEGRAM_BOT_TOKEN)"; [ -n "$token" ] || return 0
  url="$(tunnel_url)"; [ -n "$url" ] || return 1
  want="$url/messaging/telegram/webhook"
  current="$(curl -s -m 5 "$TG_API/bot$token/getWebhookInfo" \
    | "$PYTHON" -c 'import sys,json; print(json.load(sys.stdin)["result"].get("url",""))' 2>/dev/null)"
  [ "$current" = "$want" ] && return 0
  curl -s -m 10 "$TG_API/bot$token/setWebhook" --data-urlencode "url=$want" >/dev/null \
    && say "$(date '+%F %T') Telegram webhook set to $want"
}

run_service() {
  load_conf || die "not set up: run $0 setup"
  case "$1" in
    backend)
      wait_for_postgres
      cd "$ROOT/backend" || exit 1
      say "$(date '+%F %T') starting backend on port $BACKEND_PORT"
      if [ "$BACKEND_RELOAD" = "1" ]; then
        exec "$PYTHON" -m uvicorn main:app --host 127.0.0.1 --port "$BACKEND_PORT" --reload
      fi
      exec "$PYTHON" -m uvicorn main:app --host 127.0.0.1 --port "$BACKEND_PORT" ;;
    frontend)
      cd "$ROOT/frontend" || exit 1
      [ -x node_modules/.bin/vite ] || npm install --legacy-peer-deps --no-audit --no-fund
      say "$(date '+%F %T') starting frontend on port $FRONTEND_PORT"
      exec node_modules/.bin/vite --port "$FRONTEND_PORT" --strictPort ;;
    ngrok)
      ( i=0; while [ $i -lt 30 ]; do sleep 2; set_webhook && break; i=$((i + 1)); done ) &
      say "$(date '+%F %T') starting ngrok → port $BACKEND_PORT"
      if [ -n "$NGROK_DOMAIN" ]; then
        exec "$NGROK" http "$BACKEND_PORT" --url "https://$NGROK_DOMAIN" --log stdout
      fi
      exec "$NGROK" http "$BACKEND_PORT" --log stdout ;;
    ollama)
      exec ollama serve ;;
    watchdog)
      run_watchdog ;;
    *) die "unknown service $1" ;;
  esac
}

run_watchdog() {  # every minute (launchd StartInterval)
  local state="$CONF_DIR/watchdog.state" fails=0
  [ -f "$state" ] && fails="$(cat "$state" 2>/dev/null || echo 0)"
  if is_loaded backend && pg_ready; then
    if [ "$(http_code "http://127.0.0.1:$BACKEND_PORT/docs")" = "200" ]; then
      fails=0
    else
      fails=$((fails + 1))
      if [ "$fails" -ge 3 ]; then
        say "$(date '+%F %T') backend not answering for 3 minutes: restarting it"
        launchctl kickstart -k "$DOMAIN/$PREFIX.backend" >/dev/null 2>&1
        fails=0
      fi
    fi
  fi
  printf '%s' "$fails" > "$state"
  [ -n "$NGROK" ] && is_loaded ngrok && set_webhook
  if [ "$OLLAMA_MODE" = "app" ] && [ "$(http_code http://127.0.0.1:11434/api/tags)" != "200" ]; then
    open -ga Ollama 2>/dev/null && say "$(date '+%F %T') reopened the Ollama app"
  fi
  return 0
}

# ------------------------------------------------------------------ main
[ "$(uname -s)" = "Darwin" ] || [ -n "${AIBRIDGE_ALLOW_NON_MAC:-}" ] || die "This script is for macOS (launchd)."
case "${1:-help}" in
  setup) cmd_setup ;;
  start) cmd_start "${2:-}" ;;
  stop) cmd_stop "${2:-}" ;;
  restart) cmd_restart "${2:-}" ;;
  status) cmd_status ;;
  logs) cmd_logs "${2:-}" ;;
  uninstall) cmd_uninstall ;;
  run) run_service "${2:-}" ;;
  *) sed -n '2,20p' "$SCRIPT" | sed 's/^# \{0,1\}//' ;;
esac
