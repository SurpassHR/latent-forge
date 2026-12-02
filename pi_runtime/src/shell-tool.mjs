import { existsSync, realpathSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { resolve } from 'node:path';
import { spawn } from 'node:child_process';

const SANDBOX_EXEC = '/usr/bin/sandbox-exec';
const SHELL = '/bin/zsh';
const DEFAULT_TIMEOUT_MS = 120_000;
const MAX_TIMEOUT_MS = 600_000;
const MAX_CAPTURE_BYTES = 256 * 1024;
const MODEL_OUTPUT_BYTES = 20 * 1024;

function quoteProfilePath(value) {
  return String(value).replaceAll('\\', '\\\\').replaceAll('"', '\\"');
}

function realpath(path) {
  try { return realpathSync.native(path); } catch { return resolve(path); }
}

export function shellAvailability() {
  if (process.platform !== 'darwin') {
    return { available: false, reason: 'shell 沙箱只支持 macOS' };
  }
  if (!existsSync(SANDBOX_EXEC)) {
    return { available: false, reason: `找不到 ${SANDBOX_EXEC}` };
  }
  if (!existsSync(SHELL)) {
    return { available: false, reason: `找不到 ${SHELL}` };
  }
  return { available: true, reason: '' };
}

export function buildSandboxProfile(workspace, temporaryDir = tmpdir()) {
  const workspacePath = quoteProfilePath(realpath(workspace));
  const tempPath = quoteProfilePath(realpath(temporaryDir));
  return [
    '(version 1)',
    '(deny default)',
    '(allow process*)',
    '(allow file-read*)',
    `(allow file-write* (subpath "${workspacePath}") (subpath "${tempPath}")`,
    '  (literal "/dev/null") (literal "/dev/stdout") (literal "/dev/stderr") (literal "/dev/tty"))',
    '(allow sysctl-read)',
    '(allow mach-lookup)',
    '(allow signal)',
    '(allow system-socket)',
  ].join('\n');
}

function shellEnv(workspace) {
  const allowed = [
    'PATH', 'HOME', 'USER', 'LOGNAME', 'SHELL', 'LANG', 'LC_ALL', 'LC_CTYPE',
    'LC_MESSAGES', 'TERM', 'TMPDIR',
  ];
  const env = {};
  for (const key of allowed) {
    if (process.env[key] !== undefined) env[key] = process.env[key];
  }
  env.PATH = process.env.PATH || '/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin';
  env.PYTHONDONTWRITEBYTECODE = '1';
  env.PYTHONUNBUFFERED = '1';
  env.PWD = workspace;
  return env;
}

function appendCapped(current, chunk) {
  if (current.length >= MAX_CAPTURE_BYTES) return current;
  const room = MAX_CAPTURE_BYTES - current.length;
  return current + chunk.slice(0, room);
}

function terminateGroup(child) {
  if (!child.pid || child.exitCode !== null) return;
  try { process.kill(-child.pid, 'SIGTERM'); } catch { /* already gone */ }
  setTimeout(() => {
    if (child.exitCode !== null) return;
    try { process.kill(-child.pid, 'SIGKILL'); } catch { /* already gone */ }
  }, 1200).unref();
}

export async function executeShellCommand(command, {
  cwd,
  timeoutMs = DEFAULT_TIMEOUT_MS,
  signal,
} = {}) {
  const availability = shellAvailability();
  if (!availability.available) throw new Error(availability.reason);
  if (!command || typeof command !== 'string') throw new Error('command 不能为空');
  const timeout = Math.max(1_000, Math.min(MAX_TIMEOUT_MS, Number(timeoutMs) || DEFAULT_TIMEOUT_MS));
  const profile = buildSandboxProfile(cwd);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(new Error('命令执行超时')), timeout);
  const abort = () => controller.abort(signal?.reason || new Error('命令已取消'));
  if (signal) {
    if (signal.aborted) abort();
    else signal.addEventListener('abort', abort, { once: true });
  }
  const started = Date.now();
  const child = spawn(SANDBOX_EXEC, ['-p', profile, SHELL, '-lc', command], {
    cwd,
    env: shellEnv(cwd),
    detached: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let output = '';
  let truncated = false;
  child.stdout?.setEncoding('utf8');
  child.stderr?.setEncoding('utf8');
  const collect = (chunk) => {
    const before = output.length;
    const next = appendCapped(output, chunk);
    if (before + chunk.length > MAX_CAPTURE_BYTES) truncated = true;
    output = next;
  };
  child.stdout?.on('data', collect);
  child.stderr?.on('data', collect);
  const onAbort = () => terminateGroup(child);
  controller.signal.addEventListener('abort', onAbort, { once: true });
  const result = await new Promise((resolvePromise, reject) => {
    child.once('error', reject);
    child.once('close', (code, exitSignal) => resolvePromise({ code, exitSignal }));
  }).finally(() => {
    clearTimeout(timer);
    controller.signal.removeEventListener('abort', onAbort);
    if (signal) signal.removeEventListener('abort', abort);
  });
  const wallSeconds = (Date.now() - started) / 1000;
  if (output.length > MODEL_OUTPUT_BYTES) {
    output = output.slice(0, MODEL_OUTPUT_BYTES - 1) + '…';
    truncated = true;
  }
  if (!output.trim()) output = result.exitSignal ? `进程被信号 ${result.exitSignal} 终止` : '(无输出)';
  return {
    exitCode: result.code,
    exitSignal: result.exitSignal,
    output,
    truncated,
    wallSeconds,
    aborted: controller.signal.aborted,
  };
}

export function createBashTool({ workspace }) {
  const availability = shellAvailability();
  return {
    name: 'bash',
    label: 'Bash',
    description: 'Run a sandboxed shell command in the current session workspace. '
      + 'The workspace is writable, the rest of the project is read-only, and network access is blocked.',
    parameters: {
      type: 'object',
      properties: {
        command: { type: 'string', description: 'Shell command to run' },
        timeout: { type: 'number', description: 'Timeout in milliseconds (default 120000, max 600000)' },
      },
      required: ['command'],
      additionalProperties: false,
    },
    async execute(_toolCallId, args, signal) {
      if (!availability.available) throw new Error(availability.reason);
      const result = await executeShellCommand(args?.command, {
        cwd: workspace,
        timeoutMs: args?.timeout,
        signal,
      });
      const status = result.exitCode === null ? 'signal' : `exit ${result.exitCode}`;
      const text = `${result.output}\n\n[${status}; ${result.wallSeconds.toFixed(2)}s${result.truncated ? '; 输出已截断' : ''}]`;
      return {
        content: [{ type: 'text', text }],
        details: {
          exit_code: result.exitCode,
          exit_signal: result.exitSignal,
          wall_time_seconds: Number(result.wallSeconds.toFixed(3)),
          truncated: result.truncated,
          sandboxed: true,
        },
        isError: result.exitCode !== 0,
      };
    },
  };
}
