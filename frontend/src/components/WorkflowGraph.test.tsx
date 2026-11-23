import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { WorkflowGraph } from './WorkflowGraph';
import type { Workflow } from '../api/types';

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
});
