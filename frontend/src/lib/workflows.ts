import type { Workflow, WorkflowStatus, WorkflowStep } from '../api/types';

export const WORKFLOW_STATUS_LABEL: Record<WorkflowStatus, string> = {
  running: '运行中',
  waiting_review: '等待人工审核',
  waiting_spend: '等待 GPU 授权',
  waiting_test_approval: '等待测试确认',
  waiting_release: '等待资源释放',
  waiting_human: '等待人工处理',
  completed: '已完成',
  failed: '失败',
  canceled: '已取消',
};

export const WORKFLOW_STEP_STATUS_LABEL: Record<WorkflowStep['status'], string> = {
  pending: '待处理', running: '运行中', waiting: '等待人工', done: '已完成', skipped: '已跳过', failed: '失败',
};

export function workflowTone(status: WorkflowStatus) {
  if (status === 'completed') return 'accent' as const;
  if (status === 'failed') return 'danger' as const;
  if (status.startsWith('waiting_')) return 'warn' as const;
  if (status === 'running') return 'accent' as const;
  return 'default' as const;
}

export function workflowProgress(workflow: Workflow): number {
  if (!workflow.steps.length) return 0;
  const complete = workflow.steps.filter((step) => ['done', 'skipped'].includes(step.status)).length;
  return Math.min(1, complete / workflow.steps.length);
}

export function workflowCurrentStep(workflow: Workflow): WorkflowStep | undefined {
  return workflow.steps.find((step) => step.key === workflow.current_step)
    ?? workflow.steps.find((step) => !['done', 'skipped'].includes(step.status));
}

export function workflowStepAction(step: WorkflowStep | undefined): string | null {
  if (!step) return null;
  if (step.action === 'review') return '前往审核';
  if (step.action === 'spend') return '授权启动 GPU';
  if (step.action === 'test_approval') return '查看样例并确认';
  if (step.action === 'retry') return '重试步骤';
  if (step.action === 'release') return '停止并释放';
  return null;
}
