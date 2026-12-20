import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { apiClient, subscribeWorkspaceEvents } from '../services/apiClient';
import type {
  AnnotationDatasetDetail,
  AnnotationDatasetSummary,
  AnnotationGeometry,
  CollectionItem,
  MediaAsset,
  PrivacyDetectionGeometry,
  PrivacyDetectionItem,
  PrivacyDetectionJob,
  PrivacyDetectionModelStatus,
  PrivacyDetectionResult,
  PrivacyDetectionSaveResult,
} from '../types/flow';
import { MaterialIcon } from './MaterialIcon';
import { FilterSelect } from './FilterSelect';
import { PrivacyModelManagerModal } from './PrivacyModelManagerModal';

interface PrivacyDetectionPageProps {
  collections: CollectionItem[];
  assets: MediaAsset[];
  getResolvedCollectionAssets: (collectionId: string) => MediaAsset[];
  onAssetsUploaded: (assets: MediaAsset[]) => void;
  onRefreshWorkspace: () => Promise<void>;
  onOpenCollection: (collectionId: string) => void;
  onToast: (message: string) => void;
}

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

interface OverlayItem {
  key: string;
  label: string;
  confidence: number | null;
  geometry: AnnotationGeometry | PrivacyDetectionGeometry;
  selected?: boolean;
  reviewed?: boolean;
  onClick?: () => void;
}

interface OverlayRect {
  left: number;
  top: number;
  width: number;
  height: number;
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

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(1, value));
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

function toAnnotationGeometry(det: PrivacyDetectionItem): AnnotationGeometry | null {
  const geometry = det?.geometry;
  if (
    geometry?.kind === 'seg' &&
    Array.isArray(geometry.points) &&
    geometry.points.length >= 3
  ) {
    const points = geometry.points
      .filter((point) => Array.isArray(point) && point.length >= 2)
      .map(
        ([x, y]) =>
          [clamp01(Number(x)), clamp01(Number(y))] as [number, number]
      );
    if (points.length >= 3) return { kind: 'seg', points };
  }
  const bbox = det?.bbox || { x: 0, y: 0, width: 0, height: 0 };
  const x = clamp01(Number(geometry?.x ?? bbox.x ?? 0));
  const y = clamp01(Number(geometry?.y ?? bbox.y ?? 0));
  const rawWidth = clamp01(Number(geometry?.width ?? bbox.width ?? 0));
  const rawHeight = clamp01(Number(geometry?.height ?? bbox.height ?? 0));
  const width = Math.min(rawWidth, 1 - x);
  const height = Math.min(rawHeight, 1 - y);
  if (!(width > 0) || !(height > 0)) return null;
  return { kind: 'bbox', x, y, w: width, h: height };
}

function toOverlayGeometry(
  det: PrivacyDetectionItem
): AnnotationGeometry | PrivacyDetectionGeometry {
  const geometry = det?.geometry;
  if (
    geometry?.kind === 'seg' &&
    Array.isArray(geometry.points) &&
    geometry.points.length >= 3
  ) {
    return { kind: 'seg', points: geometry.points };
  }
  const bbox = det?.bbox || { x: 0, y: 0, width: 0, height: 0 };
  return {
    kind: 'bbox',
    x: Number(geometry?.x ?? bbox.x ?? 0),
    y: Number(geometry?.y ?? bbox.y ?? 0),
    width: Number(geometry?.width ?? bbox.width ?? 0),
    height: Number(geometry?.height ?? bbox.height ?? 0),
  };
}

function annotationBBox(
  geometry: AnnotationGeometry | PrivacyDetectionGeometry
): { x: number; y: number; w: number; h: number } | null {
  if (!geometry) return null;
  if (geometry.kind === 'seg') {
    const points = geometry.points;
    if (!Array.isArray(points) || points.length < 3) return null;
    const xs = points.map(([x]) => clamp01(Number(x)));
    const ys = points.map(([, y]) => clamp01(Number(y)));
    const x = Math.min(...xs);
    const y = Math.min(...ys);
    const w = Math.max(...xs) - x;
    const h = Math.max(...ys) - y;
    if (!(w > 0) || !(h > 0)) return null;
    return { x, y, w, h };
  }
  const raw = geometry as {
    x?: number;
    y?: number;
    w?: number;
    h?: number;
    width?: number;
    height?: number;
  };
  const x = clamp01(Number(raw.x ?? 0));
  const y = clamp01(Number(raw.y ?? 0));
  const w = Math.min(clamp01(Number(raw.w ?? raw.width ?? 0)), 1 - x);
  const h = Math.min(clamp01(Number(raw.h ?? raw.height ?? 0)), 1 - y);
  if (!(w > 0) || !(h > 0)) return null;
  return { x, y, w, h };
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

const OverlayLayer: React.FC<{ rect: OverlayRect | null; items: OverlayItem[] }> = ({
  rect,
  items,
}) => {
  if (!rect || rect.width <= 0 || rect.height <= 0) return null;
  return (
    <div
      className="privacy-overlay-layer"
      style={{
        left: `${rect.left}px`,
        top: `${rect.top}px`,
        width: `${rect.width}px`,
        height: `${rect.height}px`,
      }}
    >
      <svg
        className="privacy-overlay-svg"
        viewBox="0 0 1 1"
        preserveAspectRatio="none"
        aria-hidden="true"
      >
        {items.map((item) => {
          const geometry = item.geometry;
          if (
            geometry.kind === 'seg' &&
            Array.isArray(geometry.points) &&
            geometry.points.length >= 3
          ) {
            const points = geometry.points
              .map(([x, y]) => `${clamp01(Number(x))},${clamp01(Number(y))}`)
              .join(' ');
            return (
              <polygon
                key={item.key}
                points={points}
                className={`privacy-overlay-shape seg ${
                  item.selected ? 'selected' : ''
                } ${item.reviewed ? 'reviewed' : ''}`}
                vectorEffect="non-scaling-stroke"
                onClick={(event) => {
                  event.stopPropagation();
                  item.onClick?.();
                }}
              />
            );
          }
          const box = annotationBBox(geometry);
          if (!box) return null;
          return (
            <rect
              key={item.key}
              x={box.x}
              y={box.y}
              width={box.w}
              height={box.h}
              className={`privacy-overlay-shape bbox ${
                item.selected ? 'selected' : ''
              } ${item.reviewed ? 'reviewed' : ''}`}
              vectorEffect="non-scaling-stroke"
              onClick={(event) => {
                event.stopPropagation();
                item.onClick?.();
              }}
            />
          );
        })}
      </svg>
      {items.map((item) => {
        const box = annotationBBox(item.geometry);
        if (!box) return null;
        const kindClass = item.geometry.kind === 'seg' ? 'seg' : 'bbox';
        return (
          <button
            key={`label-${item.key}`}
            type="button"
            className={`privacy-overlay-label ${kindClass} ${
              item.selected ? 'selected' : ''
            } ${item.reviewed ? 'reviewed' : ''}`}
            style={{ left: `${box.x * 100}%`, top: `${box.y * 100}%` }}
            onClick={(event) => {
              event.stopPropagation();
              item.onClick?.();
            }}
          >
            <span className="privacy-overlay-label-name">{item.label}</span>
            {item.confidence != null && (
              <span className="privacy-overlay-label-conf">
                {Math.round(item.confidence * 100)}%
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
};

const ImageViewport: React.FC<{
  imageUrl: string;
  alt: string;
  overlayItems: OverlayItem[];
  onStageClick?: () => void;
  emptyMessage?: string;
  errorMessage?: string;
}> = ({ imageUrl, alt, overlayItems, onStageClick, emptyMessage, errorMessage }) => {
  const stageRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const [rect, setRect] = useState<OverlayRect | null>(null);
  const [loadedUrl, setLoadedUrl] = useState<string | null>(null);
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const imgLoaded = Boolean(imageUrl) && loadedUrl === imageUrl;
  const imgFailed = Boolean(imageUrl) && failedUrl === imageUrl;

  const updateRect = useCallback(() => {
    const img = imgRef.current;
    const stage = stageRef.current;
    if (!img || !stage) return;
    const imgRect = img.getBoundingClientRect();
    const stageRect = stage.getBoundingClientRect();
    if (imgRect.width <= 0 || imgRect.height <= 0) {
      setRect(null);
      return;
    }
    setRect({
      left: imgRect.left - stageRect.left,
      top: imgRect.top - stageRect.top,
      width: imgRect.width,
      height: imgRect.height,
    });
  }, []);

  useEffect(() => {
    setRect(null);
    if (!imageUrl) return;
    const img = imgRef.current;
    if (img?.complete) {
      if (img.naturalWidth > 0) {
        setLoadedUrl(imageUrl);
        setFailedUrl(null);
      } else {
        setFailedUrl(imageUrl);
        setLoadedUrl(null);
      }
    }
    const raf = window.requestAnimationFrame(updateRect);
    const stage = stageRef.current;
    let observer: ResizeObserver | null = null;
    if (img && stage && typeof ResizeObserver !== 'undefined') {
      observer = new ResizeObserver(updateRect);
      observer.observe(img);
      observer.observe(stage);
    }
    window.addEventListener('resize', updateRect);
    return () => {
      window.cancelAnimationFrame(raf);
      observer?.disconnect();
      window.removeEventListener('resize', updateRect);
    };
  }, [imageUrl, updateRect]);

  return (
    <div
      className="privacy-canvas-stage"
      ref={stageRef}
      onClick={() => onStageClick?.()}
    >
      {!imageUrl ? (
        <div className="privacy-canvas-placeholder">
          <MaterialIcon name="hide_image" size={34} />
          <span>当前图片没有可用预览</span>
        </div>
      ) : imgFailed ? (
        <div className="privacy-canvas-placeholder error">
          <MaterialIcon name="broken_image" size={34} />
          <span>图片预览加载失败</span>
        </div>
      ) : (
        <>
          {!imgLoaded && <div className="privacy-canvas-loading">加载图片…</div>}
          <img
            key={imageUrl}
            ref={imgRef}
            src={imageUrl}
            alt={alt}
            className="privacy-canvas-img"
            onLoad={() => {
              setLoadedUrl(imageUrl);
              setFailedUrl(null);
              updateRect();
              window.requestAnimationFrame(updateRect);
            }}
            onError={() => {
              setFailedUrl(imageUrl);
              setLoadedUrl(null);
            }}
          />
          {imgLoaded && <OverlayLayer rect={rect} items={overlayItems} />}
        </>
      )}
      {emptyMessage && <div className="privacy-canvas-note">{emptyMessage}</div>}
      {errorMessage && <div className="privacy-canvas-error">{errorMessage}</div>}
    </div>
  );
};

export const PrivacyDetectionPage: React.FC<PrivacyDetectionPageProps> = ({
  collections,
  assets,
  getResolvedCollectionAssets,
  onAssetsUploaded,
  onRefreshWorkspace,
  onOpenCollection,
  onToast,
}) => {
  const storedRef = useRef<StoredPrivacyState>(readStoredState());
  const [sourceMode, setSourceMode] = useState<'collection' | 'local'>(
    storedRef.current.sourceMode || 'collection'
  );
  const [selectedCollectionId, setSelectedCollectionId] = useState<string>(
    storedRef.current.selectedCollectionId || ''
  );
  const [includeSubcollections, setIncludeSubcollections] = useState<boolean>(
    storedRef.current.includeSubcollections ?? true
  );
  const [confidence, setConfidence] = useState<number>(0.25);
  const [device, setDevice] = useState<string>('auto');

  const [localItems, setLocalItems] = useState<
    Array<{ id: string; file: File; previewUrl: string }>
  >([]);
  const [uploadedLocalAssets, setUploadedLocalAssets] = useState<MediaAsset[]>([]);
  const [dragActive, setDragActive] = useState(false);
  const localFileInputRef = useRef<HTMLInputElement>(null);
  const localCounterRef = useRef(0);
  const localItemsRef = useRef(localItems);

  const [modelStatus, setModelStatus] = useState<PrivacyDetectionModelStatus | null>(
    null
  );
  const [modelLoading, setModelLoading] = useState(true);
  const [modelError, setModelError] = useState('');
  const [downloadingModels, setDownloadingModels] = useState(false);
  const [modelManagerOpen, setModelManagerOpen] = useState(false);

  const [job, setJob] = useState<PrivacyDetectionJob | null>(null);
  const [jobLoading, setJobLoading] = useState(true);
  const [jobError, setJobError] = useState('');
  const [starting, setStarting] = useState(false);
  const [canceling, setCanceling] = useState(false);
  const jobIdRef = useRef<string | null>(null);

  const [selectedResultIndex, setSelectedResultIndex] = useState(0);
  const [selectedDetectionKey, setSelectedDetectionKey] = useState<string | null>(
    null
  );
  const [edits, setEdits] = useState<
    Record<string, { deleted?: boolean; reviewed?: boolean }>
  >({});

  const [annotationDatasets, setAnnotationDatasets] = useState<
    AnnotationDatasetSummary[]
  >([]);
  const [datasetsLoading, setDatasetsLoading] = useState(false);
  const [savedDatasetId, setSavedDatasetId] = useState<string | null>(
    storedRef.current.savedDatasetId || null
  );
  const [savedDataset, setSavedDataset] = useState<AnnotationDatasetDetail | null>(
    null
  );
  const [savedDatasetError, setSavedDatasetError] = useState('');
  const [savedDatasetLoading, setSavedDatasetLoading] = useState(false);
  const [savedAssetIndex, setSavedAssetIndex] = useState(0);

  const [saveTargetMode, setSaveTargetMode] = useState<'new' | 'existing'>('new');
  const [newDatasetName, setNewDatasetName] = useState<string>(() =>
    makeDefaultDatasetName()
  );
  const [saveDatasetId, setSaveDatasetId] = useState<string>('');
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [saveResult, setSaveResult] = useState<PrivacyDetectionSaveResult | null>(
    null
  );

  useEffect(() => {
    localItemsRef.current = localItems;
  }, [localItems]);

  useEffect(
    () => () => {
      localItemsRef.current.forEach((item) => URL.revokeObjectURL(item.previewUrl));
    },
    []
  );

  useEffect(() => {
    jobIdRef.current = job?.id || null;
  }, [job?.id]);

  const loadModelStatus = useCallback(async () => {
    setModelLoading(true);
    setModelError('');
    try {
      const status = await apiClient.getPrivacyDetectionModels();
      setModelStatus(status);
    } catch (err) {
      setModelError(errorMessage(err));
    } finally {
      setModelLoading(false);
    }
  }, []);

  const handleModelStatusChange = useCallback(
    (status: PrivacyDetectionModelStatus) => {
      setModelStatus(status);
      setModelError('');
    },
    []
  );

  const loadSavedDataset = useCallback(async (collectionId: string) => {
    setSavedDatasetId(collectionId);
    writeStoredState({ savedDatasetId: collectionId });
    setSavedDatasetLoading(true);
    setSavedDatasetError('');
    try {
      const detail = await apiClient.getAnnotationDataset(collectionId);
      setSavedDataset(detail);
      setSavedAssetIndex(0);
    } catch (err) {
      setSavedDatasetError(errorMessage(err));
      setSavedDataset(null);
    } finally {
      setSavedDatasetLoading(false);
    }
  }, []);

  const loadAnnotationDatasets = useCallback(
    async (preferId?: string | null) => {
      setDatasetsLoading(true);
      try {
        const list = await apiClient.listAnnotationDatasets();
        setAnnotationDatasets(list);
        const stored = readStoredState();
        const wanted = preferId ?? stored.savedDatasetId ?? null;
        if (wanted && list.some((item) => item.collectionId === wanted)) {
          setSavedDatasetId(wanted);
          setSaveDatasetId((prev) => prev || wanted);
          setSavedDatasetLoading(true);
          try {
            const detail = await apiClient.getAnnotationDataset(wanted);
            setSavedDataset(detail);
            setSavedAssetIndex(0);
            setSavedDatasetError('');
          } catch (err) {
            setSavedDatasetError(errorMessage(err));
          } finally {
            setSavedDatasetLoading(false);
          }
        } else if (list.length > 0) {
          setSaveDatasetId((prev) => prev || list[0].collectionId);
        } else {
          setSavedDataset(null);
          setSavedDatasetId(null);
        }
      } catch (err) {
        setSavedDatasetError(errorMessage(err));
      } finally {
        setDatasetsLoading(false);
      }
    },
    []
  );

  useEffect(() => {
    void loadModelStatus();
    void loadAnnotationDatasets();
  }, [loadModelStatus, loadAnnotationDatasets]);

  useEffect(() => {
    let cancelled = false;
    const restore = async () => {
      setJobLoading(true);
      const stored = readStoredState();
      try {
        let restored: PrivacyDetectionJob | null = null;
        if (stored.jobId) {
          try {
            const response = await apiClient.getPrivacyDetectionJob(stored.jobId);
            restored = response.job;
          } catch {
            restored = null;
          }
        }
        if (!restored) {
          const { jobs } = await apiClient.listPrivacyDetectionJobs(20);
          const chosen =
            jobs.find((item) => ACTIVE_JOB_STATUSES.has(item.status)) ||
            jobs[0] ||
            null;
          if (chosen) {
            const response = await apiClient.getPrivacyDetectionJob(chosen.id);
            restored = response.job;
          }
        }
        if (cancelled) return;
        if (restored) {
          setJob(restored);
          setSelectedResultIndex(0);
          setSelectedDetectionKey(null);
          setEdits({});
          jobIdRef.current = restored.id;
          writeStoredState({ jobId: restored.id });
        }
      } catch (err) {
        if (!cancelled) setJobError(errorMessage(err));
      } finally {
        if (!cancelled) setJobLoading(false);
      }
    };
    void restore();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    writeStoredState({
      sourceMode,
      selectedCollectionId: selectedCollectionId || undefined,
      includeSubcollections,
    });
  }, [sourceMode, selectedCollectionId, includeSubcollections]);

  useEffect(() => {
    writeStoredState({ jobId: job?.id || undefined });
  }, [job?.id]);

  useEffect(() => {
    if (!job || !ACTIVE_JOB_STATUSES.has(job.status)) return;
    let cancelled = false;
    const refresh = async () => {
      try {
        const response = await apiClient.getPrivacyDetectionJob(job.id);
        if (!cancelled) setJob(response.job);
      } catch (err) {
        if (!cancelled) setJobError(errorMessage(err));
      }
    };
    const timer = window.setInterval(refresh, 1200);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [job?.id, job?.status]);

  useEffect(() => {
    const unsubscribe = subscribeWorkspaceEvents((event) => {
      if (event.type === 'privacy_detection.progress') {
        const payload = event.payload as { job?: { id?: string } };
        const id = payload.job?.id;
        if (!id || id !== jobIdRef.current) return;
        apiClient
          .getPrivacyDetectionJob(id)
          .then((response) => {
            if (jobIdRef.current === id) setJob(response.job);
          })
          .catch(() => {});
      } else if (event.type === 'privacy_detection.result') {
        const payload = event.payload as {
          jobId?: string;
          result?: PrivacyDetectionResult;
        };
        const id = payload.jobId;
        const result = payload.result;
        if (!id || id !== jobIdRef.current || !result) return;
        setJob((prev) => {
          if (!prev || prev.id !== id) return prev;
          const existing = prev.results || [];
          if (existing.some((item) => item.index === result.index)) return prev;
          return {
            ...prev,
            results: [...existing, result].sort((a, b) => a.index - b.index),
          };
        });
      }
    });
    return unsubscribe;
  }, []);

  const collectionOptions = useMemo(() => {
    const byId = new Map(collections.map((item) => [item.id, item]));
    const pathFor = (collection: CollectionItem): string => {
      const parts = [collection.name];
      let parentId = collection.parentId;
      const guard = new Set<string>([collection.id]);
      while (parentId && !guard.has(parentId)) {
        guard.add(parentId);
        const parent = byId.get(parentId);
        if (!parent) break;
        parts.unshift(parent.name);
        parentId = parent.parentId;
      }
      return parts.join(' / ');
    };
    return collections
      .filter((item) => !item.trashed && item.datasetType !== 'annotation')
      .map((item) => ({ id: item.id, label: pathFor(item), name: item.name }))
      .sort((a, b) => a.label.localeCompare(b.label, 'zh-CN'));
  }, [collections]);

  const annotationCollectionIds = useMemo(() => {
    const childrenByParent = new Map<string, string[]>();
    const queue: string[] = [];
    for (const collection of collections) {
      if (collection.parentId) {
        const list = childrenByParent.get(collection.parentId) || [];
        list.push(collection.id);
        childrenByParent.set(collection.parentId, list);
      }
      if (collection.datasetType === 'annotation') {
        queue.push(collection.id);
      }
    }
    const ids = new Set<string>();
    while (queue.length > 0) {
      const current = queue.pop() as string;
      if (ids.has(current)) continue;
      ids.add(current);
      (childrenByParent.get(current) || []).forEach((child) =>
        queue.push(child)
      );
    }
    return ids;
  }, [collections]);

  const activeImageAssets = useMemo(
    () =>
      assets.filter(
        (asset) =>
          !asset.trashed &&
          asset.kind === 'image' &&
          !(asset.collectionId && annotationCollectionIds.has(asset.collectionId))
      ),
    [assets, annotationCollectionIds]
  );

  useEffect(() => {
    if (
      selectedCollectionId &&
      (selectedCollectionId === LIBRARY_SOURCE_ID ||
        collectionOptions.some((option) => option.id === selectedCollectionId))
    ) {
      return;
    }
    const firstWithImages = collectionOptions.find((option) =>
      getResolvedCollectionAssets(option.id).some(
        (asset) => !asset.trashed && asset.kind === 'image'
      )
    );
    setSelectedCollectionId(
      firstWithImages ? firstWithImages.id : LIBRARY_SOURCE_ID
    );
  }, [collectionOptions, selectedCollectionId, getResolvedCollectionAssets]);

  const pendingCollectionAssets = useMemo(() => {
    if (sourceMode !== 'collection') return [];
    if (!selectedCollectionId || selectedCollectionId === LIBRARY_SOURCE_ID) {
      return activeImageAssets;
    }
    const resolved = includeSubcollections
      ? getResolvedCollectionAssets(selectedCollectionId)
      : assets.filter(
          (asset) =>
            !asset.trashed &&
            asset.kind === 'image' &&
            asset.collectionId === selectedCollectionId
        );
    return resolved.filter(
      (asset) =>
        !asset.trashed &&
        asset.kind === 'image' &&
        !(asset.collectionId && annotationCollectionIds.has(asset.collectionId))
    );
  }, [
    sourceMode,
    selectedCollectionId,
    includeSubcollections,
    activeImageAssets,
    assets,
    annotationCollectionIds,
    getResolvedCollectionAssets,
  ]);

  const pendingCount =
    sourceMode === 'collection' ? pendingCollectionAssets.length : localItems.length;

  const bboxAvailableCount = modelStatus
    ? modelStatus.bbox.filter((item) => item.available).length
    : 0;
  const segAvailable = Boolean(modelStatus?.seg?.available);
  const managedModels = modelStatus?.models || [];
  const effectiveSegModel =
    managedModels.find((model) => model.kind === 'seg' && model.effective) ||
    null;
  const effectiveBboxModels = managedModels.filter(
    (model) => model.kind === 'bbox' && model.effective
  );
  const anyModelAvailable = segAvailable || bboxAvailableCount > 0;
  const modelMissing = Boolean(
    modelStatus && !anyModelAvailable && !modelStatus.autoDownload
  );

  const activeJob = Boolean(job && ACTIVE_JOB_STATUSES.has(job.status));
  const allResults = useMemo(
    () => [...(job?.results || [])].sort((a, b) => a.index - b.index),
    [job]
  );
  const assetById = useMemo(
    () => new Map(assets.map((asset) => [asset.id, asset])),
    [assets]
  );
  const selectedResult = useMemo(
    () =>
      allResults.find((result) => result.index === selectedResultIndex) ||
      allResults[0] ||
      null,
    [allResults, selectedResultIndex]
  );

  useEffect(() => {
    if (!allResults.length) {
      setSelectedResultIndex(0);
      return;
    }
    if (!allResults.some((result) => result.index === selectedResultIndex)) {
      setSelectedResultIndex(allResults[0].index);
    }
  }, [allResults, selectedResultIndex]);

  const visibleDetections = useMemo(() => {
    if (!selectedResult) return [];
    return (selectedResult.detections || [])
      .map((det, index) => {
        const key = detectionKey(selectedResult.index, index);
        const edit = edits[key];
        return {
          key,
          det,
          index,
          deleted: Boolean(edit?.deleted),
          reviewed: Boolean(edit?.reviewed),
        };
      })
      .filter((item) => !item.deleted);
  }, [selectedResult, edits]);

  useEffect(() => {
    if (
      selectedDetectionKey &&
      !visibleDetections.some((item) => item.key === selectedDetectionKey)
    ) {
      setSelectedDetectionKey(null);
    }
  }, [visibleDetections, selectedDetectionKey]);

  const keptDetections = useMemo(() => {
    const items: Array<{
      key: string;
      assetId: string;
      label: string;
      geometry: AnnotationGeometry;
      confidence: number | null;
      model: string;
      reviewed: boolean;
    }> = [];
    let unsaveable = 0;
    for (const result of allResults) {
      const assetId = sourceAssetId(result);
      const detections = result.detections || [];
      for (let index = 0; index < detections.length; index += 1) {
        const key = detectionKey(result.index, index);
        if (edits[key]?.deleted) continue;
        if (!assetId) {
          unsaveable += 1;
          continue;
        }
        const det = detections[index];
        const geometry = toAnnotationGeometry(det);
        if (!geometry) continue;
        items.push({
          key,
          assetId,
          label: det.label || 'unknown',
          geometry,
          confidence:
            typeof det.confidence === 'number' && Number.isFinite(det.confidence)
              ? det.confidence
              : null,
          model: det.model || '',
          reviewed: Boolean(edits[key]?.reviewed),
        });
      }
    }
    return { items, unsaveable };
  }, [allResults, edits]);

  const keptCount = keptDetections.items.length;
  const reviewedCount = keptDetections.items.filter((item) => item.reviewed).length;
  const saveableAssetIds = useMemo(() => {
    const ids = new Set<string>();
    for (const result of allResults) {
      if (result.status !== 'ok' && result.status !== 'empty') continue;
      const assetId = sourceAssetId(result);
      if (assetId) ids.add(assetId);
    }
    return Array.from(ids);
  }, [allResults]);

  const existingDatasetNames = useMemo(() => {
    const names = new Set<string>();
    collections
      .filter((item) => !item.trashed)
      .forEach((item) => names.add(item.name.trim().toLowerCase()));
    annotationDatasets.forEach((item) =>
      names.add(item.name.trim().toLowerCase())
    );
    return names;
  }, [collections, annotationDatasets]);

  const newNameTrimmed = newDatasetName.trim();
  const nameConflict = useMemo(() => {
    if (saveTargetMode !== 'new') return '';
    if (!newNameTrimmed) return '请输入新标注数据集名称';
    if (existingDatasetNames.has(newNameTrimmed.toLowerCase())) {
      return `已存在同名集合或数据集“${newNameTrimmed}”，请换一个名称（不会覆盖现有内容）`;
    }
    return '';
  }, [saveTargetMode, newNameTrimmed, existingDatasetNames]);

  const targetError =
    saveTargetMode === 'existing' && !saveDatasetId
      ? '请选择目标标注数据集'
      : nameConflict;
  const canSave =
    saveableAssetIds.length > 0 &&
    !saving &&
    !activeJob &&
    !targetError &&
    !jobLoading;
  const canStart =
    !starting && !activeJob && pendingCount > 0 && !modelMissing;

  const existingTargetSummary =
    annotationDatasets.find((item) => item.collectionId === saveDatasetId) || null;
  const selectedSaveTargetName =
    saveTargetMode === 'new'
      ? newNameTrimmed
      : existingTargetSummary?.name || savedDataset?.name || '';

  const selectedAssetId = selectedResult ? sourceAssetId(selectedResult) : '';
  const selectedAsset = selectedAssetId
    ? assetById.get(selectedAssetId)
    : undefined;
  const selectedOverlayItems: OverlayItem[] = useMemo(() => {
    if (!selectedResult) return [];
    return (selectedResult.detections || [])
      .map((det, index) => {
        const key = detectionKey(selectedResult.index, index);
        if (edits[key]?.deleted) return null;
        return {
          key,
          label: det.label || 'unknown',
          confidence:
            typeof det.confidence === 'number' ? det.confidence : null,
          geometry: toOverlayGeometry(det),
          selected: key === selectedDetectionKey,
          reviewed: Boolean(edits[key]?.reviewed),
          onClick: () => setSelectedDetectionKey(key),
        };
      })
      .filter(Boolean) as OverlayItem[];
  }, [selectedResult, edits, selectedDetectionKey]);

  const failedAssetIds = useMemo(
    () =>
      allResults
        .filter((result) => result.status === 'error')
        .map(sourceAssetId)
        .filter(Boolean),
    [allResults]
  );

  const currentSource = job?.current?.source;
  const currentSourceAssetId =
    currentSource?.kind === 'collection'
      ? currentSource.assetId
      : currentSource?.id;
  const currentAsset = currentSourceAssetId
    ? assetById.get(currentSourceAssetId)
    : undefined;
  const currentTitle =
    currentSource?.title ||
    currentAsset?.title ||
    (job?.current ? `第 ${job.current.index + 1} 张` : '');

  const savedAsset =
    savedDataset?.assets?.[savedAssetIndex] || savedDataset?.assets?.[0] || null;
  const savedAssets = savedDataset?.assets || [];
  const savedOverlayItems: OverlayItem[] = useMemo(() => {
    if (!savedAsset) return [];
    return (savedAsset.annotations || []).map((annotation) => ({
      key: annotation.id,
      label: annotation.label,
      confidence: annotation.confidence,
      geometry: annotation.geometry,
      reviewed: annotation.reviewed,
    }));
  }, [savedAsset]);

  const applyJob = useCallback((next: PrivacyDetectionJob) => {
    jobIdRef.current = next.id;
    setJob(next);
    setSelectedResultIndex(0);
    setSelectedDetectionKey(null);
    setEdits({});
    setJobError('');
    writeStoredState({ jobId: next.id });
  }, []);

  const addLocalFiles = useCallback((files: FileList | File[]) => {
    const incoming = Array.from(files).filter((file) => {
      if (file.type.startsWith('image/')) return true;
      return IMAGE_EXT_RE.test(file.name || '');
    });
    if (!incoming.length) return;
    setSourceMode('local');
    setUploadedLocalAssets([]);
    setLocalItems((prev) => {
      const next = [...prev];
      const seen = new Set(
        prev.map(
          (item) =>
            `${item.file.name}:${item.file.size}:${item.file.lastModified}`
        )
      );
      for (const file of incoming) {
        const key = `${file.name}:${file.size}:${file.lastModified}`;
        if (seen.has(key)) continue;
        seen.add(key);
        localCounterRef.current += 1;
        next.push({
          id: `local-${localCounterRef.current}`,
          file,
          previewUrl: URL.createObjectURL(file),
        });
      }
      return next;
    });
  }, []);

  const removeLocalItem = useCallback((id: string) => {
    setLocalItems((prev) => {
      const target = prev.find((item) => item.id === id);
      if (target) URL.revokeObjectURL(target.previewUrl);
      return prev.filter((item) => item.id !== id);
    });
    setUploadedLocalAssets([]);
  }, []);

  const clearLocalItems = useCallback(() => {
    setLocalItems((prev) => {
      prev.forEach((item) => URL.revokeObjectURL(item.previewUrl));
      return [];
    });
    setUploadedLocalAssets([]);
  }, []);

  const startDetection = useCallback(async () => {
    if (starting || activeJob) return;
    setJobError('');
    setSaveError('');
    setSaveResult(null);
    setStarting(true);
    try {
      let response: { job: PrivacyDetectionJob };
      if (sourceMode === 'collection') {
        if (pendingCollectionAssets.length === 0) {
          throw new Error('所选来源没有可检测的图片');
        }
        const selectedCollection = collections.find(
          (item) => item.id === selectedCollectionId
        );
        const canUseCollectionSource =
          selectedCollectionId !== LIBRARY_SOURCE_ID &&
          !(selectedCollection?.sourceCollectionIds?.length);
        response = await apiClient.createPrivacyDetectionJob(
          canUseCollectionSource
            ? {
                collectionIds: [selectedCollectionId],
                confidence,
                device,
                includeSubcollections,
              }
            : {
                assetIds: pendingCollectionAssets.map((asset) => asset.id),
                confidence,
                device,
              }
        );
      } else {
        if (localItems.length === 0) {
          throw new Error('请先拖入或选择本地图像');
        }
        let uploaded = uploadedLocalAssets;
        if (uploaded.length !== localItems.length) {
          const uploadResponse = await apiClient.uploadAssets(
            localItems.map((item) => item.file),
            null
          );
          uploaded = uploadResponse.assets.filter((asset) => asset.kind === 'image');
          setUploadedLocalAssets(uploaded);
          onAssetsUploaded(uploaded);
        }
        const assetIds = uploaded.map((asset) => asset.id);
        if (assetIds.length === 0) {
          throw new Error('没有可检测的本地图片');
        }
        response = await apiClient.createPrivacyDetectionJob({
          assetIds,
          confidence,
          device,
        });
      }
      applyJob(response.job);
    } catch (err) {
      setJobError(errorMessage(err));
    } finally {
      setStarting(false);
    }
  }, [
    starting,
    activeJob,
    sourceMode,
    pendingCollectionAssets,
    collections,
    selectedCollectionId,
    includeSubcollections,
    confidence,
    device,
    localItems,
    uploadedLocalAssets,
    onAssetsUploaded,
    applyJob,
  ]);

  const cancelDetection = useCallback(async () => {
    if (!job || !ACTIVE_JOB_STATUSES.has(job.status) || canceling) return;
    setCanceling(true);
    setJobError('');
    try {
      const response = await apiClient.cancelPrivacyDetectionJob(job.id);
      setJob(response.job);
    } catch (err) {
      setJobError(errorMessage(err));
    } finally {
      setCanceling(false);
    }
  }, [job, canceling]);

  const restartDetection = useCallback(async () => {
    if (sourceMode === 'collection' && pendingCollectionAssets.length > 0) {
      await startDetection();
      return;
    }
    if (sourceMode === 'local' && localItems.length > 0) {
      await startDetection();
      return;
    }
    const assetIds = Array.from(
      new Set(allResults.map(sourceAssetId).filter(Boolean))
    );
    if (!assetIds.length) {
      setJobError('没有可重新检测的图片');
      return;
    }
    setStarting(true);
    setJobError('');
    try {
      const response = await apiClient.createPrivacyDetectionJob({
        assetIds,
        confidence,
        device,
      });
      applyJob(response.job);
    } catch (err) {
      setJobError(errorMessage(err));
    } finally {
      setStarting(false);
    }
  }, [
    sourceMode,
    pendingCollectionAssets.length,
    localItems.length,
    startDetection,
    allResults,
    confidence,
    device,
    applyJob,
  ]);

  const retryFailed = useCallback(async () => {
    if (!failedAssetIds.length) return;
    setStarting(true);
    setJobError('');
    try {
      const response = await apiClient.createPrivacyDetectionJob({
        assetIds: failedAssetIds,
        confidence,
        device,
      });
      applyJob(response.job);
    } catch (err) {
      setJobError(errorMessage(err));
    } finally {
      setStarting(false);
    }
  }, [failedAssetIds, confidence, device, applyJob]);

  const downloadModels = useCallback(async () => {
    if (downloadingModels) return;
    setDownloadingModels(true);
    setModelError('');
    try {
      await apiClient.downloadPrivacyDetectionModels();
      await loadModelStatus();
      onToast('bbox 回退模型已下载并校验');
    } catch (err) {
      setModelError(errorMessage(err));
    } finally {
      setDownloadingModels(false);
    }
  }, [downloadingModels, loadModelStatus, onToast]);

  const deleteDetection = useCallback((key: string) => {
    setEdits((prev) => ({
      ...prev,
      [key]: { ...prev[key], deleted: true },
    }));
    setSelectedDetectionKey((prev) => (prev === key ? null : prev));
  }, []);

  const toggleReviewed = useCallback((key: string, nextValue?: boolean) => {
    setEdits((prev) => {
      const current = Boolean(prev[key]?.reviewed);
      return {
        ...prev,
        [key]: { ...prev[key], reviewed: nextValue ?? !current },
      };
    });
  }, []);

  const markResultReviewed = useCallback(
    (result: PrivacyDetectionResult, reviewed: boolean) => {
      setEdits((prev) => {
        const next = { ...prev };
        (result.detections || []).forEach((_, index) => {
          const key = detectionKey(result.index, index);
          if (next[key]?.deleted) return;
          next[key] = { ...next[key], reviewed };
        });
        return next;
      });
    },
    []
  );

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Delete' && event.key !== 'Backspace') return;
      if (event.isComposing || event.keyCode === 229) return;
      if (
        isEditableElement(event.target) ||
        isEditableElement(document.activeElement)
      ) {
        return;
      }
      if (!selectedDetectionKey) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      event.preventDefault();
      event.stopPropagation();
      deleteDetection(selectedDetectionKey);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [selectedDetectionKey, deleteDetection]);

  const saveAnnotations = useCallback(async () => {
    if (!canSave) return;
    setSaving(true);
    setSaveError('');
    try {
      const detections = keptDetections.items.map((item) => ({
        assetId: item.assetId,
        label: item.label,
        geometry: item.geometry,
        confidence: item.confidence,
        model: item.model,
        sourceRun: job?.id || '',
        reviewed: item.reviewed,
      }));
      const response = await apiClient.savePrivacyDetectionAnnotations({
        name: saveTargetMode === 'new' ? newNameTrimmed : undefined,
        datasetId: saveTargetMode === 'existing' ? saveDatasetId : undefined,
        sourceCollectionId:
          sourceMode === 'collection' &&
          selectedCollectionId !== LIBRARY_SOURCE_ID
            ? selectedCollectionId
            : undefined,
        model:
          job?.model?.seg?.version ||
          job?.model?.bbox?.[0]?.version ||
          '',
        sourceRun: job?.id || '',
        jobId: job?.id || '',
        assetIds: saveableAssetIds,
        detections,
      });
      setSaveResult(response);
      setSavedDataset(response.dataset);
      setSavedDatasetId(response.dataset.collectionId);
      setSavedAssetIndex(0);
      setSaveDatasetId(response.dataset.collectionId);
      setSaveTargetMode('existing');
      setNewDatasetName(makeDefaultDatasetName());
      writeStoredState({ savedDatasetId: response.dataset.collectionId });
      await loadAnnotationDatasets(response.dataset.collectionId);
      await onRefreshWorkspace();
      onToast(
        `已保存：新增 ${response.addedAnnotations} 条标注 / ${response.addedAssets} 张图到“${response.target.name}”`
      );
    } catch (err) {
      setSaveError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }, [
    canSave,
    keptDetections.items,
    saveableAssetIds,
    job,
    saveTargetMode,
    newNameTrimmed,
    saveDatasetId,
    sourceMode,
    selectedCollectionId,
    loadAnnotationDatasets,
    onRefreshWorkspace,
    onToast,
  ]);

  const modelDependencyHint =
    modelStatus && !modelStatus.dependencies.ultralytics
      ? '未检测到 ultralytics 依赖；可执行 pip install "ultralytics>=8.3" 后重启服务。'
      : '';

  return (
    <div
      className={`privacy-page ${dragActive ? 'drag-over' : ''}`}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes('Files')) return;
        event.preventDefault();
        event.stopPropagation();
        setDragActive(true);
      }}
      onDragLeave={(event) => {
        if (
          event.relatedTarget &&
          event.currentTarget.contains(event.relatedTarget as Node)
        ) {
          return;
        }
        setDragActive(false);
      }}
      onDrop={(event) => {
        if (!event.dataTransfer.files || event.dataTransfer.files.length === 0) {
          return;
        }
        event.preventDefault();
        event.stopPropagation();
        setDragActive(false);
        addLocalFiles(event.dataTransfer.files);
      }}
    >
      <input
        ref={localFileInputRef}
        type="file"
        accept="image/*"
        multiple
        hidden
        onChange={(event) => {
          if (event.target.files && event.target.files.length > 0) {
            addLocalFiles(event.target.files);
          }
          event.target.value = '';
        }}
      />

      <div className="privacy-page-inner">
        <div className="privacy-hero">
          <div>
            <span className="privacy-eyebrow">独立隐私工具</span>
            <h2>隐私检测</h2>
            <p>
              从集合或本地图像发起批量检测，按原图坐标查看 seg polygon / bbox
              叠加结果，人工复核后保存为新的或指定的标注数据集。
            </p>
          </div>
          <div className="privacy-hero-badges">
            <span className="privacy-hero-badge">
              <MaterialIcon name="shield" size={15} />
              seg 优先 · bbox 回退
            </span>
            <span className="privacy-hero-badge">
              <MaterialIcon name="lock" size={15} />
              不写入日志/遥测
            </span>
          </div>
        </div>

        <div className="privacy-layout">
          <section className="privacy-side-column">
            <div className="privacy-card">
              <div className="privacy-card-head">
                <div>
                  <span className="privacy-step">1</span>
                  <h3>选择来源</h3>
                </div>
                <span className="privacy-pending-pill">待处理 {pendingCount} 张</span>
              </div>
              <div className="privacy-source-tabs" role="tablist" aria-label="来源类型">
                <button
                  type="button"
                  role="tab"
                  aria-selected={sourceMode === 'collection'}
                  className={`privacy-tab ${sourceMode === 'collection' ? 'active' : ''}`}
                  onClick={() => setSourceMode('collection')}
                >
                  <MaterialIcon name="folder" size={16} />
                  <span>从集合选择</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={sourceMode === 'local'}
                  className={`privacy-tab ${sourceMode === 'local' ? 'active' : ''}`}
                  onClick={() => setSourceMode('local')}
                >
                  <MaterialIcon name="upload_file" size={16} />
                  <span>本地图像</span>
                </button>
              </div>

              {sourceMode === 'collection' ? (
                <div className="privacy-source-body">
                  <label className="privacy-field">
                    <span>来源集合</span>
                    <FilterSelect
                      ariaLabel="选择来源集合"
                      value={selectedCollectionId}
                      onChange={(val) => setSelectedCollectionId(val)}
                      options={[
                        { value: LIBRARY_SOURCE_ID, label: '素材库（全部图片）' },
                        ...collectionOptions.map((option) => ({
                          value: option.id,
                          label: option.label,
                        })),
                      ]}
                    />
                  </label>
                  {selectedCollectionId !== LIBRARY_SOURCE_ID && (
                    <label className="privacy-checkbox-row">
                      <input
                        type="checkbox"
                        checked={includeSubcollections}
                        onChange={(event) =>
                          setIncludeSubcollections(event.target.checked)
                        }
                      />
                      <span>包含子集合</span>
                    </label>
                  )}
                  {pendingCount === 0 && (
                    <div className="privacy-inline-empty">
                      所选集合暂无图片，请选择其他集合或改用本地图像。
                    </div>
                  )}
                  {pendingCollectionAssets.length > 0 && (
                    <div className="privacy-source-preview-strip">
                      {pendingCollectionAssets.slice(0, 6).map((asset) => (
                        <img
                          key={asset.id}
                          src={asset.thumbnailUrl}
                          alt=""
                          className="privacy-source-thumb"
                        />
                      ))}
                      {pendingCollectionAssets.length > 6 && (
                        <span className="privacy-source-more">
                          +{pendingCollectionAssets.length - 6}
                        </span>
                      )}
                    </div>
                  )}
                </div>
              ) : (
                <div className="privacy-source-body">
                  <div
                    className={`privacy-dropzone ${dragActive ? 'active' : ''}`}
                    role="button"
                    tabIndex={0}
                    onClick={() => localFileInputRef.current?.click()}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter' || event.key === ' ') {
                        event.preventDefault();
                        localFileInputRef.current?.click();
                      }
                    }}
                  >
                    <MaterialIcon name="upload_file" size={26} />
                    <strong>拖入本地图像，或点击选择</strong>
                    <span>支持多张图片；开始检测时才写入工作区素材</span>
                  </div>
                  {localItems.length > 0 && (
                    <>
                      <div className="privacy-local-grid">
                        {localItems.map((item) => (
                          <div key={item.id} className="privacy-local-item">
                            <img src={item.previewUrl} alt="" />
                            <button
                              type="button"
                              className="privacy-icon-btn"
                              aria-label="移除本地图像"
                              onClick={() => removeLocalItem(item.id)}
                            >
                              <MaterialIcon name="close" size={14} />
                            </button>
                          </div>
                        ))}
                      </div>
                      <div className="privacy-local-actions">
                        <span>已选 {localItems.length} 张</span>
                        <button
                          type="button"
                          className="privacy-link-btn"
                          onClick={clearLocalItems}
                        >
                          清空
                        </button>
                      </div>
                    </>
                  )}
                </div>
              )}

              <div className="privacy-run-options">
                <label className="privacy-field compact">
                  <span>置信度阈值</span>
                  <input
                    type="number"
                    min={0}
                    max={1}
                    step={0.05}
                    value={confidence}
                    onChange={(event) => {
                      const value = Number(event.target.value);
                      setConfidence(
                        Number.isFinite(value)
                          ? Math.max(0, Math.min(1, value))
                          : 0.25
                      );
                    }}
                  />
                </label>
                <label className="privacy-field compact">
                  <span>设备</span>
                  <FilterSelect
                    ariaLabel="选择检测设备"
                    value={device}
                    onChange={(val) => setDevice(val)}
                    options={[
                      { value: 'auto', label: '自动' },
                      { value: 'cpu', label: 'CPU' },
                      { value: 'mps', label: 'MPS' },
                      { value: 'cuda:0', label: 'CUDA:0' },
                    ]}
                  />
                </label>
              </div>

              <div className="privacy-run-actions">
                {activeJob ? (
                  <button
                    type="button"
                    className="pairing-btn danger"
                    disabled={canceling || job?.status === 'canceling'}
                    onClick={() => void cancelDetection()}
                  >
                    <MaterialIcon name="stop_circle" size={16} />
                    <span>
                      {canceling || job?.status === 'canceling'
                        ? '取消中…'
                        : '取消批量检测'}
                    </span>
                  </button>
                ) : (
                  <button
                    type="button"
                    className="editor-primary-pill"
                    disabled={!canStart}
                    onClick={() => void startDetection()}
                  >
                    <MaterialIcon
                      name={starting ? 'progress_activity' : 'play_arrow'}
                      size={16}
                      className={starting ? 'spin' : undefined}
                    />
                    <span>{starting ? '正在启动…' : '开始批量检测'}</span>
                  </button>
                )}
                {modelMissing && (
                  <button
                    type="button"
                    className="pairing-btn"
                    disabled={downloadingModels}
                    onClick={() => void downloadModels()}
                  >
                    <MaterialIcon name="download" size={16} />
                    <span>
                      {downloadingModels ? '下载中…' : '下载 bbox 回退模型'}
                    </span>
                  </button>
                )}
              </div>
              {jobError && (
                <div className="privacy-alert error" role="alert">
                  {jobError}
                </div>
              )}
            </div>

            <div className="privacy-card">
              <div className="privacy-card-head">
                <div>
                  <span className="privacy-step">2</span>
                  <h3>检测模型</h3>
                </div>
                <div className="privacy-model-card-head-actions">
                  {modelLoading && (
                    <span className="privacy-muted">检查中…</span>
                  )}
                  <button
                    type="button"
                    className="pairing-btn privacy-manage-models-btn"
                    onClick={() => setModelManagerOpen(true)}
                    aria-haspopup="dialog"
                  >
                    <MaterialIcon name="tune" size={15} />
                    <span>管理模型</span>
                  </button>
                </div>
              </div>
              {modelStatus ? (
                <>
                  <div className="privacy-model-row">
                    <span className="privacy-model-name">
                      实例分割（seg 优先）
                      {effectiveSegModel ? ` · ${effectiveSegModel.name}` : ''}
                    </span>
                    <span
                      className={`privacy-model-state ${
                        modelStatus.seg.available ? 'ok' : 'off'
                      }`}
                    >
                      {modelStatus.seg.available ? '可用' : '未配置'}
                    </span>
                  </div>
                  <div className="privacy-model-row">
                    <span className="privacy-model-name">
                      bbox 回退
                      {effectiveBboxModels.length
                        ? ` · ${effectiveBboxModels
                            .map((model) => model.name)
                            .join(' / ')}`
                        : ''}
                    </span>
                    <span
                      className={`privacy-model-state ${
                        bboxAvailableCount === modelStatus.bbox.length &&
                        bboxAvailableCount > 0
                          ? 'ok'
                          : 'warn'
                      }`}
                    >
                      {bboxAvailableCount}/{modelStatus.bbox.length} 可用
                    </span>
                  </div>
                  <div className="privacy-model-meta">
                    <span>设备：{modelStatus.device}</span>
                    <span>
                      ultralytics：{modelStatus.dependencies.ultralytics ? '已安装' : '未安装'}
                    </span>
                  </div>
                  {modelMissing && (
                    <div className="privacy-alert warning">
                      <strong>模型缺失</strong>
                      <span>
                        未找到可用的分割或 bbox 权重。请下载 bbox
                        回退模型，或将分割权重放入 models/privacy_detection/seg/。
                      </span>
                    </div>
                  )}
                  {!modelMissing && !modelStatus.seg.available && (
                    <div className="privacy-hint">
                      当前没有分割权重，将使用 bbox 回退结果（无 polygon）。
                    </div>
                  )}
                  {modelStatus.autoDownload &&
                    !modelMissing &&
                    !modelStatus.seg.available &&
                    bboxAvailableCount < modelStatus.bbox.length && (
                      <div className="privacy-hint">
                        任务开始时会自动下载并校验缺失的 bbox 回退权重。
                      </div>
                    )}
                  {modelDependencyHint && (
                    <div className="privacy-hint warning-text">
                      {modelDependencyHint}
                    </div>
                  )}
                </>
              ) : (
                <div className="privacy-hint">
                  {modelLoading
                    ? '正在读取模型状态…'
                    : modelError || '无法读取模型状态'}
                </div>
              )}
              {modelError && (
                <div className="privacy-alert error">{modelError}</div>
              )}
              <div className="privacy-model-note">
                策略：优先实例分割 polygon；模型不支持、无 polygon
                或推理失败时逐图回退 bbox。
              </div>
            </div>
          </section>

          <section className="privacy-main-column">
            {jobLoading ? (
              <div className="privacy-card privacy-loading-card">
                <MaterialIcon
                  name="progress_activity"
                  size={18}
                  className="spin"
                />
                <span>正在恢复最近一次检测任务…</span>
              </div>
            ) : job ? (
              <div className="privacy-card privacy-job-card">
                <div className="privacy-job-head">
                  <div>
                    <span className="privacy-eyebrow">检测任务</span>
                    <h3>{jobStatusTitle(job.status)}</h3>
                  </div>
                  <span className={`privacy-job-pill ${job.status}`}>
                    {jobStatusLabel(job.status)}
                  </span>
                </div>
                <div className="privacy-progress-track">
                  <div
                    className="privacy-progress-fill"
                    style={{
                      width: `${Math.max(0, Math.min(100, job.percent || 0))}%`,
                    }}
                  />
                </div>
                <div className="privacy-job-stats">
                  <span>
                    {job.processed}/{job.total} 已处理
                  </span>
                  <span>成功 {job.completed}</span>
                  <span>失败 {job.failed}</span>
                  <span>{job.percent}%</span>
                </div>
                {job.current && activeJob && currentTitle && (
                  <div className="privacy-job-current">正在处理：{currentTitle}</div>
                )}
                {job.model?.warnings && job.model.warnings.length > 0 && (
                  <details className="privacy-warnings">
                    <summary>模型提示（{job.model.warnings.length}）</summary>
                    <ul>
                      {job.model.warnings.map((warning, index) => (
                        <li key={index}>{displayError(warning)}</li>
                      ))}
                    </ul>
                  </details>
                )}
                {job.status === 'partial' && (
                  <div className="privacy-alert warning">
                    <span>部分图片失败（{job.failed} 张），已保留成功结果。</span>
                    {failedAssetIds.length > 0 && (
                      <button
                        type="button"
                        className="privacy-link-btn"
                        onClick={() => void retryFailed()}
                      >
                        重试失败项
                      </button>
                    )}
                  </div>
                )}
                {job.status === 'canceled' && (
                  <div className="privacy-alert info">
                    <span>
                      任务已取消，已保留 {(job.results || []).length} 张结果。
                    </span>
                    <button
                      type="button"
                      className="privacy-link-btn"
                      onClick={() => void restartDetection()}
                    >
                      重新检测
                    </button>
                  </div>
                )}
                {job.status === 'interrupted' && (
                  <div className="privacy-alert warning">
                    <span>
                      服务重启导致任务中断，已保留 {(job.results || []).length} 张结果。
                    </span>
                    <button
                      type="button"
                      className="privacy-link-btn"
                      onClick={() => void restartDetection()}
                    >
                      重新检测
                    </button>
                  </div>
                )}
                {job.status === 'failed' && (
                  <div className="privacy-alert error">
                    <span>{displayError(job.error) || '检测任务失败'}</span>
                    <button
                      type="button"
                      className="privacy-link-btn"
                      onClick={() => void restartDetection()}
                    >
                      重试
                    </button>
                  </div>
                )}
                {job.status === 'completed' &&
                  job.completed > 0 &&
                  allResults.length > 0 &&
                  allResults.every((result) => result.status === 'empty') && (
                    <div className="privacy-alert info">
                      本批未检测到隐私部位，可调整置信度或更换图片后重试。
                    </div>
                  )}
                {jobError && (
                  <div className="privacy-alert error" role="alert">
                    {jobError}
                  </div>
                )}
              </div>
            ) : (
              <div className="privacy-card privacy-empty-intro">
                <MaterialIcon name="privacy_tip" size={34} />
                <div>
                  <h3>开始一次隐私检测</h3>
                  <p>
                    在左侧选择来源集合并开始批量检测；也可以切换到「本地图像」拖入图片。
                    检测完成后在此查看叠加结果，确认或删除标注，再保存为标注数据集。
                  </p>
                </div>
              </div>
            )}

            {job && activeJob && allResults.length === 0 && (
              <div className="privacy-card privacy-loading-card">
                <MaterialIcon
                  name="progress_activity"
                  size={18}
                  className="spin"
                />
                <span>{job.stage || '正在准备检测…'}</span>
              </div>
            )}

            {allResults.length > 0 && (
              <div className="privacy-card privacy-results-card">
                <div className="privacy-results-head">
                  <div>
                    <span className="privacy-eyebrow">结果复核</span>
                    <h3>逐图叠加与人工确认</h3>
                  </div>
                  <span className="privacy-muted">
                    共 {allResults.length} 张 · 保留 {keptCount} 条标注
                  </span>
                </div>
                <div className="privacy-results-layout">
                  <div className="privacy-result-list" role="list">
                    {allResults.map((result) => {
                      const assetId = sourceAssetId(result);
                      const asset = assetId ? assetById.get(assetId) : undefined;
                      const visibleCount = (result.detections || []).filter(
                        (_, index) =>
                          !edits[detectionKey(result.index, index)]?.deleted
                      ).length;
                      return (
                        <button
                          key={result.index}
                          type="button"
                          role="listitem"
                          className={`privacy-result-item ${
                            selectedResult?.index === result.index ? 'active' : ''
                          }`}
                          onClick={() => {
                            setSelectedResultIndex(result.index);
                            setSelectedDetectionKey(null);
                          }}
                        >
                          <div className="privacy-result-thumb">
                            {asset?.thumbnailUrl ? (
                              <img src={asset.thumbnailUrl} alt="" />
                            ) : (
                              <MaterialIcon name="image" size={18} />
                            )}
                          </div>
                          <div className="privacy-result-meta">
                            <span className="privacy-result-name">
                              {sourceTitle(result, asset)}
                            </span>
                            <span className="privacy-result-sub">
                              {result.status === 'error'
                                ? '处理失败'
                                : result.status === 'empty'
                                  ? '无检测'
                                  : `${result.engine === 'seg' ? 'seg' : 'bbox'} · ${visibleCount} 条`}
                            </span>
                          </div>
                          <span
                            className={`privacy-status-dot ${result.status}`}
                            aria-hidden="true"
                          />
                        </button>
                      );
                    })}
                  </div>

                  <div className="privacy-viewer-column">
                    {selectedResult ? (
                      <>
                        <div className="privacy-viewer-head">
                          <div className="privacy-viewer-title">
                            <strong>
                              {sourceTitle(selectedResult, selectedAsset)}
                            </strong>
                            <span
                              className={`privacy-engine-badge ${
                                selectedResult.engine || 'none'
                              }`}
                            >
                              {selectedResult.engine === 'seg'
                                ? 'seg polygon'
                                : selectedResult.engine === 'bbox'
                                  ? 'bbox 回退'
                                  : selectedResult.status === 'error'
                                    ? '失败'
                                    : '无检测'}
                            </span>
                            {selectedResult.status === 'empty' && (
                              <span className="privacy-muted">
                                未检测到隐私部位
                              </span>
                            )}
                            {selectedResult.fallbackReason && (
                              <span
                                className="privacy-muted"
                                title={displayError(selectedResult.fallbackReason)}
                              >
                                回退原因：{displayError(selectedResult.fallbackReason)}
                              </span>
                            )}
                          </div>
                          <div className="privacy-viewer-actions">
                            <button
                              type="button"
                              className="pairing-btn"
                              disabled={visibleDetections.length === 0}
                              onClick={() =>
                                markResultReviewed(selectedResult, true)
                              }
                            >
                              <MaterialIcon name="done_all" size={15} />
                              <span>确认本图</span>
                            </button>
                            <button
                              type="button"
                              className="pairing-btn"
                              disabled={visibleDetections.length === 0}
                              onClick={() =>
                                markResultReviewed(selectedResult, false)
                              }
                            >
                              <span>取消复核</span>
                            </button>
                          </div>
                        </div>

                        <ImageViewport
                          imageUrl={selectedAsset?.thumbnailUrl || ''}
                          alt={sourceTitle(selectedResult, selectedAsset)}
                          overlayItems={selectedOverlayItems}
                          onStageClick={() => setSelectedDetectionKey(null)}
                          emptyMessage={
                            selectedResult.status === 'empty'
                              ? '未检测到隐私部位'
                              : undefined
                          }
                          errorMessage={
                            selectedResult.status === 'error'
                              ? displayError(selectedResult.error) ||
                                '图片处理失败'
                              : undefined
                          }
                        />

                        {selectedResult.status === 'error' && (
                          <div className="privacy-inline-recovery">
                            <button
                              type="button"
                              className="pairing-btn"
                              onClick={() => void retryFailed()}
                            >
                              <MaterialIcon name="refresh" size={15} />
                              <span>重试失败项</span>
                            </button>
                          </div>
                        )}
                        {selectedResult.status === 'ok' &&
                          visibleDetections.length === 0 && (
                            <div className="privacy-inline-empty">
                              本图所有标注已删除；可从左侧选择其他图片或重新检测。
                            </div>
                          )}

                        {visibleDetections.length > 0 && (
                          <div className="privacy-detection-list">
                            <div className="privacy-detection-list-head">
                              <span>本图标注（{visibleDetections.length}）</span>
                              <span className="privacy-kbd-hint">
                                选中后按 Delete / Backspace 删除
                              </span>
                            </div>
                            {visibleDetections.map(({ key, det, reviewed }) => {
                              const selected = key === selectedDetectionKey;
                              const geometry = toOverlayGeometry(det);
                              return (
                                <div
                                  key={key}
                                  className={`privacy-detection-row ${
                                    selected ? 'selected' : ''
                                  } ${reviewed ? 'reviewed' : ''}`}
                                  onClick={() => setSelectedDetectionKey(key)}
                                >
                                  <button
                                    type="button"
                                    className={`privacy-review-toggle ${
                                      reviewed ? 'on' : ''
                                    }`}
                                    aria-pressed={reviewed}
                                    title={reviewed ? '取消已复核' : '标记已复核'}
                                    onClick={(event) => {
                                      event.stopPropagation();
                                      toggleReviewed(key);
                                    }}
                                  >
                                    <MaterialIcon
                                      name={
                                        reviewed
                                          ? 'check_circle'
                                          : 'radio_button_unchecked'
                                      }
                                      size={18}
                                    />
                                  </button>
                                  <div className="privacy-detection-main">
                                    <div className="privacy-detection-title">
                                      <span>{det.label || 'unknown'}</span>
                                      <span className="privacy-kind-badge">
                                        {geometry.kind === 'seg' ? 'seg' : 'bbox'}
                                      </span>
                                    </div>
                                    <div className="privacy-detection-meta">
                                      <span>
                                        置信度{' '}
                                        {typeof det.confidence === 'number'
                                          ? `${Math.round(det.confidence * 100)}%`
                                          : '—'}
                                      </span>
                                      <span>{reviewed ? '已复核' : '待复核'}</span>
                                      {det.model && (
                                        <span className="privacy-model-tag">
                                          {det.model}
                                        </span>
                                      )}
                                    </div>
                                  </div>
                                  <button
                                    type="button"
                                    className="privacy-icon-btn danger"
                                    title="删除标注"
                                    aria-label="删除标注"
                                    onClick={(event) => {
                                      event.stopPropagation();
                                      deleteDetection(key);
                                    }}
                                  >
                                    <MaterialIcon name="delete" size={16} />
                                  </button>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </>
                    ) : null}
                  </div>
                </div>
              </div>
            )}

            {allResults.length > 0 && (
              <div className="privacy-card privacy-save-card">
                <div className="privacy-card-head">
                  <div>
                    <span className="privacy-step">3</span>
                    <h3>保存为标注数据集</h3>
                  </div>
                  <span className="privacy-muted">
                    人工确认后保存，不覆盖已有数据集
                  </span>
                </div>
                <div className="privacy-save-target-tabs">
                  <button
                    type="button"
                    className={`privacy-tab ${
                      saveTargetMode === 'new' ? 'active' : ''
                    }`}
                    onClick={() => setSaveTargetMode('new')}
                  >
                    新建标注数据集
                  </button>
                  <button
                    type="button"
                    className={`privacy-tab ${
                      saveTargetMode === 'existing' ? 'active' : ''
                    }`}
                    onClick={() => setSaveTargetMode('existing')}
                  >
                    保存到已有标注数据集
                  </button>
                </div>
                {saveTargetMode === 'new' ? (
                  <label className="privacy-field">
                    <span>新数据集名称</span>
                    <input
                      type="text"
                      value={newDatasetName}
                      onChange={(event) => setNewDatasetName(event.target.value)}
                      placeholder="例如 privacy_review_20261220"
                    />
                  </label>
                ) : (
                  <label className="privacy-field">
                    <span>目标标注数据集</span>
                    <FilterSelect
                      ariaLabel="选择目标标注数据集"
                      value={saveDatasetId}
                      onChange={(val) => setSaveDatasetId(val)}
                      disabled={annotationDatasets.length === 0}
                      options={[
                        {
                          value: '',
                          label:
                            annotationDatasets.length === 0
                              ? '暂无标注数据集，请先新建'
                              : '请选择标注数据集',
                        },
                        ...annotationDatasets.map((dataset) => ({
                          value: dataset.collectionId,
                          label: `${dataset.name}（${dataset.annotationCount} 条 / ${dataset.assetCount} 张）`,
                        })),
                      ]}
                    />
                  </label>
                )}
                {targetError && (
                  <div className="privacy-alert warning" role="alert">
                    {targetError}
                  </div>
                )}
                <div className="privacy-save-summary">
                  <div>
                    <span>目标数据集</span>
                    <strong>{selectedSaveTargetName || '（未选择）'}</strong>
                  </div>
                  <div>
                    <span>将保存标注</span>
                    <strong>
                      {keptCount} 条标注 / {saveableAssetIds.length} 张图
                    </strong>
                  </div>
                  <div>
                    <span>复核状态</span>
                    <strong>
                      已复核 {reviewedCount} · 待复核{' '}
                      {Math.max(0, keptCount - reviewedCount)}
                    </strong>
                  </div>
                  <div>
                    <span>涉及图片</span>
                    <strong>{saveableAssetIds.length} 张</strong>
                  </div>
                  {existingTargetSummary && saveTargetMode === 'existing' && (
                    <div>
                      <span>保存后预计</span>
                      <strong>
                        {existingTargetSummary.annotationCount + keptCount} 条
                      </strong>
                    </div>
                  )}
                </div>
                {keptDetections.unsaveable > 0 && (
                  <div className="privacy-hint warning-text">
                    有 {keptDetections.unsaveable}{' '}
                    条标注来自本地文件路径且未关联素材，无法保存为标注数据集；请从集合或本地上传入口发起检测。
                  </div>
                )}
                {activeJob && (
                  <div className="privacy-hint">
                    检测进行中，完成后可保存当前结果。
                  </div>
                )}
                <div className="privacy-save-actions">
                  <button
                    type="button"
                    className="editor-primary-pill"
                    disabled={!canSave}
                    onClick={() => void saveAnnotations()}
                  >
                    <MaterialIcon
                      name={saving ? 'progress_activity' : 'save'}
                      size={16}
                      className={saving ? 'spin' : undefined}
                    />
                    <span>{saving ? '正在保存…' : '保存标注数据集'}</span>
                  </button>
                  {savedDataset && (
                    <button
                      type="button"
                      className="pairing-btn"
                      onClick={() => onOpenCollection(savedDataset.collectionId)}
                    >
                      <MaterialIcon name="open_in_new" size={15} />
                      <span>打开已保存数据集</span>
                    </button>
                  )}
                </div>
                {saveError && (
                  <div className="privacy-alert error" role="alert">
                    {saveError}
                  </div>
                )}
                {saveResult && (
                  <div className="privacy-alert success" role="status">
                    <strong>已保存到“{saveResult.target.name}”</strong>
                    <span>
                      新增 {saveResult.addedAnnotations} 条标注 /{' '}
                      {saveResult.addedAssets} 张图；当前共{' '}
                      {saveResult.totalAssets} 张图 /{' '}
                      {saveResult.totalAnnotations} 条标注。标注数据集不参与训练。
                    </span>
                  </div>
                )}
              </div>
            )}

            <div className="privacy-card privacy-saved-card">
              <div className="privacy-card-head">
                <div>
                  <span className="privacy-eyebrow">已保存标注</span>
                  <h3>标注数据集</h3>
                </div>
                <button
                  type="button"
                  className="privacy-link-btn"
                  disabled={datasetsLoading}
                  onClick={() => void loadAnnotationDatasets(savedDatasetId)}
                >
                  {datasetsLoading ? '读取中…' : '刷新'}
                </button>
              </div>
              {datasetsLoading && annotationDatasets.length === 0 ? (
                <div className="privacy-hint">正在读取标注数据集…</div>
              ) : annotationDatasets.length === 0 ? (
                <div className="privacy-inline-empty">
                  还没有标注数据集。完成一次检测并保存后会显示在这里。
                </div>
              ) : (
                <div className="privacy-saved-list">
                  {annotationDatasets.map((dataset) => (
                    <button
                      key={dataset.collectionId}
                      type="button"
                      className={`privacy-saved-item ${
                        savedDatasetId === dataset.collectionId ? 'active' : ''
                      }`}
                      onClick={() => void loadSavedDataset(dataset.collectionId)}
                    >
                      <div>
                        <strong>{dataset.name}</strong>
                        <span>
                          {dataset.assetCount} 张图 · {dataset.annotationCount} 条标注
                          · 已复核 {dataset.reviewedCount}
                        </span>
                      </div>
                      <MaterialIcon name="chevron_right" size={18} />
                    </button>
                  ))}
                </div>
              )}
              {savedDatasetError && (
                <div className="privacy-alert error">{savedDatasetError}</div>
              )}
              {savedDatasetLoading && (
                <div className="privacy-hint">正在加载已保存标注…</div>
              )}
              {savedDataset && (
                <div className="privacy-saved-detail">
                  <div className="privacy-saved-detail-head">
                    <div>
                      <strong>{savedDataset.name}</strong>
                      <span>
                        {savedDataset.assetCount} 张图 ·{' '}
                        {savedDataset.annotationCount} 条标注 · 已复核{' '}
                        {savedDataset.reviewedCount} · 不可用于训练
                      </span>
                    </div>
                    <button
                      type="button"
                      className="pairing-btn"
                      onClick={() =>
                        onOpenCollection(savedDataset.collectionId)
                      }
                    >
                      <MaterialIcon name="open_in_new" size={15} />
                      <span>在侧栏打开</span>
                    </button>
                  </div>
                  {savedAssets.length === 0 ? (
                    <div className="privacy-inline-empty">
                      该标注数据集还没有图片。
                    </div>
                  ) : (
                    <>
                      <div className="privacy-saved-assets">
                        {savedAssets.map((asset, index) => (
                          <button
                            key={asset.assetId}
                            type="button"
                            className={`privacy-saved-asset ${
                              index === savedAssetIndex ? 'active' : ''
                            }`}
                            onClick={() => setSavedAssetIndex(index)}
                          >
                            <img src={asset.thumbnailUrl} alt="" />
                            <span>{asset.annotationCount} 条</span>
                          </button>
                        ))}
                      </div>
                      {savedAsset && (
                        <>
                          <ImageViewport
                            imageUrl={savedAsset.thumbnailUrl}
                            alt={savedAsset.title || '已保存标注'}
                            overlayItems={savedOverlayItems}
                            emptyMessage={
                              savedAsset.annotations.length === 0
                                ? '该图没有标注'
                                : undefined
                            }
                          />
                          {savedAsset.annotations.length > 0 && (
                            <div className="privacy-detection-list compact">
                              {savedAsset.annotations.map((annotation) => (
                                <div
                                  key={annotation.id}
                                  className={`privacy-detection-row ${
                                    annotation.reviewed ? 'reviewed' : ''
                                  }`}
                                >
                                  <MaterialIcon
                                    name={
                                      annotation.reviewed
                                        ? 'check_circle'
                                        : 'radio_button_unchecked'
                                    }
                                    size={18}
                                  />
                                  <div className="privacy-detection-main">
                                    <div className="privacy-detection-title">
                                      <span>{annotation.label}</span>
                                      <span className="privacy-kind-badge">
                                        {annotation.geometry.kind}
                                      </span>
                                    </div>
                                    <div className="privacy-detection-meta">
                                      <span>
                                        置信度{' '}
                                        {annotation.confidence != null
                                          ? `${Math.round(
                                              annotation.confidence * 100
                                            )}%`
                                          : '—'}
                                      </span>
                                      <span>
                                        {annotation.reviewed
                                          ? '已复核'
                                          : '待复核'}
                                      </span>
                                      {annotation.model && (
                                        <span className="privacy-model-tag">
                                          {annotation.model}
                                        </span>
                                      )}
                                    </div>
                                  </div>
                                </div>
                              ))}
                            </div>
                          )}
                        </>
                      )}
                    </>
                  )}
                </div>
              )}
            </div>
          </section>
        </div>
      </div>
      <PrivacyModelManagerModal
        open={modelManagerOpen}
        initialStatus={modelStatus}
        onClose={() => setModelManagerOpen(false)}
        onStatusChange={handleModelStatusChange}
        onToast={onToast}
      />
    </div>
  );
};
