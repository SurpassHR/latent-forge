#!/usr/bin/env bash
# latent-forge 的唯一入口：不用记 uvicorn / ldp 那些长命令。
#
#   ./start.sh              启动 Web 界面（= ./start.sh web）
#   ./start.sh caption      启动本地打标服务
#   ./start.sh mcp          MCP 自检（跑一次真握手并列出工具）
#   ./start.sh status       看现在什么在跑
#   ./start.sh help         全部命令
#
# 环境变量：PORT=8001（换端口）、HOST=0.0.0.0（换监听地址）、
# LDS_WORKFLOW_AGENTS=1（实验性节点工作流）

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"
FRONTEND="$ROOT/frontend"
PI_RUNTIME="$ROOT/pi_runtime"
HOST="${HOST:-127.0.0.1}"

die() { printf '✗ %s\n' "$*" >&2; exit 1; }
say() { printf '%s\n' "$*"; }

need_venv() {
  [ -x "$PY" ] || die "还没有虚拟环境。先跑：./start.sh setup
（或手动：uv venv .venv && uv pip install -p .venv/bin/python -r requirements.txt）"
}

port_busy() {  # $1=host $2=port
  "$PY" - "$1" "$2" <<'EOF'
import socket, sys
with socket.socket() as s:
    s.settimeout(0.6)
    sys.exit(0 if s.connect_ex((sys.argv[1], int(sys.argv[2]))) == 0 else 1)
EOF
}

need_frontend() {
  command -v npm >/dev/null 2>&1 || die "需要 Node.js / npm：请先安装 Node 22.19+，然后跑 ./start.sh setup"
  [ -d "$FRONTEND/node_modules" ] || die "前端依赖还没装。先跑：./start.sh setup"
}

build_frontend() {
  need_frontend
  local stamp="$FRONTEND/dist/index.html"
  if [ ! -f "$stamp" ] || find "$FRONTEND/src" "$FRONTEND/packages/studio-ui/src" "$FRONTEND/packages/studio-ui/package.json" "$FRONTEND/index.html" "$FRONTEND/package.json" \
      -type f -newer "$stamp" -print -quit 2>/dev/null | grep -q .; then
    say "构建前端…"
    (cd "$FRONTEND" && npm run build)
  fi
}

usage() {
  cat <<'EOF'
用法: ./start.sh [命令] [参数...]

  web        启动 Web 界面（默认命令）→ http://127.0.0.1:8000
             --reload 用热重载启动：改 server.py / ldp/*.py 自动重启，不用杀进程
             --restart 先停掉当前进程，再以热重载启动；有任务在跑会拒绝，确认中断加 --force
  restart    停掉当前监听 8000 的进程再启动；有任务在跑时会拒绝，确认中断加 --force
  dev        前端热更新 + 后端：Vite 5173，API 8000
  caption    预热本地打标服务（内置：web 任务与 MCP 工具会自己拉起，手动起只为预热）
  mcp        MCP 自检：真跑一次 stdio 握手并列出工具（客户端会按 .mcp.json 自己拉起，不用手动启动）
  cli        透传给 ldp 命令行，例如：
               ./start.sh cli run --source danbooru --tags "example_character rating:general" \
                                    --name example_dataset --limit 50 --trigger example_character --mode long
               ./start.sh cli fetch --source bing --tags "1girl" --limit 20 --out data/raw/demo
  test       跑后端 + 前端测试
  test-full  跑后端 + 前端/UI 单测、视觉回归、打包/React 18 冒烟和 E2E
  status     当前状态：Web / 打标服务 / ComfyUI / 模型目录 / 已有数据集
  setup      建 .venv 并安装依赖（首次）
  help       这份帮助

环境变量:
  PORT=8001     换 Web 端口
  HOST=0.0.0.0  换监听地址（默认只监听本机）
  LDS_WORKFLOW_AGENTS=1  启用实验性节点工作流与节点子代理（默认关闭）
  LDS_WORKFLOW_CONCURRENCY=2  节点子代理并发上限

改过 server.py 要重启 web；前端开发用 ./start.sh dev。
EOF
}

cmd_web() {
  need_venv
  local reload=0 restart=0 restart_args=()
  for arg in "$@"; do
    case "$arg" in
      --reload|-r) reload=1 ;;
      --restart) restart=1; reload=1 ;;
      *) restart_args+=("$arg") ;;
    esac
  done
  if [ "$restart" = 1 ]; then
    cmd_restart --reload "${restart_args[@]}"
    return
  fi
  if port_busy "$HOST" "$PORT"; then
    say "已在运行：http://$HOST:$PORT"
    "$PY" - "$HOST" "$PORT" <<'EOF'
import json, sys, urllib.request

host, port = sys.argv[1], int(sys.argv[2])
try:
    with urllib.request.urlopen(f"http://{host}:{port}/api/version", timeout=2) as resp:
        info = json.loads(resp.read().decode())
except Exception:
    print("  （端口在监听，但 /api/version 没响应）")
    sys.exit(0)
minutes = int(info.get("uptime_seconds") or 0) // 60
print(f"  pid {info.get('pid')} · v{info.get('version')} · 已运行 {minutes} 分钟")
if info.get("reload"):
    print("  热重载已开启：改后端会自动重启")
if info.get("stale"):
    print("  ⚠ 源码比进程新，改动还没生效：./start.sh restart（开发时用 web --reload）")
EOF
    return 0
  fi
  build_frontend
  say "启动 Web 界面：http://$HOST:$PORT"
  say "（Ctrl-C 停止。打标服务是内置的：任务需要时自动拉起 JoyCaption，不用另开终端）"
  if [ "$reload" = 1 ]; then
    say "热重载：监听 server.py 与 ldp/*.py（改完自动重启，不用 kill）"
    LDS_RELOAD=1 exec "$PY" -m uvicorn server:app --host "$HOST" --port "$PORT" --reload \
      --reload-exclude '.git/*' --reload-exclude '.venv/*' --reload-exclude 'data/*' \
      --reload-exclude 'artifacts/*' --reload-exclude 'frontend/*' --reload-exclude 'models/*' \
      --reload-exclude 'modal/*' --reload-exclude 'tests/*'
  fi
  exec "$PY" -m uvicorn server:app --host "$HOST" --port "$PORT"
}

cmd_restart() {
  need_venv
  local force=0 arg pid
  for arg in "$@"; do
    case "$arg" in
      --force|-f) force=1 ;;
    esac
  done
  pid=$(lsof -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | head -1 || true)
  if [ -z "$pid" ]; then
    say "端口 $PORT 上没有进程，直接启动"
    cmd_web "$@"
    return 0
  fi

  local state uptime reload active
  state=$("$PY" - "$HOST" "$PORT" <<'EOF'
import json, sys, urllib.request

host, port = sys.argv[1], int(sys.argv[2])
try:
    with urllib.request.urlopen(f"http://{host}:{port}/api/version", timeout=2) as resp:
        info = json.loads(resp.read().decode())
    with urllib.request.urlopen(f"http://{host}:{port}/api/jobs", timeout=2) as resp:
        jobs = json.loads(resp.read().decode())
except Exception:
    print("0|0|?")
    raise SystemExit
busy = [job for job in jobs
        if job.get("status") in {"queued", "running", "review"}
        and not job.get("dormant")]
print(f"{int(info.get('uptime_seconds') or 0)}|{1 if info.get('reload') else 0}|{len(busy)}")
EOF
)
  IFS='|' read -r uptime reload active <<< "$state"
  say "当前服务 pid ${pid} · 已运行 $((uptime / 60)) 分钟"
  if [ "$active" != "0" ] && [ "$active" != "?" ] && [ "$force" != 1 ]; then
    say "✗ 还有 ${active} 个任务在跑（queued / running / review），重启会中断它们。"
    say "  等任务结束再重启；确实要中断就加：./start.sh restart --force"
    return 1
  fi
  if [ "$reload" = 1 ]; then
    say "提示：当前是热重载模式，改后端会自动生效，通常不需要 restart"
  fi
  say "停止旧进程 ${pid}…"
  kill "$pid" 2>/dev/null || true
  for _ in $(seq 1 20); do
    port_busy "$HOST" "$PORT" || break
    sleep 0.25
  done
  if port_busy "$HOST" "$PORT"; then
    say "端口仍被占用，强制结束 ${pid}"
    kill -9 "$pid" 2>/dev/null || true
    sleep 0.5
  fi
  cmd_web "$@"
}

cmd_dev() {
  need_venv
  need_frontend
  if port_busy "$HOST" "$PORT"; then
    say "API 端口已在运行：http://$HOST:$PORT（Vite 将复用这个后端）"
    exec npm --prefix "$FRONTEND" run dev -- --host "$HOST"
  fi
  say "开发模式：API http://$HOST:$PORT · Vite http://$HOST:5173"
  "$PY" -m uvicorn server:app --host "$HOST" --port "$PORT" &
  local api_pid=$!
  trap 'kill "$api_pid" 2>/dev/null || true' EXIT INT TERM
  (cd "$FRONTEND" && npm run dev)
}

cmd_caption() {
  need_venv
  exec "$PY" -m ldp.cli serve "$@"
}

cmd_mcp() {
  need_venv
  say "MCP 自检（真跑一次 stdio 握手；客户端按 .mcp.json 自动拉起，无需手动启动）："
  "$PY" - <<'EOF'
import json, subprocess, sys, time

proc = subprocess.Popen([sys.executable, "-m", "ldp.mcp_server", "--no-studio"],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)

def send(msg):
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()

send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
      "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                 "clientInfo": {"name": "start.sh", "version": "0"}}})
send({"jsonrpc": "2.0", "method": "notifications/initialized"})
send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

names, version, deadline = [], "?", time.time() + 30
while time.time() < deadline:
    line = proc.stdout.readline()
    if not line:
        break
    msg = json.loads(line)
    if msg.get("id") == 1:
        version = msg["result"]["serverInfo"]["version"]
    if msg.get("id") == 2:
        names = [t["name"] for t in msg["result"]["tools"]]
        break
proc.stdin.close()
try:
    proc.wait(timeout=10)
except subprocess.TimeoutExpired:
    proc.kill()

if not names:
    sys.exit("✗ 自检失败：没拿到工具列表")
print(f"✓ MCP server v{version}，离线工具 {len(names)} 个：")
for name in names:
    print(f"    {name}")
print("  Studio（uvicorn）在跑时还会多出 studio_* 工具，详见 docs/mcp.md")
EOF
}

cmd_status() {
  need_venv
  "$PY" - "$ROOT" "$HOST" "$PORT" <<'EOF'
import json, os, socket, sys, urllib.request
from pathlib import Path

root, host, port = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])


def port_open(h, p):
    with socket.socket() as s:
        s.settimeout(0.6)
        return s.connect_ex((h, p)) == 0


def probe(url):
    try:
        with urllib.request.urlopen(url, timeout=2) as resp:
            return json.loads(resp.read().decode())
    except Exception:
        return None


def mark(ok):
    return "✓" if ok else "·"


ver = probe(f"http://{host}:{port}/api/version")
extra = ""
if ver:
    extra = f" · pid {ver.get('pid')} · 已运行 {int(ver.get('uptime_seconds') or 0) // 60} 分钟"
    if ver.get("reload"):
        extra += " · 热重载"
    if ver.get("stale"):
        extra += " · ⚠ 源码已更新，需 restart"
print(f"{mark(bool(ver))} Web 界面    " +
      (f"运行中  http://{host}:{port}（v{ver['version']}）{extra}" if ver
       else f"未运行（./start.sh 启动，端口 {port}）"))

cap = probe("http://127.0.0.1:8765/v1/models")
model = (cap or {}).get("data") or []
print(f"{mark(bool(cap))} 打标服务    " +
      (f"就绪  http://127.0.0.1:8765/v1（{model[0]['id'] if model else '模型未列出'}）" if cap
       else "未启动（./start.sh caption，或让任务自己拉起）"))

comfy = probe("http://127.0.0.1:8188/system_stats")
print(f"{mark(bool(comfy))} ComfyUI     " +
      ("可达  http://127.0.0.1:8188（放大步可用）" if comfy
       else "不可达（没装/没开时放大步会跳过或报错，见 docs/mcp.md）"))

override = os.environ.get("LDS_MODELS_DIR", "").strip()
local = Path(override).expanduser() if override else root / "models"
sibling = root.parent / "lora-dataset-pipeline" / "models"
where = local if any(local.glob("*.gguf")) else (sibling if any(sibling.glob("*.gguf")) else None)
print(f"{mark(bool(where))} 模型目录    " +
      (str(where) if where else "没找到 *.gguf：见 README「模型」下载（约 5.8GB）"))

sys.path.insert(0, str(root))
from ldp.workspace import overview_all  # noqa: E402  (reuses the MCP inventory)

cards = overview_all(root / "data")
print(f"{mark(bool(cards))} 数据集      {len(cards)} 个" +
      (f"：{', '.join(c['name'] for c in cards[:5])}" +
       ("…" if len(cards) > 5 else "") if cards else "（还没采集过）"))
EOF
  if command -v node >/dev/null 2>&1 && [ -d "$PI_RUNTIME/node_modules" ]; then
    PI_STATUS="$(node "$PI_RUNTIME/src/main.mjs" --status --json 2>/dev/null || true)" \
      "$PY" - <<'PY'
import json, os
try:
    data = json.loads(os.environ.get("PI_STATUS") or "{}")
except Exception:
    data = {}
model = data.get("model") or {}
if data.get("ok") and model:
    print(f"✓ Agent       Pi Agent {data.get('runtime_version', '')} · "
          f"{model.get('provider_id')}/{model.get('model_id')}")
else:
    print("· Agent       " + (data.get("error") or "Pi Agent 不可用"))
PY
  else
    say "· Agent       未安装 Pi Agent runtime（先跑 ./start.sh setup）"
  fi
}

cmd_setup() {
  command -v uv >/dev/null 2>&1 || die "需要 uv：brew install uv"
  [ -x "$PY" ] || uv venv .venv
  uv pip install -p "$PY" -r "$ROOT/requirements.txt"
  command -v npm >/dev/null 2>&1 || die "还需要 Node.js / npm：安装 Node 22.19+ 后重跑 ./start.sh setup"
  if [ -f "$FRONTEND/package-lock.json" ]; then
    (cd "$FRONTEND" && npm ci)
  else
    (cd "$FRONTEND" && npm install)
  fi
  if [ -f "$PI_RUNTIME/package-lock.json" ]; then
    (cd "$PI_RUNTIME" && npm ci --ignore-scripts --no-audit --no-fund)
  else
    (cd "$PI_RUNTIME" && npm install --ignore-scripts --no-audit --no-fund)
  fi
  build_frontend
  say "✓ 依赖就绪。下一步：./start.sh"
}

# PORT=0 是环境里常见的占位值（uvicorn 会当成「随机端口」），不当用户本意；
# 非数字则明确报错，不拿去做 socket 参数。
PORT="${PORT:-}"
if [ -z "$PORT" ] || [ "$PORT" = "0" ]; then
  PORT=8000
elif ! printf '%s' "$PORT" | grep -Eq '^[0-9]{1,5}$'; then
  die "PORT 必须是端口号，收到 PORT=$PORT"
fi

main() {
  local cmd="${1:-web}"
  [ $# -gt 0 ] && shift
  case "$cmd" in
    web)     cmd_web "$@" ;;
    restart) cmd_restart "$@" ;;
    dev)     cmd_dev "$@" ;;
    caption) cmd_caption "$@" ;;
    mcp)     cmd_mcp "$@" ;;
    cli)     need_venv; exec "$PY" -m ldp.cli "$@" ;;
    test)
      need_venv
      need_frontend
      [ -d "$PI_RUNTIME/node_modules" ] || die "Pi Agent runtime 依赖未安装。先跑：./start.sh setup"
      build_frontend
      "$PY" -m pytest tests/ -q "$@"
      (cd "$PI_RUNTIME" && npm test)
      (cd "$FRONTEND" && npm run test:all)
      ;;
    test-full)
      need_venv
      need_frontend
      [ -d "$PI_RUNTIME/node_modules" ] || die "Pi Agent runtime 依赖未安装。先跑：./start.sh setup"
      build_frontend
      "$PY" -m pytest tests/ -q "$@"
      (cd "$PI_RUNTIME" && npm test)
      (cd "$FRONTEND" && npm run test:full)
      ;;
    status)  cmd_status "$@" ;;
    setup)   cmd_setup "$@" ;;
    help|-h|--help) usage ;;
    *)       printf '✗ 不认识的命令：%s\n\n' "$cmd" >&2; usage >&2; exit 2 ;;
  esac
}

main "$@"
