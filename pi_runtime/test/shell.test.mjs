import assert from 'node:assert/strict';
import { existsSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';

import { buildSandboxProfile, executeShellCommand, shellAvailability } from '../src/shell-tool.mjs';

test('shell availability is explicit on unsupported hosts', () => {
  const status = shellAvailability();
  assert.equal(typeof status.available, 'boolean');
  assert.equal(typeof status.reason, 'string');
});

test('sandbox profile grants workspace writes and denies network', () => {
  const profile = buildSandboxProfile('/tmp/pi-workspace');
  assert.match(profile, /\(subpath "\/tmp\/pi-workspace"\)/);
  assert.match(profile, /\(deny default\)/);
  assert.doesNotMatch(profile, /\(allow network\*\)/);
});

test('sandbox allows workspace writes and rejects a sibling path', { skip: process.platform !== 'darwin' }, async () => {
  if (!existsSync('/usr/bin/sandbox-exec')) return;
  const root = mkdtempSync('/private/tmp/lf-pi-shell-');
  const workspace = join(root, 'ws');
  mkdirSync(workspace);
  try {
    const inside = await executeShellCommand('printf ok > inside.txt && cat inside.txt', { cwd: workspace });
    assert.equal(inside.exitCode, 0);
    assert.match(inside.output, /ok/);
    const outside = await executeShellCommand(`printf bad > ${JSON.stringify(join(root, 'outside.txt'))}`, { cwd: workspace });
    assert.notEqual(outside.exitCode, 0);
    assert.equal(existsSync(join(root, 'outside.txt')), false);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
