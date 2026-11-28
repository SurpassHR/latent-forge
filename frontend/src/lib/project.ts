import type { DatasetDetail, DatasetSummary, JobStage, JobSummary, ProjectStage } from '../api/types';

export function nextProjectStage(dataset: DatasetSummary): ProjectStage {
  if (dataset.type === 'i2i') {
    if (dataset.built) return 'train';
    const state = dataset.i2i;
    if (!state || !state.pairs.length || !state.finalized) return 'pairs';
    if (state.sides.end.captioned < state.pairs.length) return 'caption';
    return 'package';
  }
  if (dataset.empty) return 'start';
  if (dataset.live) {
    if (dataset.stage === 'crop') return 'crop';
    if (dataset.stage_status === 'review') return 'curate';
    if (dataset.kind === 'caption' || dataset.stage === 'caption') return 'caption';
    if (dataset.kind === 'upscale' || dataset.stage === 'upscale') return 'upscale';
    if (dataset.stage === 'build') return 'package';
    return 'curate';
  }
  if (!dataset.built) {
    // A raw collection without a live job has not passed the review gate yet.
    // Send it to Curate (raw grid + 「提交人工审核」) instead of the package page.
    if (dataset.has_raw && !dataset.live) {
      if (!dataset.reviewed) return 'curate';
      if (!dataset.hr_src) return 'upscale';
      if (!dataset.crop_done) return 'crop';
      if (dataset.captioned < dataset.images) return 'caption';
      return 'package';
    }
    return dataset.kind === 'recover' ? 'curate' : 'package';
  }
  if (dataset.hr_src && !dataset.crop_done && dataset.has_raw) return 'crop';
  if (dataset.captioned < dataset.images) return 'caption';
  return 'package';
}

/** Can this project be sent back through the human review gate?
 *
 * Only a collection that has raw files but has not been assembled yet, with no
 * queued/running/review job, can use the recover endpoint. A built dataset
 * keeps its reviewed set; reopening that gate would silently rebuild the
 * assembled files, so the UI does not offer it.
 */
export function canReopenReview(
  dataset: DatasetDetail | null | undefined,
  jobs: JobSummary[] = [],
): boolean {
  if (!dataset || dataset.built !== false || !dataset.has_raw) return false;
  if (dataset.reviewed) return false;
  if (dataset.recoverable === false) return false;
  return !jobs.some((job) => job.name === dataset.name
    && ['queued', 'running', 'review'].includes(job.status));
}

export function projectProgress(dataset: DatasetSummary): number {
  if (dataset.type === 'i2i') {
    const state = dataset.i2i;
    if (!state) return 0;
    if (dataset.built) return 1;
    const pairs = state.pairs.length;
    if (!pairs) return 0;
    if (!state.finalized) return 0.25;
    return 0.25 + 0.5 * Math.min(1, state.sides.end.captioned / pairs);
  }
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
  crop: '裁剪',
  build: '组装',
};

export function stageLabel(stage: JobStage | undefined): string {
  return stage ? STAGE_LABELS[stage] : '等待开始';
}

export function projectStageLabel(stage: ProjectStage): string {
  return {
    pairs: '配对',
    start: '开始',
    curate: '审核',
    crop: '裁剪',
    caption: '打标',
    upscale: '放大',
    package: '组装与导出',
    train: '训练',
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
