import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';

import {
  loadAgentState, restoreMessages, saveAgentState, stateFileFromInit,
} from '../src/state-store.mjs';

test('round-trips agent messages with a private file', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'lf-pi-state-'));
  const path = join(dir, 'session.json');
  try {
    await saveAgentState(path, {
      model: { provider_id: 'stub', model_id: 'model' },
      messages: [{ role: 'user', content: 'hello', timestamp: 1 }],
    });
    const loaded = await loadAgentState(path);
    assert.equal(loaded.error, '');
    assert.equal(loaded.messages[0].content, 'hello');
    assert.equal(statSync(path).mode & 0o777, 0o600);
    assert.match(readFileSync(path, 'utf8'), /"schema": 1/);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('missing and corrupt state degrade to an empty context', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'lf-pi-state-'));
  const missing = join(dir, 'missing.json');
  const corrupt = join(dir, 'corrupt.json');
  try {
    assert.deepEqual(await loadAgentState(missing), { messages: [], error: '' });
    writeFileSync(corrupt, '{not json');
    const loaded = await loadAgentState(corrupt);
    assert.deepEqual(loaded.messages, []);
    assert.match(loaded.error, /无法读取/);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('restoring a snapshot drops stale system messages', () => {
  const restored = restoreMessages([
    { role: 'system', content: 'old prompt', timestamp: 0 },
    { role: 'user', content: [{ type: 'text', text: 'earlier' }], timestamp: 1 },
    { role: 'system', content: '', toolsAdded: [{ name: 'old_tool' }], timestamp: 2 },
    { role: 'assistant', content: [{ type: 'text', text: 'reply' }], timestamp: 3 },
  ]);
  assert.deepEqual(restored.map((message) => message.role), ['user', 'assistant']);
  assert.deepEqual(restoreMessages(null), []);
});

test('reads the state path from the init command', () => {
  assert.equal(
    stateFileFromInit({ state_file: 'relative/session.json' }),
    resolve('relative/session.json'),
  );
  assert.equal(stateFileFromInit({}), '');
  assert.equal(stateFileFromInit(null), '');
});
