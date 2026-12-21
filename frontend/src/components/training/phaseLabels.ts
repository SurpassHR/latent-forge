import type { TrainingJob } from '../../types/flow';

export const PHASE_LABELS: Record<TrainingJob['phase'], { label: string; color: string }> = {
  queued: { label: '排队中', color: '#c4c7c5' },
  modal_starting: { label: 'Modal GPU 冷启动中…', color: '#fdd663' },
  uploading: { label: '上传数据集…', color: '#a8c7fa' },
  training: { label: '训练中', color: '#34d399' },
  completed: { label: '已完成', color: '#34d399' },
  stopped: { label: '已停止', color: '#f28b82' },
  blocked: { label: '配置被拦截', color: '#fdd663' },
  failed: { label: '执行失败', color: '#f28b82' },
};

export function isJobRunningPhase(phase: TrainingJob['phase']): boolean {
  return (
    phase === 'modal_starting' ||
    phase === 'uploading' ||
    phase === 'training'
  );
}
