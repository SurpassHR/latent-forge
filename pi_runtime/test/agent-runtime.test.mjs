import assert from 'node:assert/strict';
import test from 'node:test';

import { createModels } from '@earendil-works/pi-ai';
import { fauxAssistantMessage, fauxProvider, fauxText, fauxThinking, fauxToolCall } from '@earendil-works/pi-ai';

import { createPiAgent } from '../src/agent-runtime.mjs';
import { restoreMessages } from '../src/state-store.mjs';

test('maps assistant and tool events to the Studio protocol', async () => {
  const faux = fauxProvider();
  const models = createModels();
  models.setProvider(faux.provider);
  faux.setResponses([
    fauxAssistantMessage([fauxToolCall('echo', { text: 'hello' }, { id: 'call_1' })]),
    fauxAssistantMessage([fauxThinking('plan'), fauxText('done')]),
  ]);
  const events = [];
  const agent = createPiAgent({
    runtime: models,
    model: faux.getModel(),
    thinkingLevel: 'off',
    systemPrompt: 'test',
    sessionId: 'session-test',
    send: async (event) => events.push(event),
    tools: [{
      name: 'echo',
      label: 'Echo',
      description: 'echo text',
      parameters: { type: 'object', properties: { text: { type: 'string' } }, required: ['text'] },
      execute: async (_id, args) => ({
        content: [{ type: 'text', text: String(args.text) }],
        details: { echoed: true },
      }),
    }],
  });
  agent.setRunId('run-1');
  await agent.prompt('use echo');
  assert.ok(events.some((event) => event.type === 'assistant_delta'));
  assert.ok(events.some((event) => event.type === 'thinking_delta' && event.text === 'plan'));
  const final = events.find((event) => event.type === 'assistant_message' && event.text === 'done');
  assert.ok(final);
  assert.equal(final.thinking, 'plan');
  assert.equal(final.text.includes('plan'), false);
  assert.ok(events.some((event) => event.type === 'tool_start' && event.tool === 'echo'));
  assert.ok(events.some((event) => event.type === 'tool_end' && event.tool === 'echo' && !event.is_error));
  agent.dispose();
});

test('continues restored history under the current system prompt', async () => {
  const faux = fauxProvider();
  const models = createModels();
  models.setProvider(faux.provider);
  faux.setResponses([fauxAssistantMessage([fauxText('continued')])]);
  const agent = createPiAgent({
    runtime: models,
    model: faux.getModel(),
    thinkingLevel: 'off',
    systemPrompt: 'current prompt',
    initialMessages: restoreMessages([
      { role: 'system', content: 'old prompt', timestamp: 0 },
      { role: 'user', content: [{ type: 'text', text: 'earlier' }], timestamp: 1 },
      fauxAssistantMessage([fauxText('previous')]),
    ]),
    sessionId: 'session-restore',
    send: async () => {},
    tools: [],
  });

  assert.deepEqual(agent.messages.map((message) => message.role), [
    'system', 'user', 'assistant',
  ]);
  assert.equal(agent.messages[0].content, 'current prompt');
  await agent.prompt('next');
  assert.deepEqual(agent.messages.map((message) => message.role), [
    'system', 'user', 'assistant', 'user', 'assistant',
  ]);
  assert.equal(agent.messages.at(-1).content[0].text, 'continued');
  agent.dispose();
});
