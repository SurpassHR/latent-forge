import type { TrainingJob } from '../../types/flow';

export const PHASE_LABELS: Record<TrainingJob['phase'], { label: string; color: string }> = {
  queued: { label: '排队中', color: '#c4c7c5' },
  modal_starting: { label: 'Modal GPU 冷启动中…', color: '#fdd663' },
  uploading: { label: '上传数据集/测试集中…', color: '#a8c7fa' },
  testing: { label: '0.25 MP 测试训练中', color: '#a8c7fa' },
  awaiting_approval: { label: '等待人工确认样例', color: '#fdd663' },
  training: { label: '正式高分训练中', color: '#34d399' },
  completed: { label: '已完成', color: '#34d399' },
  stopped: { label: '已停止', color: '#f28b82' },
  blocked: { label: '配置被拦截', color: '#fdd663' },
  failed: { label: '执行失败', color: '#f28b82' },
};

export function isJobRunningPhase(phase: TrainingJob['phase']): boolean {
  return (
    phase === 'modal_starting' ||
    phase === 'uploading' ||
    phase === 'testing' ||
    phase === 'training'
  );
}
