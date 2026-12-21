import type {
  MediaAsset,
  PrivacyDetectionJob,
  PrivacyDetectionResult,
} from '../../types/flow';

const STORAGE_KEY = 'latent_forge_privacy_detection_v1';
const LIBRARY_SOURCE_ID = '__library__';
const ACTIVE_JOB_STATUSES = new Set(['queued', 'running', 'canceling']);
const IMAGE_EXT_RE = /\.(png|jpe?g|webp|gif|bmp|avif)$/i;

interface StoredPrivacyState {
  jobId?: string;
  savedDatasetId?: string;
  sourceMode?: 'collection' | 'local';
  selectedCollectionId?: string;
  includeSubcollections?: boolean;
}

function readStoredState(): StoredPrivacyState {
  if (typeof window === 'undefined') return {};
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const state: StoredPrivacyState = {};
    if (typeof parsed.jobId === 'string' && parsed.jobId.trim()) {
      state.jobId = parsed.jobId.trim();
    }
    if (typeof parsed.savedDatasetId === 'string' && parsed.savedDatasetId.trim()) {
      state.savedDatasetId = parsed.savedDatasetId.trim();
    }
    if (parsed.sourceMode === 'collection' || parsed.sourceMode === 'local') {
      state.sourceMode = parsed.sourceMode;
    }
    if (typeof parsed.selectedCollectionId === 'string' && parsed.selectedCollectionId.trim()) {
      state.selectedCollectionId = parsed.selectedCollectionId.trim();
    }
    if (typeof parsed.includeSubcollections === 'boolean') {
      state.includeSubcollections = parsed.includeSubcollections;
    }
    return state;
  } catch {
    return {};
  }
}

function writeStoredState(patch: StoredPrivacyState): void {
  if (typeof window === 'undefined') return;
  try {
    const next: StoredPrivacyState = { ...readStoredState(), ...patch };
    (Object.keys(next) as Array<keyof StoredPrivacyState>).forEach((key) => {
      if (next[key] === undefined || next[key] === '') delete next[key];
    });
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch {
    // Ignore storage quota or privacy-mode errors.
  }
}

function isEditableElement(target: EventTarget | null): boolean {
  const element = target as HTMLElement | null;
  if (!element || typeof element.tagName !== 'string') return false;
  const tag = element.tagName.toUpperCase();
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (element.isContentEditable) return true;
  return Boolean(
    element.closest?.(
      '[contenteditable="true"], [contenteditable=""], [contenteditable="plaintext-only"]'
    )
  );
}

function displayError(message: string | null | undefined): string {
  const text = String(message || '').trim();
  if (!text) return '';
  const sanitized = text.replace(
    /(?:\/(?:Users|tmp|var|private|home|root|opt)\/[^\s，。；;)]+|[A-Za-z]:\\[^\s，。；;)]+)/g,
    '[本地路径]'
  );
  return sanitized.length > 400 ? `${sanitized.slice(0, 400)}…` : sanitized;
}

function errorMessage(err: unknown): string {
  if (err instanceof Error) return displayError(err.message);
  return displayError(String(err));
}

function makeDefaultDatasetName(): string {
  const date = new Date();
  const pad = (value: number) => String(value).padStart(2, '0');
  return `privacy_review_${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(
    date.getDate()
  )}-${pad(date.getHours())}${pad(date.getMinutes())}${pad(date.getSeconds())}`;
}

function detectionKey(resultIndex: number, detectionIndex: number): string {
  return `${resultIndex}:${detectionIndex}`;
}

function sourceAssetId(result: PrivacyDetectionResult): string {
  const source = result?.source;
  if (!source) return '';
  if (source.kind === 'collection') return source.assetId || '';
  if (source.kind === 'asset') return source.assetId || source.id || '';
  return '';
}

function sourceTitle(result: PrivacyDetectionResult, asset?: MediaAsset): string {
  const title = result?.source?.title || asset?.title || '';
  return title.trim() || `图片 ${Number(result?.index ?? 0) + 1}`;
}

function jobStatusLabel(status: PrivacyDetectionJob['status']): string {
  switch (status) {
    case 'queued':
      return '排队中';
    case 'running':
      return '检测中';
    case 'canceling':
      return '取消中';
    case 'completed':
      return '已完成';
    case 'partial':
      return '部分完成';
    case 'failed':
      return '失败';
    case 'canceled':
      return '已取消';
    case 'interrupted':
      return '已中断';
    default:
      return status;
  }
}

function jobStatusTitle(status: PrivacyDetectionJob['status']): string {
  switch (status) {
    case 'queued':
      return '任务已排队，等待开始';
    case 'running':
      return '正在批量检测';
    case 'canceling':
      return '正在取消任务';
    case 'completed':
      return '批量检测完成';
    case 'partial':
      return '批量检测完成，部分图片失败';
    case 'failed':
      return '批量检测失败';
    case 'canceled':
      return '批量检测已取消';
    case 'interrupted':
      return '任务因服务重启而中断';
    default:
      return status;
  }
}

export {
  STORAGE_KEY,
  LIBRARY_SOURCE_ID,
  ACTIVE_JOB_STATUSES,
  IMAGE_EXT_RE,
  readStoredState,
  writeStoredState,
  isEditableElement,
  displayError,
  errorMessage,
  makeDefaultDatasetName,
  detectionKey,
  sourceAssetId,
  sourceTitle,
  jobStatusLabel,
  jobStatusTitle,
};
export type { StoredPrivacyState };
