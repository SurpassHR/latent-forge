#!/usr/bin/env bash
# lora-dataset-studio 的唯一入口：不用记 uvicorn / ldp 那些长命令。
#
#   ./start.sh              启动 Web 界面（= ./start.sh web）
#   ./start.sh caption      启动本地打标服务
#   ./start.sh mcp          MCP 自检（跑一次真握手并列出工具）
#   ./start.sh status       看现在什么在跑
#   ./start.sh help         全部命令
#
# 环境变量：PORT=8001（换端口）、HOST=0.0.0.0（换监听地址）

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"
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

usage() {
  cat <<'EOF'
用法: ./start.sh [命令] [参数...]

  web        启动 Web 界面（默认命令）→ http://127.0.0.1:8000
  caption    预热本地打标服务（内置：web 任务与 MCP 工具会自己拉起，手动起只为预热）
  mcp        MCP 自检：真跑一次 stdio 握手并列出工具（客户端会按 .mcp.json 自己拉起，不用手动启动）
  cli        透传给 ldp 命令行，例如：
               ./start.sh cli run --source danbooru --tags "hatsune_miku rating:general" \
                                    --name miku --limit 50 --trigger miku --mode long
               ./start.sh cli fetch --source bing --tags "1girl" --limit 20 --out data/raw/demo
  test       跑测试（pytest -q）
  status     当前状态：Web / 打标服务 / ComfyUI / 模型目录 / 已有数据集
  setup      建 .venv 并安装依赖（首次）
  help       这份帮助

环境变量:
  PORT=8001     换 Web 端口
  HOST=0.0.0.0  换监听地址（默认只监听本机）

改过 server.py 要重启 web；web/ 下的静态文件刷新页面即可。
EOF
}

cmd_web() {
  need_venv
  if port_busy "$HOST" "$PORT"; then
    say "已在运行：http://$HOST:$PORT  （换端口：PORT=8001 ./start.sh web）"
    return 0
  fi
  say "启动 Web 界面：http://$HOST:$PORT"
  say "（Ctrl-C 停止。打标服务是内置的：任务需要时自动拉起 JoyCaption，不用另开终端）"
  exec "$PY" -m uvicorn server:app --host "$HOST" --port "$PORT"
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
import json, socket, sys, urllib.request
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
print(f"{mark(bool(ver))} Web 界面    " +
      (f"运行中  http://{host}:{port}（v{ver['version']}）" if ver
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

local = root / "models"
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
}

cmd_setup() {
  command -v uv >/dev/null 2>&1 || die "需要 uv：brew install uv"
  [ -x "$PY" ] || uv venv .venv
  uv pip install -p "$PY" -r "$ROOT/requirements.txt"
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
    caption) cmd_caption "$@" ;;
    mcp)     cmd_mcp "$@" ;;
    cli)     need_venv; exec "$PY" -m ldp.cli "$@" ;;
    test)    need_venv; exec "$PY" -m pytest tests/ -q "$@" ;;
    status)  cmd_status "$@" ;;
    setup)   cmd_setup "$@" ;;
    help|-h|--help) usage ;;
    *)       printf '✗ 不认识的命令：%s\n\n' "$cmd" >&2; usage >&2; exit 2 ;;
  esac
}

main "$@"
