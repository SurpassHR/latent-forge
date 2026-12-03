import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { WorkflowGraph, layoutWorkflowNodes } from './WorkflowGraph';
import type { Workflow, WorkflowNode } from '../api/types';

const workflow: Workflow = {
  id: 'wf_1', name: 'demo', mode: 'existing', status: 'waiting_test_approval',
  current_step: 'test_approval', created: 1, updated: 2, error: '', queue: {},
  config: {}, artifacts: [], events: [], links: {},
  steps: [
    { key: 'collect', label: '采集', status: 'skipped', detail: '已有数据集', action: '' },
    { key: 'review', label: '人工审核', status: 'done', detail: '已审核', action: '' },
    { key: 'dataset', label: '数据准备', status: 'done', detail: '3 张', action: '' },
    { key: 'modal', label: 'Modal / Fizgig', status: 'done', detail: '就绪', action: '' },
    { key: 'test_train', label: '测试训练', status: 'done', detail: '完成', action: '' },
    { key: 'test_approval', label: '人工确认', status: 'waiting', detail: '查看样例', action: 'test_approval' },
    { key: 'formal_train', label: '正式训练', status: 'pending', detail: '', action: '' },
    { key: 'artifacts', label: '产物归档', status: 'pending', detail: '', action: '' },
    { key: 'release', label: '资源释放', status: 'pending', detail: '', action: '' },
  ],
};

function node(key: string, dependsOn: string[], xStatus: WorkflowNode['status'] = 'done'): WorkflowNode {
  return {
    id: `node_${key}`, key, role: 'inspect', title: key,
    kind: 'agent', status: xStatus, depends_on: dependsOn,
    gate: '', gate_approved: '', input: {}, output: [], result: {},
    error: '', detail: '节点完成', attempts: 1,
    agent: { status: 'done', started: 1, ended: 2 },
    policy: {}, agent_messages: [],
  };
}

describe('WorkflowGraph', () => {
  it('shows human waiting and completed steps and selects a node', async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    render(<WorkflowGraph workflow={workflow} selected="test_approval" onSelect={onSelect} />);
    expect(screen.getByRole('button', { name: '人工确认 · waiting' })).toHaveAttribute('data-status', 'waiting');
    expect(screen.getByRole('button', { name: '测试训练 · done' })).toHaveAttribute('data-status', 'done');
    await user.click(screen.getByRole('button', { name: '测试训练 · done' }));
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ key: 'test_train' }));
  });

  it('lays out a branching node DAG with dependency edges', async () => {
    const user = userEvent.setup();
    const nodes = [
      node('inspect', []),
      node('build', ['inspect']),
      node('deploy', ['inspect']),
      node('verify', ['build', 'deploy']),
    ];
    const layout = layoutWorkflowNodes(nodes);
    const boxes = new Map(layout.boxes.map((box) => [box.node.key, box]));
    expect(boxes.get('inspect')!.x).toBeLessThan(boxes.get('build')!.x);
    expect(boxes.get('build')!.x).toBe(boxes.get('deploy')!.x);
    expect(boxes.get('deploy')!.x).toBeLessThan(boxes.get('verify')!.x);
    expect(layout.edges.map((edge) => `${edge.from.node.key}->${edge.to.node.key}`)).toEqual([
      'inspect->build', 'inspect->deploy', 'build->verify', 'deploy->verify',
    ]);

    const onSelect = vi.fn();
    const dagWorkflow: Workflow = {
      ...workflow,
      nodes,
      steps: nodes.map((item) => ({
        key: item.key, label: item.title, status: 'done',
        detail: item.detail || '', action: '',
      })),
      current_step: 'verify',
    };
    render(<WorkflowGraph workflow={dagWorkflow} onSelect={onSelect} />);
    expect(screen.getByLabelText('工作流节点图')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'deploy · done' }));
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ key: 'deploy' }));
  });
});
