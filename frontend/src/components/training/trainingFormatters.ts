import type {
  HfBackupFile,
  MediaAsset,
  TrainingJob,
  TrainingSample,
  TrainingSampleRefItem,
} from '../../types/flow';

export function formatTimestamp(ms?: number | null): string {
  if (!ms || ms <= 0) return '—';
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return '—';
  const pad = (n: number) => String(n).padStart(2, '0');
  const nowYear = new Date().getFullYear();
  const datePart =
    d.getFullYear() === nowYear
      ? `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
      : `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  return `${datePart} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function formatFullTimestamp(ms?: number | null): string | undefined {
  if (!ms || ms <= 0) return undefined;
  const d = new Date(ms);
  return Number.isNaN(d.getTime()) ? undefined : d.toLocaleString();
}

export function formatRunDuration(
  startMs?: number | null,
  endMs?: number | null,
  nowMs?: number
): string {
  if (!startMs || startMs <= 0) return '—';
  const effectiveEnd = endMs && endMs > 0 ? endMs : nowMs ?? Date.now();
  const sec = Math.max(0, Math.round((effectiveEnd - startMs) / 1000));
  if (sec < 60) return `${sec}s`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m ${sec % 60}s`;
  const hours = Math.floor(sec / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  return `${hours}h ${String(mins).padStart(2, '0')}m`;
}

export function formatSecondsDuration(rawSec: number): string {
  const sec = Math.round(rawSec || 0);
  if (sec <= 0) return '计算中…';
  if (sec < 60) return `${sec}s`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m ${sec % 60}s`;
  const hours = Math.floor(sec / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  return `${hours}h ${mins}m`;
}

export function formatJobEta(job: TrainingJob): string {
  const sec = Math.round(job.etaSec || 0);
  if (sec > 0) {
    return formatSecondsDuration(sec);
  }
  switch (job.phase) {
    case 'completed':
      return '已完成';
    case 'awaiting_approval':
      return '待确认';
    case 'stopped':
      return '已停止';
    case 'failed':
      return '已失败';
    case 'blocked':
      return '已拦截';
    case 'queued':
      return '排队中';
    case 'modal_starting':
      return '启动中…';
    case 'uploading':
      return '上传中…';
    case 'testing':
    case 'training':
      return '计算中…';
    default:
      return '—';
  }
}

export interface SampleCompareContext {
  title: string;
  samples: TrainingSample[];
  index: number;
  refs?: TrainingSampleRefItem[];
  compareBase: 'ref' | 'epoch0';
}

export function toVirtualMediaAsset(id: string, title: string, url: string): MediaAsset {
  return {
    id,
    title,
    kind: 'image',
    origin: 'generated',
    aspectRatio: '1:1',
    numericRatio: 1,
    thumbnailUrl: url,
    favorite: false,
    collectionId: null,
    dateGroup: '今天',
    createdAt: 0,
    trashed: false,
  };
}

export function toFullRefMediaUrl(url: string): string {
  const idx = url.indexOf('/thumb');
  if (idx >= 0 && url.startsWith('/media/')) {
    return `${url.slice(0, idx)}${url.slice(idx + '/thumb'.length)}`;
  }
  return url;
}

/**
 * HF backup file list, tolerant of legacy payloads.
 *
 * Restored legacy queue rows stored ``files`` as a COUNT next to a ``paths``
 * list. ``20 || []`` is truthy, so the old ``files || []`` fallback let a bare
 * number through and ``.some()``/``.filter()`` crashed the whole queue view.
 */
export function hfBackupFiles(job: TrainingJob): HfBackupFile[] {
  const files = job.hfBackup?.files;
  return Array.isArray(files) ? files : [];
}
