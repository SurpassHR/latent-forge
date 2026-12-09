import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';

import { listAvailableModels, resolveDefaultModel } from '../src/model-config.mjs';

function fixture(settings = {}, auth = { deepseek: { type: 'api_key', key: 'test-key' } }) {
  const dir = mkdtempSync(join(tmpdir(), 'lf-pi-config-'));
  writeFileSync(join(dir, 'settings.json'), JSON.stringify(settings));
  writeFileSync(join(dir, 'models.json'), JSON.stringify({ providers: {} }));
  writeFileSync(join(dir, 'auth.json'), JSON.stringify(auth));
  return dir;
}

test('resolves the global default provider and model', async () => {
  const dir = fixture({ defaultProvider: 'deepseek', defaultModel: 'deepseek-v4-pro' });
  try {
    const resolved = await resolveDefaultModel({ agentDir: dir });
    assert.equal(resolved.providerId, 'deepseek');
    assert.equal(resolved.modelId, 'deepseek-v4-pro');
    assert.deepEqual(resolved.warnings, []);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('falls back to the first available model when settings omit a default', async () => {
  const dir = fixture({});
  try {
    const resolved = await resolveDefaultModel({ agentDir: dir });
    assert.ok(resolved.modelId);
    assert.equal(resolved.selectionSource, 'first-available');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('reports an invalid configured default instead of silently switching', async () => {
  const dir = fixture({ defaultProvider: 'deepseek', defaultModel: 'missing-model' });
  try {
    await assert.rejects(
      () => resolveDefaultModel({ agentDir: dir }),
      /不在模型目录中/,
    );
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('rejects a configured default without usable credentials', async () => {
  const dir = fixture(
    { defaultProvider: 'deepseek', defaultModel: 'deepseek-v4-pro' },
    {},
  );
  const previous = process.env.DEEPSEEK_API_KEY;
  delete process.env.DEEPSEEK_API_KEY;
  try {
    await assert.rejects(
      () => resolveDefaultModel({ agentDir: dir }),
      /没有可用凭据/,
    );
  } finally {
    if (previous === undefined) delete process.env.DEEPSEEK_API_KEY;
    else process.env.DEEPSEEK_API_KEY = previous;
    rmSync(dir, { recursive: true, force: true });
  }
});

test('lists a keyless custom OpenAI-compatible provider', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'lf-pi-custom-'));
  writeFileSync(join(dir, 'settings.json'), JSON.stringify({}));
  writeFileSync(join(dir, 'auth.json'), JSON.stringify({}));
  writeFileSync(join(dir, 'models.json'), JSON.stringify({
    providers: {
      'custom-local': {
        baseUrl: 'http://127.0.0.1:1234/v1',
        api: 'openai-completions',
        apiKey: 'no-key',
        models: [{ id: 'stub-chat' }],
      },
    },
  }));
  try {
    const listing = await listAvailableModels({ agentDir: dir });
    assert.deepEqual(listing.models.map((model) => [model.provider_id, model.model_id]), [
      ['custom-local', 'stub-chat'],
    ]);
    const resolved = await resolveDefaultModel({ agentDir: dir });
    assert.equal(resolved.providerId, 'custom-local');
    assert.equal(resolved.modelId, 'stub-chat');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
