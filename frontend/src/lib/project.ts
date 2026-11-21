import type { DatasetSummary, JobStage, ProjectStage } from '../api/types';

export function nextProjectStage(dataset: DatasetSummary): ProjectStage {
  if (dataset.live) {
    if (dataset.stage_status === 'review') return 'curate';
    if (dataset.kind === 'caption' || dataset.stage === 'caption') return 'caption';
    if (dataset.kind === 'upscale' || dataset.stage === 'upscale') return 'upscale';
    if (dataset.stage === 'build') return 'package';
    return 'curate';
  }
  if (!dataset.built) return dataset.kind === 'recover' ? 'curate' : 'package';
  if (dataset.captioned < dataset.images) return 'caption';
  return 'package';
}

export function projectProgress(dataset: DatasetSummary): number {
  if (dataset.live && typeof dataset.progress === 'number') {
    return Math.max(0, Math.min(1, dataset.progress));
  }
  if (!dataset.images) return 0;
  return Math.max(0, Math.min(1, dataset.captioned / dataset.images));
}

const STAGE_LABELS: Record<JobStage, string> = {
  fetch: '采集与审核',
  caption: '打标',
  upscale: '放大',
  build: '组装',
};

export function stageLabel(stage: JobStage | undefined): string {
  return stage ? STAGE_LABELS[stage] : '等待开始';
}

export function projectStageLabel(stage: ProjectStage): string {
  return {
    curate: '审核与裁剪',
    caption: '打标',
    upscale: '放大',
    package: '组装与导出',
  }[stage];
}

export function formatPercent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

export function formatDate(seconds: number): string {
  if (!seconds) return '—';
  return new Intl.DateTimeFormat('zh-CN', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date(seconds * 1000));
}
