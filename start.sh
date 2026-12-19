#!/usr/bin/env bash
# Latent Forge 一键启动脚本
#
#   ./start.sh              一键启动后端 API (8000) + 前端开发界面 (5173)
#   ./start.sh --open       启动并在浏览器中自动打开界面
#   ./start.sh web          单端口生产模式（打包 frontend 并由 FastAPI 直接托管）
#   ./start.sh status       查看前后端与数据库当前状态
#   ./start.sh mcp          自检 MCP server stdio 握手与已注册工具
#   ./start.sh stop         停止由本仓库启动的前后端进程
#   ./start.sh test         运行后端 pytest 与前端构建检查
#   ./start.sh setup        初始化 .venv 与 frontend 依赖
#   ./start.sh help         查看帮助

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

PY="$ROOT/.venv/bin/python"
FRONTEND="$ROOT/frontend"
DATA_DIR="${LATENT_FORGE_DATA_DIR:-$ROOT/data/workspace}"
HOST="${HOST:-127.0.0.1}"
API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-5173}"
OPEN_BROWSER="${OPEN_BROWSER:-0}"
NPM_BIN=""

die() { printf '✗ %s\n' "$*" >&2; exit 1; }
say() { printf '%s\n' "$*"; }

need_venv() {
  [ -x "$PY" ] || die "未找到 .venv，请先运行：./start.sh setup"
}

resolve_npm() {
  if [ -n "$NPM_BIN" ]; then
    return 0
  fi
  local node_bin=""
  if command -v node >/dev/null 2>&1; then
    node_bin="$(command -v node)"
    local sibling_npm
    sibling_npm="$(dirname "$node_bin")/npm"
    if [ -x "$sibling_npm" ]; then
      NPM_BIN="$sibling_npm"
      return 0
    fi
  fi
  if command -v npm >/dev/null 2>&1; then
    NPM_BIN="$(command -v npm)"
    return 0
  fi
  die "未找到 npm，请先安装 Node.js 22+"
}

need_frontend() {
  resolve_npm
  if [ ! -d "$FRONTEND/node_modules" ]; then
    say "正在安装 frontend 依赖…"
    (cd "$FRONTEND" && "$NPM_BIN" install)
  fi
}

port_busy() {
  "$PY" - "$1" "$2" <<'EOF'
import socket, sys
with socket.socket() as s:
    s.settimeout(0.5)
    sys.exit(0 if s.connect_ex((sys.argv[1], int(sys.argv[2]))) == 0 else 1)
EOF
}

http_ok() {
  "$PY" - "$1" <<'EOF'
import urllib.request, sys
try:
    with urllib.request.urlopen(sys.argv[1], timeout=1.0) as r:
        sys.exit(0 if r.status == 200 else 1)
except Exception:
    sys.exit(1)
EOF
}

wait_health() {
  local url="$1" retries="${2:-40}"
  local i=0
  while [ "$i" -lt "$retries" ]; do
    if http_ok "$url"; then
      return 0
    fi
    sleep 0.25
    i=$((i + 1))
  done
  return 1
}

maybe_open() {
  local url="$1"
  [ "$OPEN_BROWSER" = "1" ] || return 0
  if command -v open >/dev/null 2>&1; then
    open "$url" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$url" >/dev/null 2>&1 || true
  fi
}

build_frontend() {
  need_frontend
  local stamp="$FRONTEND/dist/index.html"
  if [ ! -f "$stamp" ] || find "$FRONTEND/src" "$FRONTEND/index.html" "$FRONTEND/package.json" "$FRONTEND/vite.config.ts" \
      -type f -newer "$stamp" -print -quit 2>/dev/null | grep -q .; then
    say "正在打包 frontend…"
    (cd "$FRONTEND" && "$NPM_BIN" run build)
  fi
}

usage() {
  cat <<'EOF'
用法: ./start.sh [命令] [选项]

命令:
  dev        一键启动后端 (FastAPI) + 前端 (Vite) [默认]
  web / prod 打包前端并由 FastAPI 单端口托管运行
  setup      创建 Python .venv、安装后端依赖并安装 frontend 依赖
  status     检查前后端服务、端口与工作区数据库状态
  mcp        自检 MCP server stdio 握手与已注册工具
  stop       停止正在运行的前后端进程
  test       运行后端自动化测试并验证前端构建
  help       显示本帮助

常用选项 / 环境变量:
  --open / OPEN_BROWSER=1   启动后自动用默认浏览器打开页面
  HOST=127.0.0.1            监听地址
  API_PORT=8000             后端 FastAPI 端口
  WEB_PORT=5173             前端 Vite 端口
EOF
}

cmd_setup() {
  if [ ! -x "$PY" ]; then
    say "创建 Python 虚拟环境 (.venv)…"
    if command -v uv >/dev/null 2>&1; then
      uv venv .venv
    else
      python3 -m venv .venv
    fi
  fi
  say "安装后端 Python 依赖…"
  if command -v uv >/dev/null 2>&1; then
    uv pip install -p "$PY" -r requirements.txt
  else
    "$PY" -m pip install -r requirements.txt
  fi
  resolve_npm
  say "安装 frontend Node 依赖…"
  (cd "$FRONTEND" && "$NPM_BIN" install)
  say "✓ 初始化完成，可运行 ./start.sh 一键启动"
}

cmd_dev() {
  for arg in "$@"; do
    case "$arg" in
      --open) OPEN_BROWSER=1 ;;
    esac
  done

  need_venv
  need_frontend

  local backend_pid=""
  local frontend_pid=""
  local api_url="http://$HOST:$API_PORT"
  local web_url="http://$HOST:$WEB_PORT"

  cleanup() {
    if [ -n "$frontend_pid" ] && kill -0 "$frontend_pid" 2>/dev/null; then
      kill "$frontend_pid" 2>/dev/null || true
      wait "$frontend_pid" 2>/dev/null || true
    fi
    if [ -n "$backend_pid" ] && kill -0 "$backend_pid" 2>/dev/null; then
      kill "$backend_pid" 2>/dev/null || true
      wait "$backend_pid" 2>/dev/null || true
    fi
  }
  trap cleanup INT TERM EXIT

  if port_busy "$HOST" "$API_PORT"; then
    if http_ok "$api_url/api/health"; then
      say "✓ 后端服务已在运行：$api_url"
    else
      die "端口 $API_PORT 已被占用。可指定 API_PORT=8001 ./start.sh"
    fi
  else
    say "启动后端 ($api_url)…"
    "$PY" -m uvicorn backend.main:app --host "$HOST" --port "$API_PORT" --reload &
    backend_pid=$!
    wait_health "$api_url/api/health" 40 || die "后端启动超时，请检查端口或日志"
    say "✓ 后端就绪：$api_url"
  fi

  if port_busy "$HOST" "$WEB_PORT"; then
    say "✓ 前端界面已在运行：$web_url"
    maybe_open "$web_url"
    if [ -n "$backend_pid" ]; then
      say "按 Ctrl+C 退出"
      wait "$backend_pid"
    fi
    return 0
  fi

  say "启动前端 ($web_url)…"
  (
    cd "$FRONTEND"
    if [ -x "$FRONTEND/node_modules/.bin/vite" ]; then
      VITE_API_TARGET="$api_url" "$FRONTEND/node_modules/.bin/vite" --host "$HOST" --port "$WEB_PORT"
    else
      VITE_API_TARGET="$api_url" "$NPM_BIN" run dev -- --host "$HOST" --port "$WEB_PORT"
    fi
  ) &
  frontend_pid=$!

  sleep 1
  say ""
  say "=========================================="
  say "  Latent Forge 已启动"
  say "  前端界面: $web_url"
  say "  后端 API: $api_url"
  say "  数据目录: $DATA_DIR"
  say "  按 Ctrl+C 停止所有服务"
  say "=========================================="
  maybe_open "$web_url"

  wait "$frontend_pid"
}

cmd_web() {
  for arg in "$@"; do
    case "$arg" in
      --open) OPEN_BROWSER=1 ;;
    esac
  done
  need_venv
  build_frontend
  local api_url="http://$HOST:$API_PORT"
  if port_busy "$HOST" "$API_PORT"; then
    die "端口 $API_PORT 已被占用，请先运行 ./start.sh stop 或更换 API_PORT"
  fi
  say "单端口启动 Latent Forge：$api_url"
  maybe_open "$api_url"
  exec "$PY" -m uvicorn backend.main:app --host "$HOST" --port "$API_PORT"
}

cmd_status() {
  say "Latent Forge 状态 ($ROOT)"
  if port_busy "$HOST" "$API_PORT" && http_ok "http://$HOST:$API_PORT/api/health"; then
    say "  ✓ backend   运行中  http://$HOST:$API_PORT"
  elif port_busy "$HOST" "$API_PORT"; then
    say "  ! 端口 $API_PORT 被其他进程占用"
  else
    say "  - backend   未运行"
  fi

  if port_busy "$HOST" "$WEB_PORT"; then
    say "  ✓ frontend  运行中  http://$HOST:$WEB_PORT"
  else
    say "  - frontend  未运行"
  fi

  if [ -f "$DATA_DIR/workspace.sqlite3" ]; then
    say "  ✓ 数据库    $DATA_DIR/workspace.sqlite3"
  else
    say "  - 数据库    尚未创建（首次启动自动初始化于 $DATA_DIR）"
  fi
}

cmd_stop() {
  local stopped=0
  if pkill -f "uvicorn backend\.main:app" 2>/dev/null; then
    say "✓ 已停止后端进程"
    stopped=1
  fi
  if pkill -f "$FRONTEND/node_modules/.bin/vite" 2>/dev/null || pkill -f "vite.*--port $WEB_PORT" 2>/dev/null; then
    say "✓ 已停止前端进程"
    stopped=1
  fi
  if [ "$stopped" = 0 ]; then
    say "未检测到运行中的服务"
  fi
}

cmd_mcp() {
  need_venv
  local studio_target="${LDP_STUDIO_URL:-http://$HOST:$API_PORT}"
  LDP_STUDIO_URL="$studio_target" "$PY" - <<'EOF'
import json
import os
import subprocess
import sys

proc = subprocess.Popen(
    [sys.executable, "-m", "ldp.mcp_server"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
    bufsize=1,
)
assert proc.stdin and proc.stdout

def rpc(req_id, method, params=None):
    msg = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        msg["params"] = params
    if req_id is not None:
        msg["id"] = req_id
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()
    if req_id is None:
        return None
    while True:
        line = proc.stdout.readline()
        if not line:
            err = proc.stderr.read() if proc.stderr else ""
            raise SystemExit(f"MCP server closed stdout unexpectedly:\n{err}")
        data = json.loads(line)
        if data.get("id") == req_id:
            return data

try:
    init = rpc(1, "initialize", {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "start.sh", "version": "1.0"},
    })["result"]
    rpc(None, "notifications/initialized")
    tools = [t["name"] for t in rpc(2, "tools/list", {})["result"]["tools"]]
    status_res = rpc(3, "tools/call", {"name": "studio_status", "arguments": {}})["result"]
    status_payload = status_res.get("structuredContent") or json.loads(status_res["content"][0]["text"])
finally:
    try:
        proc.stdin.close()
    except OSError:
        pass
    proc.wait(timeout=5)

ldp_tools = sorted(t for t in tools if t.startswith("ldp_"))
studio_tools = sorted(t for t in tools if t.startswith("studio_"))
print(f"MCP Server: {init['serverInfo']['name']} v{init['serverInfo'].get('version', '?')}")
print(f"Studio ({status_payload.get('url')}): {status_payload.get('detail')}")
print(f"Tools registered: {len(tools)} (ldp_*: {len(ldp_tools)}, studio_*: {len(studio_tools)})")
print("  ldp_*   :", ", ".join(ldp_tools))
print("  studio_*:", ", ".join(studio_tools))
EOF
}

cmd_test() {
  need_venv
  need_frontend
  say "1/2 运行后端与 MCP 测试…"
  "$PY" -m pytest --rootdir=tests tests/test_backend.py tests/test_mcp.py -v
  say "2/2 验证前端打包…"
  (cd "$FRONTEND" && "$NPM_BIN" run build)
  say "✓ 全部测试与构建通过"
}

cmd="${1:-dev}"
if [ "$#" -gt 0 ]; then
  case "$cmd" in
    --open) cmd="dev" ;;
    *) shift || true ;;
  esac
fi

case "$cmd" in
  dev) cmd_dev "$@" ;;
  web|prod) cmd_web "$@" ;;
  setup) cmd_setup "$@" ;;
  status) cmd_status ;;
  mcp) cmd_mcp ;;
  stop) cmd_stop ;;
  test) cmd_test ;;
  help|-h|--help) usage ;;
  *) die "未知命令：$cmd（运行 ./start.sh help 查看用法）" ;;
esac
