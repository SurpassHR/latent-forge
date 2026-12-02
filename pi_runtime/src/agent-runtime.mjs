import { Agent } from '@earendil-works/pi-agent-core';

import { jsonSafe, previewResult, textFromContent, thinkingFromContent } from './util.mjs';

function assistantText(message) {
  return textFromContent(message?.content);
}

function assistantThinking(message) {
  return thinkingFromContent(message?.content);
}

export function createPiAgent({
  runtime,
  model,
  thinkingLevel,
  tools,
  systemPrompt,
  initialMessages = [],
  sessionId,
  send,
}) {
  let runId = '';
  let busy = false;

  const agent = new Agent({
    initialState: {
      systemPrompt,
      model,
      thinkingLevel,
      tools,
      messages: initialMessages.length ? initialMessages : undefined,
    },
    streamFn: runtime.streamSimple.bind(runtime),
    sessionId,
    toolExecution: 'sequential',
  });

  agent.subscribe((event) => {
    if (!runId) return;
    if (event.type === 'agent_start') {
      void send({ type: 'agent_start', run_id: runId });
      return;
    }
    if (event.type === 'message_update') {
      const update = event.assistantMessageEvent;
      if (update?.type === 'text_delta' && update.delta) {
        void send({ type: 'assistant_delta', run_id: runId, text: String(update.delta) });
      } else if (update?.type === 'thinking_delta' && update.delta) {
        void send({ type: 'thinking_delta', run_id: runId, text: String(update.delta) });
      }
      return;
    }
    if (event.type === 'message_end' && event.message?.role === 'assistant') {
      const message = event.message;
      void send({
        type: 'assistant_message',
        run_id: runId,
        text: assistantText(message),
        thinking: assistantThinking(message),
        stop_reason: message.stopReason || '',
        error: message.stopReason === 'error'
          ? String(message.errorMessage || '模型请求失败')
          : '',
        usage: jsonSafe(message.usage || {}),
      });
      return;
    }
    if (event.type === 'tool_execution_start') {
      void send({
        type: 'tool_start',
        run_id: runId,
        call_id: event.toolCallId,
        tool: event.toolName,
        arguments: jsonSafe(event.args || {}),
      });
      return;
    }
    if (event.type === 'tool_execution_update') {
      void send({
        type: 'tool_update',
        run_id: runId,
        call_id: event.toolCallId,
        tool: event.toolName,
        arguments: jsonSafe(event.args || {}),
        preview: previewResult(event.partialResult, 6000),
      });
      return;
    }
    if (event.type === 'tool_execution_end') {
      void send({
        type: 'tool_end',
        run_id: runId,
        call_id: event.toolCallId,
        tool: event.toolName,
        preview: previewResult(event.result, 6000),
        is_error: event.isError === true,
        duration_ms: event.durationMs ?? null,
        details: jsonSafe(event.result?.details || {}),
      });
    }
  });

  return {
    get busy() { return busy; },
    get messages() { return agent.state.messages; },
    snapshot() {
      return JSON.parse(JSON.stringify(agent.state.messages));
    },
    setRunId(value) { runId = String(value || ''); },
    async prompt(text) {
      if (busy) throw new Error('Agent 正在执行上一条任务');
      busy = true;
      try {
        await agent.prompt(text);
      } finally {
        busy = false;
      }
    },
    abort() { agent.abort(); },
    async waitForIdle() { await agent.waitForIdle(); },
    dispose() { agent.abort(); },
  };
}
