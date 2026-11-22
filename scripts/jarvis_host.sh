#!/usr/bin/env bash
# =============================================================================
# J.A.R.V.I.S. Workstation Host Launcher
# Manages LAN backend services required by the Raspberry Pi 5 Edge Master:
#   - Ollama LLM Server        (0.0.0.0:11434)
#   - OmniRoute Cloud Gateway  (127.0.0.1:20128)
#   - OmniRoute LAN Relay      (0.0.0.0:20129 -> 127.0.0.1:20128)
#   - Webots Panda Bridge      (0.0.0.0:9090, optional via --webots)
# =============================================================================

set -u

export PATH="/usr/local/bin:/usr/bin:/bin:${HOME}/.local/bin:${PATH:-}"

# Auto-detect active desktop session when invoked over headless SSH (needed for OmniRoute Electron)
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
if [[ -z "${WAYLAND_DISPLAY:-}" ]]; then
    for sock in "${XDG_RUNTIME_DIR}"/wayland-*; do
        if [[ -S "$sock" ]]; then
            export WAYLAND_DISPLAY="$(basename "$sock")"
            break
        fi
    done
fi
if [[ -z "${DISPLAY:-}" && -S /tmp/.X11-unix/X0 ]]; then
    export DISPLAY=":0"
fi

PROJECT_DIR="/home/melgvor/Projects/engineering_project"
VENV_PY="${PROJECT_DIR}/.venv/bin/python3"
RELAY_SCRIPT="${PROJECT_DIR}/scripts/omniroute_relay.py"
KINECT_BRIDGE="${PROJECT_DIR}/scripts/kinect_vision_bridge.py"
WEBOTS_BRIDGE="${PROJECT_DIR}/scripts/webots_bridge.py"
WEBOTS_BIN="/usr/local/webots/webots"
WEBOTS_WORLD="${PROJECT_DIR}/config/webots/jarvis_panda.wbt"
OMNIROUTE_BIN="/opt/omniroute-bin/OmniRoute.AppImage"
PI_HOST="192.168.50.164"
IDLE_TIMEOUT_SEC="${JARVIS_IDLE_TIMEOUT:-600}"
WATCHDOG_INTERVAL=30

STATE_DIR="/tmp/jarvis-host"
mkdir -p "$STATE_DIR"

# Colors
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
CYAN='\033[0;36m'
BOLD='\033[1m'
NC='\033[0m'

port_listening() {
    local port="$1"
    ss -tln 2>/dev/null | grep -qE ":${port}[[:space:]]"
}

pi_reachable() {
    ping -c 1 -W 2 "$PI_HOST" >/dev/null 2>&1 || \
        curl -fsS --max-time 2 "http://${PI_HOST}:8000/api/state" >/dev/null 2>&1
}

wait_for_port() {
    local port="$1"
    local timeout="${2:-15}"
    local elapsed=0
    while (( elapsed < timeout * 2 )); do
        if port_listening "$port"; then
            return 0
        fi
        sleep 0.5
        ((elapsed++))
    done
    return 1
}

start_ollama() {
    if port_listening 11434; then
        echo -e "  ${YELLOW}[SKIP]${NC} Ollama already listening on :11434"
        return 0
    fi
    if ! command -v ollama >/dev/null 2>&1; then
        echo -e "  ${RED}[FAIL]${NC} ollama binary not found"
        return 1
    fi
    echo -ne "  ${CYAN}[....]${NC} Starting Ollama (0.0.0.0:11434)..."
    OLLAMA_HOST="0.0.0.0:11434" OLLAMA_ORIGINS="*" \
        setsid ollama serve </dev/null >"${STATE_DIR}/ollama.log" 2>&1 &
    echo $! >"${STATE_DIR}/ollama.pid"
    if wait_for_port 11434 10; then
        echo -e "\r  ${GREEN}[ OK ]${NC} Ollama listening on 0.0.0.0:11434 (PID $(cat "${STATE_DIR}/ollama.pid"))   "
    else
        echo -e "\r  ${RED}[FAIL]${NC} Ollama did not bind :11434 (check ${STATE_DIR}/ollama.log)"
        return 1
    fi
}

start_omniroute() {
    if port_listening 20128; then
        echo -e "  ${YELLOW}[SKIP]${NC} OmniRoute already listening on :20128"
        return 0
    fi
    if [[ ! -x "$OMNIROUTE_BIN" ]]; then
        echo -e "  ${RED}[FAIL]${NC} OmniRoute not found at ${OMNIROUTE_BIN}"
        return 1
    fi
    # Clean up any stale Electron single-instance lock holder if :20128 is down
    if pgrep -u "$USER" -f "omniroute-desktop|OmniRoute\.AppImage" >/dev/null 2>&1; then
        echo -e "  ${YELLOW}[WARN]${NC} Clearing stale OmniRoute process (port :20128 was down)..."
        pkill -u "$USER" -f "omniroute-desktop|OmniRoute\.AppImage" 2>/dev/null || true
        sleep 1
    fi
    echo -ne "  ${CYAN}[....]${NC} Starting OmniRoute (127.0.0.1:20128)..."
    setsid "$OMNIROUTE_BIN" --no-sandbox </dev/null >"${STATE_DIR}/omniroute.log" 2>&1 &
    echo $! >"${STATE_DIR}/omniroute.pid"
    if wait_for_port 20128 20; then
        echo -e "\r  ${GREEN}[ OK ]${NC} OmniRoute listening on 127.0.0.1:20128 (PID $(cat "${STATE_DIR}/omniroute.pid"))   "
    else
        echo -e "\r  ${RED}[FAIL]${NC} OmniRoute did not bind :20128 (check ${STATE_DIR}/omniroute.log)"
        return 1
    fi
}

start_relay() {
    if port_listening 20129; then
        echo -e "  ${YELLOW}[SKIP]${NC} OmniRoute LAN Relay already listening on :20129"
        return 0
    fi
    if [[ ! -f "$RELAY_SCRIPT" ]]; then
        echo -e "  ${RED}[FAIL]${NC} Relay script missing at ${RELAY_SCRIPT}"
        return 1
    fi
    local py_bin="$VENV_PY"
    [[ -x "$py_bin" ]] || py_bin="python3"

    echo -ne "  ${CYAN}[....]${NC} Starting OmniRoute LAN Relay (0.0.0.0:20129)..."
    setsid "$py_bin" "$RELAY_SCRIPT" </dev/null >"${STATE_DIR}/relay.log" 2>&1 &
    echo $! >"${STATE_DIR}/relay.pid"
    if wait_for_port 20129 5; then
        echo -e "\r  ${GREEN}[ OK ]${NC} OmniRoute LAN Relay listening on 0.0.0.0:20129 (PID $(cat "${STATE_DIR}/relay.pid"))   "
    else
        echo -e "\r  ${RED}[FAIL]${NC} OmniRoute LAN Relay failed (check ${STATE_DIR}/relay.log)"
        return 1
    fi
}

start_kinect() {
    if port_listening 9091; then
        echo -e "  ${YELLOW}[SKIP]${NC} Kinect 3D Vision Bridge already listening on :9091"
        return 0
    fi
    if [[ ! -f "$KINECT_BRIDGE" ]]; then
        return 0
    fi
    if ! lsusb 2>/dev/null | grep -qi "045e:02ae"; then
        echo -e "  ${YELLOW}[SKIP]${NC} Kinect v1 USB (045e:02ae) not detected; skipping Kinect bridge"
        return 0
    fi
    local py_bin="$VENV_PY"
    [[ -x "$py_bin" ]] || py_bin="python3"
    local v4l2_dev="none"
    [[ -e /dev/video0 ]] && v4l2_dev="/dev/video0"

    echo -ne "  ${CYAN}[....]${NC} Starting Kinect 3D Vision Bridge (0.0.0.0:9091)..."
    setsid "$py_bin" "$KINECT_BRIDGE" --port 9091 --model yolo11s.pt --fps 15 --v4l2-device "$v4l2_dev" </dev/null >"${STATE_DIR}/kinect_vision_bridge.log" 2>&1 &
    echo $! >"${STATE_DIR}/kinect.pid"
    if wait_for_port 9091 12; then
        echo -e "\r  ${GREEN}[ OK ]${NC} Kinect 3D Vision Bridge listening on 0.0.0.0:9091 (PID $(cat "${STATE_DIR}/kinect.pid"))   "
    else
        echo -e "\r  ${YELLOW}[WARN]${NC} Kinect 3D Vision Bridge starting (check ${STATE_DIR}/kinect_vision_bridge.log)"
    fi
}

start_webots() {
    if ! pgrep -f "webots.*panda\.wbt" >/dev/null 2>&1; then
        if [[ -x "$WEBOTS_BIN" && -f "$WEBOTS_WORLD" ]]; then
            # Rolling-release compat shim: Webots links libsndio.so.7 while newer Arch/CachyOS ships libsndio.so.9
            local compat_dir="${STATE_DIR}/webots-compat"
            local extra_ld=""
            if [[ ! -e /usr/lib/libsndio.so.7 && -e /usr/lib/libsndio.so ]]; then
                mkdir -p "$compat_dir"
                ln -sf /usr/lib/libsndio.so "${compat_dir}/libsndio.so.7"
                extra_ld="${compat_dir}:"
            fi
            echo -e "  ${CYAN}[....]${NC} Launching Webots ($(basename "$WEBOTS_WORLD"))..."
            LD_LIBRARY_PATH="${extra_ld}${LD_LIBRARY_PATH:-}" setsid "$WEBOTS_BIN" "$WEBOTS_WORLD" </dev/null >"${STATE_DIR}/webots.log" 2>&1 &
            echo $! >"${STATE_DIR}/webots.pid"
            sleep 5
        else
            echo -e "  ${YELLOW}[WARN]${NC} Webots binary or jarvis_panda.wbt not found; launching bridge only"
        fi
    else
        echo -e "  ${YELLOW}[SKIP]${NC} Webots simulator already running"
    fi

    if port_listening 9090; then
        echo -e "  ${YELLOW}[SKIP]${NC} Webots Bridge already listening on :9090"
        return 0
    fi
    local py_bin="$VENV_PY"
    [[ -x "$py_bin" ]] || py_bin="python3"

    echo -ne "  ${CYAN}[....]${NC} Starting Webots Panda Bridge (0.0.0.0:9090)..."
    WEBOTS_HOME="/usr/local/webots" setsid "$py_bin" "$WEBOTS_BRIDGE" </dev/null >"${STATE_DIR}/webots_bridge.log" 2>&1 &
    echo $! >"${STATE_DIR}/webots_bridge.pid"
    if wait_for_port 9090 10; then
        echo -e "\r  ${GREEN}[ OK ]${NC} Webots Bridge listening on 0.0.0.0:9090 (PID $(cat "${STATE_DIR}/webots_bridge.pid"))   "
    else
        echo -e "\r  ${YELLOW}[WARN]${NC} Webots Bridge started (waiting for Webots world to connect — check ${STATE_DIR}/webots_bridge.log)"
    fi
}

watchdog_running() {
    local pid_file="${STATE_DIR}/watchdog.pid"
    if [[ -f "$pid_file" ]]; then
        local pid
        pid=$(cat "$pid_file")
        if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
            return 0
        fi
    fi
    return 1
}

start_watchdog() {
    if watchdog_running; then
        echo -e "  ${YELLOW}[SKIP]${NC} Pi Idle Watchdog already running (PID $(cat "${STATE_DIR}/watchdog.pid"))"
        return 0
    fi
    local mins=$(( IDLE_TIMEOUT_SEC / 60 ))
    setsid "$0" _watchdog </dev/null >"${STATE_DIR}/watchdog.log" 2>&1 &
    echo $! >"${STATE_DIR}/watchdog.pid"
    echo -e "  ${GREEN}[ OK ]${NC} Pi Idle Watchdog started (auto-stop after ${mins}m offline, PID $(cat "${STATE_DIR}/watchdog.pid"))"
}

cmd_watchdog() {
    local offline_sec=0
    echo "[$(date '+%F %T')] Watchdog started (Pi: ${PI_HOST}, auto-stop after ${IDLE_TIMEOUT_SEC}s offline)"
    while true; do
        sleep "$WATCHDOG_INTERVAL"
        if ! port_listening 11434 && ! port_listening 20128 && ! port_listening 20129 && ! port_listening 9090; then
            echo "[$(date '+%F %T')] All host services already stopped. Watchdog exiting."
            rm -f "${STATE_DIR}/watchdog.pid"
            exit 0
        fi
        if pi_reachable; then
            if (( offline_sec > 0 )); then
                echo "[$(date '+%F %T')] Pi ${PI_HOST} is back online (resetting timer from ${offline_sec}s)."
            fi
            offline_sec=0
        else
            ((offline_sec += WATCHDOG_INTERVAL))
            echo "[$(date '+%F %T')] Pi ${PI_HOST} unreachable (${offline_sec}s / ${IDLE_TIMEOUT_SEC}s)"
            if (( offline_sec >= IDLE_TIMEOUT_SEC )); then
                echo "[$(date '+%F %T')] Pi unreachable for ${offline_sec}s — auto-stopping host services..."
                cmd_stop
                echo "[$(date '+%F %T')] Auto-stop complete. Watchdog exiting."
                rm -f "${STATE_DIR}/watchdog.pid"
                exit 0
            fi
        fi
    done
}

stop_service() {
    local name="$1"
    local pid_file="${STATE_DIR}/${name}.pid"
    local pattern="$2"
    local stopped=0

    if [[ -f "$pid_file" ]]; then
        local pid
        pid=$(cat "$pid_file")
        if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
            kill "$pid" 2>/dev/null || true
            sleep 0.4
            kill -0 "$pid" 2>/dev/null && kill -9 "$pid" 2>/dev/null || true
            stopped=1
        fi
        rm -f "$pid_file"
    fi

    if [[ -n "$pattern" ]] && pkill -u "$(id -un)" -f "$pattern" 2>/dev/null; then
        stopped=1
    fi

    if (( stopped == 1 )); then
        echo -e "  ${GREEN}[STOP]${NC} Stopped ${name}"
    else
        echo -e "  ${YELLOW}[IDLE]${NC} ${name} was not running"
    fi
}

cmd_start() {
    local with_webots=0
    local with_watchdog=1
    for arg in "$@"; do
        case "$arg" in
            --webots|-w)      with_webots=1 ;;
            --no-watchdog|-n) with_watchdog=0 ;;
        esac
    done

    echo -e "${BOLD}Starting J.A.R.V.I.S. Workstation Services...${NC}"
    # Launch core host services concurrently so wake-from-sleep completes in ~3s
    start_ollama &
    local pid_ollama=$!
    start_omniroute &
    local pid_omni=$!
    start_relay &
    local pid_relay=$!
    start_kinect &
    local pid_kinect=$!
    wait "$pid_ollama" "$pid_omni" "$pid_relay" "$pid_kinect" 2>/dev/null || true

    if (( with_webots == 1 )); then
        start_webots
    fi
    if (( with_watchdog == 1 )); then
        start_watchdog
    fi
    echo ""
    echo -e "Logs directory: ${CYAN}${STATE_DIR}/${NC}"
    echo -e "Run ${BOLD}jarvis-host status${NC} to check endpoints or ${BOLD}stop-jarvis${NC} to stop."
}

cmd_stop_lan() {
    echo -e "${BOLD}Stopping LAN Reasoning (Ollama only — keeping OmniRoute Cloud Relay alive)...${NC}"
    stop_service "ollama" "ollama serve"
}

cmd_stop() {
    echo -e "${BOLD}Stopping J.A.R.V.I.S. Workstation Services...${NC}"
    stop_service "kinect" "scripts/kinect_vision_bridge\.py"
    stop_service "relay" "scripts/omniroute_relay\.py"
    stop_service "omniroute" "omniroute-desktop|OmniRoute\.AppImage"
    stop_service "ollama" "ollama serve"
    stop_service "webots_bridge" "scripts/webots_bridge\.py"
    stop_service "webots" "webots.*panda\.wbt"
    # Stop watchdog last (and avoid self-kill when invoked by watchdog)
    local wd_pid_file="${STATE_DIR}/watchdog.pid"
    if [[ -f "$wd_pid_file" ]]; then
        local wd_pid
        wd_pid=$(cat "$wd_pid_file")
        if [[ -n "$wd_pid" && "$wd_pid" != "$$" ]]; then
            stop_service "watchdog" "jarvis_host\.sh _watchdog"
        else
            rm -f "$wd_pid_file"
        fi
    else
        pkill -u "$USER" -f "jarvis_host\.sh _watchdog" 2>/dev/null || true
    fi
}

cmd_status() {
    local mins=$(( IDLE_TIMEOUT_SEC / 60 ))
    echo -e "${BOLD}J.A.R.V.I.S. Host Service Status${NC}"
    echo "------------------------------------------------"
    if port_listening 11434; then
        echo -e "  Ollama (Tier 2 LAN)      : ${GREEN}RUNNING${NC}  (0.0.0.0:11434)"
    else
        echo -e "  Ollama (Tier 2 LAN)      : ${RED}STOPPED${NC}"
    fi
    if port_listening 20128; then
        echo -e "  OmniRoute (Local)        : ${GREEN}RUNNING${NC}  (127.0.0.1:20128)"
    else
        echo -e "  OmniRoute (Local)        : ${RED}STOPPED${NC}"
    fi
    if port_listening 20129; then
        echo -e "  OmniRoute Relay (LAN)    : ${GREEN}RUNNING${NC}  (0.0.0.0:20129)"
    else
        echo -e "  OmniRoute Relay (LAN)    : ${RED}STOPPED${NC}"
    fi
    if port_listening 9091; then
        echo -e "  Kinect 3D Vision Bridge  : ${GREEN}RUNNING${NC}  (0.0.0.0:9091)"
    else
        echo -e "  Kinect 3D Vision Bridge  : ${RED}STOPPED${NC}"
    fi
    if port_listening 9090; then
        echo -e "  Webots Panda Bridge      : ${GREEN}RUNNING${NC}  (0.0.0.0:9090)"
    else
        echo -e "  Webots Panda Bridge      : ${YELLOW}STOPPED${NC}  (optional: use --webots)"
    fi
    if watchdog_running; then
        echo -e "  Pi Idle Watchdog         : ${GREEN}RUNNING${NC}  (auto-stop after ${mins}m offline)"
    else
        echo -e "  Pi Idle Watchdog         : ${YELLOW}STOPPED${NC}"
    fi
    echo "------------------------------------------------"
    if curl -fsS --max-time 1 "http://${PI_HOST}:8000/api/state" >/dev/null 2>&1; then
        echo -e "  Raspberry Pi 5 HUD       : ${GREEN}ONLINE${NC}   (http://${PI_HOST}:8000)"
    elif ping -c 1 -W 1 "$PI_HOST" >/dev/null 2>&1; then
        echo -e "  Raspberry Pi 5           : ${YELLOW}PING OK${NC}  (HUD offline on :8000)"
    else
        echo -e "  Raspberry Pi 5           : ${YELLOW}OFFLINE${NC}  (${PI_HOST})"
    fi
}

cmd_logs() {
    local target="${1:-all}"
    case "$target" in
        ollama|omniroute|relay|webots|webots_bridge|watchdog)
            tail -n 50 -f "${STATE_DIR}/${target}.log"
            ;;
        all)
            tail -n 30 -f "${STATE_DIR}"/*.log
            ;;
        *)
            echo "Usage: $0 logs [ollama|omniroute|relay|webots_bridge|webots|watchdog|all]"
            exit 1
            ;;
    esac
}

usage() {
    cat <<EOF
Usage: $(basename "$0") <command> [options]

Commands:
  start [--webots] [--no-watchdog]   Start Ollama, OmniRoute, LAN Relay & 10m Pi idle watchdog
  stop                               Stop all workstation J.A.R.V.I.S. services
  stop-lan                           Stop Ollama only (free GPU VRAM while keeping Cloud Relay)
  restart [--webots] [--no-watchdog] Restart all services
  status                             Show live port status, watchdog, and Pi 5 connectivity
  logs [service]                     Tail logs (ollama, omniroute, relay, webots_bridge, watchdog, all)

Environment:
  JARVIS_IDLE_TIMEOUT=<seconds>      Auto-stop timeout when Pi is offline (default: 600 = 10 min)
EOF
}

ACTION="${1:-start}"
shift || true

case "$ACTION" in
    start)          cmd_start "$@" ;;
    stop)           cmd_stop ;;
    stop-lan)       cmd_stop_lan ;;
    restart)        cmd_stop; sleep 1; cmd_start "$@" ;;
    restart-kinect) stop_service "kinect" "scripts/kinect_vision_bridge\.py"; sleep 1; start_kinect ;;
    status)         cmd_status ;;
    logs)      cmd_logs "$@" ;;
    _watchdog) cmd_watchdog ;;
    -h|--help|help) usage ;;
    *)
        echo "Unknown command: $ACTION"
        usage
        exit 1
        ;;
esac
