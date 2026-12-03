import { jsonSafe } from './util.mjs';

export function createWorkflowNodeResultTool({ workflowNode, send, getRunId }) {
  return {
    name: 'workflow_node_result',
    label: '提交工作流节点结果',
    description: '结束当前工作流节点的唯一结构化结果通道。必须在本节点完成、等待人工门禁或失败时调用一次。',
    parameters: {
      type: 'object',
      properties: {
        status: { type: 'string', enum: ['done', 'waiting', 'failed'] },
        summary: { type: 'string' },
        gate: {
          type: 'string',
          enum: ['', 'review', 'spend', 'test_approval', 'release'],
        },
        artifacts: { type: 'array', items: { type: 'object' } },
        verification: { type: 'array', items: { type: 'string' } },
        job_id: { type: 'string' },
      },
      required: ['status', 'summary'],
    },
    async execute(_toolCallId, params) {
      const result = jsonSafe(params || {});
      await send({
        type: 'workflow_node_result',
        run_id: getRunId(),
        workflow_id: String(workflowNode.workflow_id || ''),
        node_id: String(workflowNode.node_id || ''),
        result,
      });
      return {
        content: [{ type: 'text', text: '节点结果已提交给工作流调度器。' }],
        details: {},
      };
    },
  };
}
