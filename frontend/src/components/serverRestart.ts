import type { ServerInfo } from '../api/types';

export const RESTART_POLL_INTERVAL_MS = 800;
export const RESTART_WAIT_TIMEOUT_MS = 50_000;

export class ServerRestartTimeoutError extends Error {
  constructor() {
    super('等待新服务启动超时');
    this.name = 'ServerRestartTimeoutError';
  }
}

export function reloadPage(): void {
  window.location.reload();
}

export function serverProcessChanged(
  before: Pick<ServerInfo, 'pid' | 'started_at'>,
  current: Pick<ServerInfo, 'pid' | 'started_at'>,
): boolean {
  const pidChanged = typeof before.pid === 'number'
    && typeof current.pid === 'number'
    && before.pid !== current.pid;
  const startedChanged = typeof before.started_at === 'number'
    && typeof current.started_at === 'number'
    && before.started_at !== current.started_at;
  return pidChanged || startedChanged;
}

export function waitForRestartedServer({
  before,
  getVersion,
  signal,
  intervalMs = RESTART_POLL_INTERVAL_MS,
  timeoutMs = RESTART_WAIT_TIMEOUT_MS,
  now = Date.now,
}: {
  before: Pick<ServerInfo, 'pid' | 'started_at'>;
  getVersion: () => Promise<ServerInfo>;
  signal?: AbortSignal;
  intervalMs?: number;
  timeoutMs?: number;
  now?: () => number;
}): Promise<ServerInfo> {
  return new Promise((resolve, reject) => {
    let settled = false;
    let pollTimer: ReturnType<typeof setTimeout> | undefined;
    let timeoutTimer: ReturnType<typeof setTimeout> | undefined;
    const deadline = now() + timeoutMs;

    const cleanup = () => {
      if (pollTimer !== undefined) {
        clearTimeout(pollTimer);
        pollTimer = undefined;
      }
      if (timeoutTimer !== undefined) {
        clearTimeout(timeoutTimer);
        timeoutTimer = undefined;
      }
      signal?.removeEventListener('abort', onAbort);
    };
    const finishResolve = (info: ServerInfo) => {
      if (settled) return;
      settled = true;
      cleanup();
      resolve(info);
    };
    const finishReject = (error: Error) => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(error);
    };
    const onAbort = () => finishReject(new Error('已取消等待服务重启'));

    if (signal?.aborted) {
      onAbort();
      return;
    }
    signal?.addEventListener('abort', onAbort, { once: true });
    timeoutTimer = setTimeout(
      () => finishReject(new ServerRestartTimeoutError()),
      Math.max(0, timeoutMs),
    );

    const poll = async () => {
      pollTimer = undefined;
      if (settled) return;
      if (now() >= deadline) {
        finishReject(new ServerRestartTimeoutError());
        return;
      }
      try {
        const info = await getVersion();
        if (settled) return;
        if (serverProcessChanged(before, info)) {
          finishResolve(info);
          return;
        }
      } catch {
        // Connection failures are expected while the old process exits and
        // the new one binds the port. Keep polling until the shared deadline.
      }
      if (settled) return;
      if (now() >= deadline) {
        finishReject(new ServerRestartTimeoutError());
        return;
      }
      const remaining = Math.max(0, deadline - now());
      pollTimer = setTimeout(() => { void poll(); }, Math.min(intervalMs, remaining));
    };

    pollTimer = setTimeout(() => { void poll(); }, Math.min(intervalMs, Math.max(0, timeoutMs)));
  });
}
