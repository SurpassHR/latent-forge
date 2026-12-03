import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { JsonlDecoder, JsonlWriter } from './protocol.mjs';
import { createPiAgent } from './agent-runtime.mjs';
import {
  modelSummary,
  listAvailableModels,
  PI_CORE_VERSION,
  resolveDefaultModel,
  resolveModelSelection,
} from './model-config.mjs';
import { connectMcpTools } from './mcp-tools.mjs';
import { createBashTool, shellAvailability } from './shell-tool.mjs';
import { createWorkflowNodeResultTool } from './workflow-node-tool.mjs';
import {
  loadAgentState,
  restoreMessages,
  saveAgentState,
  stateFileFromInit,
} from './state-store.mjs';
import { compactError, logStderr } from './util.mjs';

function parseArgs(argv) {
  const args = { _: [] };
  for (let index = 0; index < argv.length; index += 1) {
    const value = argv[index];
    if (!value.startsWith('--')) {
      args._.push(value);
      continue;
    }
    const key = value.slice(2).replaceAll('-', '_');
    const next = argv[index + 1];
    if (next === undefined || next.startsWith('--')) {
      args[key] = true;
    } else {
      args[key] = next;
      index += 1;
    }
  }
  return args;
}

async function statusCommand(args) {
  const base = {
    runtime: 'pi-agent',
    runtime_path: fileURLToPath(import.meta.url),
    runtime_version: PI_CORE_VERSION,
    node_version: process.version,
    shell: shellAvailability(),
  };
  try {
    const resolved = await resolveDefaultModel({ agentDir: args.agent_dir });
    return {
      ok: true,
      ...base,
      agent_dir: resolved.agentDir,
      settings_path: resolved.settingsPath,
      model: modelSummary(resolved),
      thinking_level: resolved.thinkingLevel,
      warnings: resolved.warnings,
    };
  } catch (error) {
    return {
      ok: false,
      ...base,
      error: compactError(error),
    };
  }
}

async function modelsCommand(args) {
  const base = {
    runtime: 'pi-agent',
    runtime_path: fileURLToPath(import.meta.url),
    runtime_version: PI_CORE_VERSION,
    node_version: process.version,
    shell: shellAvailability(),
  };
  try {
    const listing = await listAvailableModels({ agentDir: args.agent_dir });
    return {
      ok: true,
      ...base,
      agent_dir: listing.agentDir,
      models: listing.models,
      warnings: listing.warnings,
    };
  } catch (error) {
    return {
      ok: false,
      ...base,
      error: compactError(error),
      models: [],
      warnings: [],
    };
  }
}

async function runSession(args) {
  const writer = new JsonlWriter();
  const sessionId = String(args.session_id || '');
  const workspace = resolve(String(args.workspace || process.cwd()));
  const projectRoot = resolve(String(args.project_root || process.cwd()));
  let stateFile = '';
  let shuttingDown = false;
  let initialised = false;
  let modelError = '';
  let resolvedModel = null;
  let mcp = null;
  let piAgent = null;
  let activePrompt = null;
  let abortRequested = false;
  let runCounter = 0;
  let initPromise = null;
  let currentRunId = '';
  let allowedTools = null;
  let workflowNode = null;

  async function persistState() {
    if (!stateFile || !piAgent) return;
    await saveAgentState(stateFile, {
      model: resolvedModel ? modelSummary(resolvedModel) : null,
      messages: piAgent.snapshot(),
    });
  }

  const send = (record) => writer.write(record).catch((error) => {
    logStderr('protocol write failed', compactError(error));
  });

  async function shutdown(reason = 'shutdown') {
    if (shuttingDown) return;
    shuttingDown = true;
    try { piAgent?.abort(); } catch { /* ignore */ }
    try { await activePrompt; } catch { /* ignore */ }
    try { await initPromise; } catch { /* ignore */ }
    try { await mcp?.close(); } catch { /* ignore */ }
    try { await persistState(); } catch (error) { logStderr('state persist failed', compactError(error)); }
    await send({ type: 'bye', reason });
    writer.close();
    setTimeout(() => process.exit(0), 20).unref();
  }

  async function initialise(command) {
    if (initialised) {
      await send({ type: 'error', request_id: command.id || '', message: 'init 只能执行一次' });
      return;
    }
    initialised = true;
    const systemPrompt = String(command.system_prompt || '').trim();
    if (!sessionId || !systemPrompt) {
      await send({ type: 'fatal', message: '缺少 session_id 或 system_prompt' });
      return;
    }
    stateFile = stateFileFromInit(command);
    allowedTools = Array.isArray(command.allowed_tools)
      ? command.allowed_tools.map(String)
      : null;
    workflowNode = command.workflow_node && typeof command.workflow_node === 'object'
      ? command.workflow_node
      : null;
    const saved = await loadAgentState(stateFile);
    const restoredMessages = restoreMessages(saved.messages);
    const preferred = command.model && typeof command.model === 'object'
      && command.model.provider_id && command.model.model_id
      ? command.model : null;
    try {
      resolvedModel = preferred
        ? await resolveModelSelection({
            agentDir: command.agent_dir,
            providerId: preferred.provider_id,
            modelId: preferred.model_id,
          })
        : await resolveDefaultModel({ agentDir: command.agent_dir });
    } catch (error) {
      // A saved session model may have disappeared; fall back to the current
      // default rather than making the entire persistent conversation unusable.
      if (preferred) {
        try {
          resolvedModel = await resolveDefaultModel({ agentDir: command.agent_dir });
        } catch (fallbackError) {
          modelError = compactError(fallbackError);
        }
      } else {
        modelError = compactError(error);
      }
    }
    if (!resolvedModel) {
      if (!modelError) modelError = '无法解析 Pi 会话模型';
      await send({
        type: 'ready',
        available: false,
        error: modelError,
        runtime_version: PI_CORE_VERSION,
        node_version: process.version,
        shell: shellAvailability(),
        warnings: [],
      });
      return;
    }

    const warnings = [...resolvedModel.warnings];
    if (saved.error) warnings.push(saved.error);
    if (preferred && resolvedModel.selectionSource !== 'session') {
      warnings.push(`保存的会话模型不可用，已回退到 ${resolvedModel.providerId}/${resolvedModel.modelId}`);
    }
    const tools = [];
    const shell = shellAvailability();
    if (shell.available && (!allowedTools || allowedTools.includes('bash'))) {
      tools.push(createBashTool({ workspace }));
    } else if (!shell.available) {
      warnings.push(shell.reason);
    }

    try {
      mcp = await connectMcpTools({
        python: String(command.python || ''),
        projectRoot,
        dataDir: String(command.data_dir || ''),
        studioUrl: String(command.studio_url || ''),
        allowedTools,
        onStderr: (text) => logStderr('mcp', text),
      });
      tools.push(...mcp.tools);
    } catch (error) {
      warnings.push(`MCP 连接失败：${compactError(error)}`);
    }
    if (workflowNode) {
      tools.push(createWorkflowNodeResultTool({
        workflowNode,
        send,
        getRunId: () => currentRunId,
      }));
    }

    piAgent = createPiAgent({
      runtime: resolvedModel.runtime,
      model: resolvedModel.model,
      thinkingLevel: resolvedModel.thinkingLevel,
      tools,
      systemPrompt,
      initialMessages: restoredMessages,
      sessionId,
      send,
    });
    try { await persistState(); } catch (error) { warnings.push(`Pi 会话快照写入失败：${compactError(error)}`); }

    await send({
      type: 'ready',
      available: true,
      runtime_version: PI_CORE_VERSION,
      node_version: process.version,
      agent_dir: resolvedModel.agentDir,
      model: modelSummary(resolvedModel),
      thinking_level: resolvedModel.thinkingLevel,
      shell,
      mcp: {
        connected: Boolean(mcp),
        tools: mcp?.rawTools?.length || 0,
        error: mcp ? '' : warnings.find((item) => item.startsWith('MCP 连接失败')) || '',
      },
      allowed_tools: allowedTools,
      workflow_node: workflowNode,
      model_warning: preferred && resolvedModel.selectionSource !== 'session'
        ? `保存的会话模型 ${preferred.provider_id}/${preferred.model_id} 不可用，已回退到 ${resolvedModel.providerId}/${resolvedModel.modelId}`
        : '',
      state_restored: restoredMessages.length > 0,
      state_message_count: restoredMessages.length,
      state_error: saved.error,
      warnings,
    });
  }

  async function runPrompt(runId, text) {
    abortRequested = false;
    currentRunId = runId;
    piAgent.setRunId(runId);
    try {
      await piAgent.prompt(text);
    } catch (error) {
      await send({
        type: 'error',
        run_id: runId,
        message: compactError(error),
      });
    } finally {
      try { await persistState(); } catch (error) { logStderr('state persist failed', compactError(error)); }
      await send({ type: 'settled', run_id: runId, aborted: abortRequested });
    }
  }

  async function handle(command) {
    const type = String(command?.type || '');
    if (type === 'init') {
      await initialise(command);
      return;
    }
    if (type === 'prompt') {
      if (!piAgent) {
        const runId = String(command.id || '');
        await send({
          type: 'error',
          request_id: command.id || '',
          run_id: runId,
          message: modelError || 'Agent 尚未初始化',
        });
        if (runId) await send({ type: 'settled', run_id: runId, aborted: true });
        return;
      }
      if (piAgent.busy) {
        await send({ type: 'error', request_id: command.id || '', message: 'Agent 正在执行上一条任务' });
        return;
      }
      const text = String(command.message || '').trim();
      if (!text) {
        await send({ type: 'error', request_id: command.id || '', message: '消息不能为空' });
        return;
      }
      runCounter += 1;
      const runId = String(command.id || `run-${runCounter}`);
      await send({ type: 'accepted', run_id: runId });
      activePrompt = runPrompt(runId, text).finally(() => { activePrompt = null; });
      return;
    }
    if (type === 'abort') {
      abortRequested = true;
      try { piAgent?.abort(); } catch { /* ignore */ }
      await send({ type: 'abort_ack', request_id: command.id || '' });
      return;
    }
    if (type === 'shutdown') {
      await shutdown('requested');
      return;
    }
    if (type === 'ping') {
      await send({ type: 'pong', request_id: command.id || '', ready: Boolean(piAgent) });
      return;
    }
    await send({ type: 'protocol_error', message: `未知命令 ${type || '(empty)'}` });
  }

  const decoder = new JsonlDecoder((line) => {
    let command;
    try {
      command = JSON.parse(line);
    } catch (error) {
      void send({ type: 'protocol_error', message: `JSON 解析失败：${compactError(error)}` });
      return;
    }
    if (command?.type === 'init') {
      initPromise = handle(command);
      void initPromise.catch((error) => {
        void send({ type: 'error', request_id: command?.id || '', message: compactError(error) });
      });
      return;
    }
    const run = async () => {
      if (initPromise) await initPromise;
      await handle(command);
    };
    void run().catch((error) => {
      const runId = command?.type === 'prompt' ? String(command.id || '') : '';
      void send({
        type: 'error',
        request_id: command?.id || '',
        run_id: runId,
        message: compactError(error),
      });
      if (runId) void send({ type: 'settled', run_id: runId, aborted: true });
    });
  });

  process.stdin.setEncoding('utf8');
  process.stdin.on('data', (chunk) => decoder.push(chunk));
  process.stdin.on('end', () => {
    decoder.end();
    void shutdown('stdin-eof');
  });
  process.once('SIGTERM', () => void shutdown('sigterm'));
  process.once('SIGINT', () => void shutdown('sigint'));

  await send({
    type: 'hello',
    runtime: 'pi-agent',
    runtime_version: PI_CORE_VERSION,
    node_version: process.version,
    session_id: sessionId,
  });
}

const args = parseArgs(process.argv.slice(2));
if (args.status) {
  const result = await statusCommand(args);
  process.stdout.write(JSON.stringify(result) + '\n');
} else if (args.models) {
  const result = await modelsCommand(args);
  process.stdout.write(JSON.stringify(result) + '\n');
} else {
  await runSession(args);
}
