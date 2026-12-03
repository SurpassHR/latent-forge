import test from 'node:test';
import assert from 'node:assert/strict';

import { filterMcpTools } from '../src/mcp-tools.mjs';
import { createWorkflowNodeResultTool } from '../src/workflow-node-tool.mjs';

test('filters MCP tools by the node allowlist', () => {
  const tools = [
    { name: 'studio_create_job' },
    { name: 'studio_train_approve' },
    { name: 'ldp_list_datasets' },
  ];
  assert.deepEqual(
    filterMcpTools(tools, ['studio_create_job', 'ldp_list_datasets'])
      .map((tool) => tool.name),
    ['studio_create_job', 'ldp_list_datasets'],
  );
  assert.equal(filterMcpTools(tools, null).length, 3);
});

test('workflow node tool emits one structured result event', async () => {
  const events = [];
  const tool = createWorkflowNodeResultTool({
    workflowNode: { workflow_id: 'wfg_1', node_id: 'n_1' },
    send: async (event) => events.push(event),
    getRunId: () => 'run-1',
  });

  const result = await tool.execute('call-1', {
    status: 'waiting',
    summary: '等待人工审核',
    gate: 'review',
    artifacts: [{ path: 'data/demo' }],
  });

  assert.equal(result.content[0].type, 'text');
  assert.deepEqual(events, [{
    type: 'workflow_node_result',
    run_id: 'run-1',
    workflow_id: 'wfg_1',
    node_id: 'n_1',
    result: {
      status: 'waiting',
      summary: '等待人工审核',
      gate: 'review',
      artifacts: [{ path: 'data/demo' }],
    },
  }]);
});
