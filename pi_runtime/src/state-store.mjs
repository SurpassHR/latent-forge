import { chmod, mkdir, readFile, rename, writeFile } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';

/** The per-session state path is sent in the init command, not as a CLI arg. */
export function stateFileFromInit(command) {
  const value = command && typeof command === 'object' ? command.state_file : '';
  return value ? resolve(String(value)) : '';
}

export async function loadAgentState(path) {
  if (!path) return { messages: [], error: '' };
  try {
    const payload = JSON.parse(await readFile(path, 'utf8'));
    if (!payload || typeof payload !== 'object' || !Array.isArray(payload.messages)) {
      return { messages: [], error: 'Pi 会话快照格式无效，已从空上下文开始' };
    }
    return { messages: payload.messages, error: '' };
  } catch (error) {
    if (error?.code === 'ENOENT') return { messages: [], error: '' };
    return { messages: [], error: `无法读取 Pi 会话快照：${error?.message || error}` };
  }
}

/**
 * Keep only conversational messages when a snapshot is restored.
 *
 * The legacy system message records the prompt and tool declarations from the
 * process that saved the snapshot. Replaying it would freeze an old prompt in
 * place; the sidecar seeds the (possibly updated) current prompt and tool set
 * instead. Later system messages are tool-loadout announcements, which the
 * agent rebuilds from the current tool list before its next request.
 */
export function restoreMessages(messages) {
  if (!Array.isArray(messages)) return [];
  return messages.filter((message) => (
    message && typeof message === 'object' && message.role !== 'system'
  ));
}

export async function saveAgentState(path, { model = null, messages = [] } = {}) {
  if (!path) return;
  const payload = {
    schema: 1,
    saved_at: new Date().toISOString(),
    model,
    messages,
  };
  await mkdir(dirname(path), { recursive: true });
  const temp = `${path}.${process.pid}.tmp`;
  await writeFile(temp, JSON.stringify(payload, null, 2) + '\n', { mode: 0o600 });
  await rename(temp, path);
  try { await chmod(path, 0o600); } catch { /* best effort */ }
}
