import type {
  FizgigSchemaFamily,
  TrainingJobStrategy,
  TrainingQueueStatus,
} from '../api/types';
import { formatDate as formatProjectDate } from './project';

export type TrainingStatusTone = 'accent' | 'warn' | 'danger' | 'default';

const TRAINING_STATUS_LABELS: Record<TrainingQueueStatus, string> = {
  queued: '排队中',
  uploading: '上传中',
  starting: '启动中',
  running: '训练中',
  waiting_approval: '测试完成 · 待确认',
  completed: '已完成',
  approved: '测试已通过',
  failed: '失败',
  blocked: '待处理',
  stopped: '已停止',
  canceled: '已取消',
  paused: '已暂停',
  interrupted: '已中断',
};

const TRAINING_STRATEGY_LABELS: Record<TrainingJobStrategy, string> = {
  test: '测试训练',
  continue: '续训',
  formal: '正式训练',
};

const ACCENT_STATUSES = new Set<string>(['running', 'starting', 'uploading', 'completed']);
const DANGER_STATUSES = new Set<string>(['failed', 'blocked', 'interrupted']);

export function trainingStatusLabel(status?: TrainingQueueStatus | string | null): string {
  if (!status) return '未知状态';
  return TRAINING_STATUS_LABELS[status as TrainingQueueStatus] ?? '未知状态';
}

export function trainingStrategyLabel(strategy?: TrainingJobStrategy | string | null): string {
  if (!strategy) return '未知策略';
  return TRAINING_STRATEGY_LABELS[strategy as TrainingJobStrategy] ?? '未知策略';
}

export function trainingStatusTone(status?: TrainingQueueStatus | string | null): TrainingStatusTone {
  if (status && ACCENT_STATUSES.has(status)) return 'accent';
  if (status === 'waiting_approval') return 'warn';
  if (status && DANGER_STATUSES.has(status)) return 'danger';
  return 'default';
}

export function formatBytes(value?: number | null): string {
  if (value == null || !Number.isFinite(value) || value <= 0) return '—';
  if (value >= 1 << 30) return `${(value / (1 << 30)).toFixed(1)} GB`;
  if (value >= 1 << 20) return `${(value / (1 << 20)).toFixed(0)} MB`;
  if (value >= 1 << 10) return `${Math.round(value / (1 << 10))} KB`;
  return `${Math.max(1, Math.round(value))} B`;
}

export function formatTrainingDate(
  seconds?: number | null,
  options: { seconds?: boolean } = {},
): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds <= 0) return '—';
  if (!options.seconds) return formatProjectDate(seconds);
  return new Intl.DateTimeFormat('zh-CN', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  }).format(new Date(seconds * 1000));
}

const FAMILY_LABELS: Record<string, string> = {
  krea2: 'Krea 2',
  moss_image: 'MOSS-Image',
  minimax: 'MiniMax H3',
  minimax_image: 'MiniMax H3 Image',
  klein: 'Klein',
  flux3: 'FLUX.3',
  qwen_image21: 'Qwen Image 2.1',
  sdxl: 'SDXL',
  anima: 'Anima',
  zimage: 'Z-Image',
  zimage_base: 'Z-Image Base',
  acestep15xl: 'ACE-Step 1.5 XL',
  fibo2: 'Fibo 2',
  vimoo: 'Vimoo',
};

export interface TrainingFamilyOption {
  value: string;
  label: string;
  pendingSchema: boolean;
}

/**
 * Fizgig's Target Megapixels choices (families/launch.py dataset_toml).
 * The trainer takes a square of this area on the 16-pixel grid, so the
 * resolution is never typed in pixels: 2.4 MP is 1536x1536, 1.0 MP is 992.
 */
export const TRAIN_MEGAPIXELS = [
  '0.25', '0.37', '0.5', '0.75', '1.0', '1.05', '1.5', '2.0', '2.4', '3.0', '4.2',
] as const;

/** The square side a Target Megapixels value trains at (launch.py train_side). */
export function trainSide(megapixels: string | number): number {
  const area = Number(megapixels) * 1_000_000;
  if (!Number.isFinite(area) || area <= 0) return 0;
  return Math.floor(Math.floor(Math.sqrt(area)) / 16) * 16;
}

/** "2.4" -> "2.4 MP · 1536×1536" so the pixel size is visible in the picker. */
export function megapixelLabel(megapixels: string): string {
  const side = trainSide(megapixels);
  return side ? `${megapixels} MP · ${side}×${side}` : `${megapixels} MP`;
}

/** Keep the series picker explainable while Fizgig is stopped or unreachable. */
export function trainingFamilyOptions(
  families: FizgigSchemaFamily[],
  fallback: string,
): TrainingFamilyOption[] {
  if (families.length) {
    return families.map((family) => ({
      value: family.key,
      label: family.gui_label || family.display_name || family.key,
      pendingSchema: false,
    }));
  }
  const value = fallback || 'krea2';
  return [{
    value,
    label: `${FAMILY_LABELS[value] || value} · 默认（Fizgig 就绪后加载完整列表）`,
    pendingSchema: true,
  }];
}
