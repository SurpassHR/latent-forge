import { McpClient, StdioTransport, createMcpToolName, normalizeMcpInputSchema, toLlmContent } from '@earendil-works/pi-mcp';
import { pathToFileURL } from 'node:url';

import { jsonSafe, logStderr } from './util.mjs';

const MAX_TEXT_BYTES = 20 * 1024;

function trimTextBlocks(content) {
  let remaining = MAX_TEXT_BYTES;
  const result = [];
  for (const block of content) {
    if (block?.type !== 'text') {
      result.push(block);
      continue;
    }
    const text = String(block.text ?? '');
    if (remaining <= 0) continue;
    result.push({ ...block, text: text.length > remaining ? text.slice(0, remaining - 1) + '…' : text });
    remaining -= Math.min(text.length, remaining);
  }
  return result;
}

function toolParameters(tool) {
  try {
    return normalizeMcpInputSchema(tool.inputSchema);
  } catch {
    return { type: 'object', properties: {}, additionalProperties: true };
  }
}

export function filterMcpTools(tools, allowedTools) {
  if (!Array.isArray(allowedTools)) return tools;
  const allow = new Set(allowedTools.map(String));
  return tools.filter((tool) => allow.has(String(tool.name)));
}

export async function connectMcpTools({
  python,
  projectRoot,
  dataDir,
  studioUrl,
  allowedTools = null,
  timeoutMs = 1_800_000,
  onStderr,
}) {
  if (!studioUrl || !dataDir || !python || !projectRoot) {
    throw new Error('MCP 启动参数不完整');
  }
  const client = new McpClient({
    name: 'latent-forge-pi-agent',
    version: '0.1.0',
    roots: [{ uri: pathToFileURL(projectRoot).href, name: 'latent-forge' }],
  });
  const transport = new StdioTransport({
    command: python,
    args: ['-m', 'ldp.mcp_server'],
    cwd: projectRoot,
    inheritEnv: true,
    env: {
      LDP_STUDIO_URL: studioUrl,
      LDP_DATA_DIR: dataDir,
    },
    stderr: 'pipe',
    onStderr: (chunk) => {
      const text = String(chunk || '').trim();
      if (text) onStderr?.(text);
    },
  });
  await client.connect(transport);
  const listedTools = await client.listTools();
  const rawTools = filterMcpTools(listedTools, allowedTools);
  const used = new Set(['bash']);
  const tools = rawTools.map((tool) => {
    const name = createMcpToolName('latent-forge', tool.name, (candidate) => used.has(candidate));
    used.add(name);
    return {
      name,
      label: tool.title || tool.name,
      description: tool.description || tool.name,
      parameters: toolParameters(tool),
      annotations: tool.annotations,
      async execute(_toolCallId, params, signal) {
        const result = await client.callTool(tool.name, jsonSafe(params || {}), {
          signal,
          timeoutMs,
        });
        const content = trimTextBlocks(toLlmContent(result));
        return {
          content,
          details: undefined,
          structuredContent: result.structuredContent,
          isError: result.isError === true,
        };
      },
    };
  });
  logStderr(`MCP connected: ${rawTools.length}/${listedTools.length} tools`);
  return {
    client,
    tools,
    rawTools,
    async close() {
      try { await client.close(); } catch (error) { logStderr('MCP close failed', error); }
    },
  };
}
