import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { MaterialIcon } from './MaterialIcon';
import { apiClient, ApiError } from '../services/apiClient';
import type {
  AnnotationBBoxGeometry,
  AnnotationDatasetDetail,
  AnnotationGeometry,
  AnnotationRecord,
  AnnotationSegGeometry,
  MediaAsset,
} from '../types/flow';

type ToolMode = 'select' | 'add-bbox' | 'add-seg';
type BBoxHandle = 'nw' | 'n' | 'ne' | 'e' | 'se' | 's' | 'sw' | 'w' | 'move';

interface EditableAnnotation extends AnnotationRecord {
  isNew?: boolean;
  dirty?: boolean;
}

interface AnnotationEditorModalProps {
  collectionId: string;
  initialAsset: MediaAsset;
  onClose: () => void;
}

const MIN_BOX_SIZE = 0.008;

function clamp01(value: number): number {
  return Math.max(0, Math.min(1, value));
}

function round6(value: number): number {
  return Math.round(value * 1_000_000) / 1_000_000;
}

function cloneGeometry(geometry: AnnotationGeometry): AnnotationGeometry {
  if (geometry.kind === 'bbox') return { ...geometry };
  return {
    kind: 'seg',
    points: geometry.points.map(([x, y]) => [x, y] as [number, number]),
  };
}

function toEditable(annotation: AnnotationRecord): EditableAnnotation {
  return {
    ...annotation,
    geometry: cloneGeometry(annotation.geometry),
    isNew: false,
    dirty: false,
  };
}

function parseDimensions(asset?: MediaAsset | null): { w: number; h: number } {
  if (asset?.width && asset?.height) {
    return { w: asset.width, h: asset.height };
  }
  const match = /^\s*(\d+)\s*[xX]\s*(\d+)\s*$/.exec(asset?.dimensions || '');
  if (match) return { w: Number(match[1]), h: Number(match[2]) };
  if (asset?.numericRatio && asset.numericRatio > 0) {
    return { w: asset.numericRatio, h: 1 };
  }
  return { w: 1, h: 1 };
}

function annotationAssetId(annotation: AnnotationRecord): string {
  return annotation.sourceAssetId || annotation.assetId;
}

function describeError(err: unknown, prefix: string): string {
  if (err instanceof ApiError) {
    if (err.status === 409) return `${prefix}：${err.message}`;
    if (err.status === 404) return `${prefix}：标注或源图不存在`;
    if (err.status === 400 || err.status === 422) return `${prefix}：${err.message}`;
    return `${prefix}：服务器返回 ${err.status}`;
  }
  if (err instanceof TypeError) return `${prefix}：网络错误，请检查后端连接`;
  return `${prefix}：${err instanceof Error ? err.message : '未知错误'}`;
}

function resizeBBox(
  init: AnnotationBBoxGeometry,
  handle: Exclude<BBoxHandle, 'move'>,
  dx: number,
  dy: number
): AnnotationBBoxGeometry {
  let left = init.x;
  let top = init.y;
  let right = init.x + init.w;
  let bottom = init.y + init.h;

  if (handle.includes('w')) {
    left = clamp01(Math.min(init.x + dx, right - MIN_BOX_SIZE));
  }
  if (handle.includes('e')) {
    right = clamp01(Math.max(init.x + init.w + dx, left + MIN_BOX_SIZE));
  }
  if (handle.includes('n')) {
    top = clamp01(Math.min(init.y + dy, bottom - MIN_BOX_SIZE));
  }
  if (handle.includes('s')) {
    bottom = clamp01(Math.max(init.y + init.h + dy, top + MIN_BOX_SIZE));
  }

  const x = round6(left);
  const y = round6(top);
  const w = Math.max(0.0001, Math.min(round6(right - left), round6(1 - x)));
  const h = Math.max(0.0001, Math.min(round6(bottom - top), round6(1 - y)));
  return { kind: 'bbox', x, y, w, h };
}

function moveBBox(
  init: AnnotationBBoxGeometry,
  dx: number,
  dy: number
): AnnotationBBoxGeometry {
  const clampedDx = Math.max(-init.x, Math.min(1 - init.x - init.w, dx));
  const clampedDy = Math.max(-init.y, Math.min(1 - init.y - init.h, dy));
  return {
    kind: 'bbox',
    x: round6(clamp01(init.x + clampedDx)),
    y: round6(clamp01(init.y + clampedDy)),
    w: round6(init.w),
    h: round6(init.h),
  };
}

function moveSegVertex(
  init: AnnotationSegGeometry,
  index: number,
  dx: number,
  dy: number
): AnnotationSegGeometry {
  return {
    kind: 'seg',
    points: init.points.map(([x, y], idx) =>
      idx === index
        ? ([round6(clamp01(x + dx)), round6(clamp01(y + dy))] as [number, number])
        : ([x, y] as [number, number])
    ),
  };
}

function moveSeg(
  init: AnnotationSegGeometry,
  dx: number,
  dy: number
): AnnotationSegGeometry {
  const xs = init.points.map(([x]) => x);
  const ys = init.points.map(([, y]) => y);
  const clampedDx = Math.max(-Math.min(...xs), Math.min(1 - Math.max(...xs), dx));
  const clampedDy = Math.max(-Math.min(...ys), Math.min(1 - Math.max(...ys), dy));
  return {
    kind: 'seg',
    points: init.points.map(([x, y]) => [
      round6(clamp01(x + clampedDx)),
      round6(clamp01(y + clampedDy)),
    ]),
  };
}

export const AnnotationEditorModal: React.FC<AnnotationEditorModalProps> = ({
  collectionId,
  initialAsset,
  onClose,
}) => {
  const [dataset, setDataset] = useState<AnnotationDatasetDetail | null>(null);
  const [currentAssetId, setCurrentAssetId] = useState(initialAsset.id);
  const [annotations, setAnnotations] = useState<EditableAnnotation[]>(() =>
    (initialAsset.annotations || []).map(toEditable)
  );
  const [deletedIds, setDeletedIds] = useState<string[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [notice, setNotice] = useState('');
  const [tool, setTool] = useState<ToolMode>('select');
  const [draftBox, setDraftBox] = useState<AnnotationBBoxGeometry | null>(null);
  const [draftSeg, setDraftSeg] = useState<[number, number][]>([]);
  const [imageStatus, setImageStatus] = useState<'loading' | 'loaded' | 'error'>('loading');
  const [naturalSize, setNaturalSize] = useState(() => parseDimensions(initialAsset));
  const [stageSize, setStageSize] = useState({ w: 0, h: 0 });
  const [imageRetryKey, setImageRetryKey] = useState(0);

  const stageRef = useRef<HTMLDivElement>(null);
  const frameRef = useRef<HTMLDivElement>(null);
  const tempIdRef = useRef(0);
  const currentAssetIdRef = useRef(currentAssetId);
  currentAssetIdRef.current = currentAssetId;

  const assetList = useMemo(
    () => (dataset?.assets?.length ? dataset.assets : [initialAsset]),
    [dataset, initialAsset]
  );
  const currentAsset = useMemo(
    () => assetList.find((asset) => asset.id === currentAssetId) || assetList[0] || initialAsset,
    [assetList, currentAssetId, initialAsset]
  );
  const datasetWritable = Boolean(dataset && dataset.writable !== false && !dataset.legacy);
  const imageFailed = imageStatus === 'error' || Boolean(currentAsset?.unavailable);
  const canEdit =
    datasetWritable &&
    !imageFailed &&
    imageStatus === 'loaded' &&
    !loadError &&
    !saving;
  const dirtyCount =
    deletedIds.length + annotations.filter((ann) => ann.isNew || ann.dirty).length;
  const isDirty = dirtyCount > 0;
  const selectedAnnotation = annotations.find((ann) => ann.id === selectedId) || null;

  const availabilityText = useMemo(() => {
    if (currentAsset?.availability === 'trashed') return '源图已被移入回收站';
    if (currentAsset?.availability === 'missing') return '源图文件缺失';
    if (currentAsset?.availability === 'deleted') return '源资产已被删除';
    if (currentAsset?.unavailable) return '源图当前不可用';
    if (imageStatus === 'error') return '图像加载失败';
    return '';
  }, [currentAsset, imageStatus]);

  const readOnlyReason = loadError
    ? '无法读取最新标注数据，当前为只读'
    : dataset && (dataset.legacy || dataset.writable === false)
      ? '旧版克隆标注数据集为只读，请先迁移'
      : imageFailed
        ? `${availabilityText || '源图不可用'} · 只读`
        : '';

  const applyDetail = useCallback(
    (detail: AnnotationDatasetDetail, preferredAssetId: string) => {
      setDataset(detail);
      const assets = detail.assets || [];
      const targetId = assets.some((asset) => asset.id === preferredAssetId)
        ? preferredAssetId
        : assets[0]?.id || preferredAssetId;
      setCurrentAssetId(targetId);
      const targetAnnotations = (detail.annotations || [])
        .filter((ann) => annotationAssetId(ann) === targetId)
        .map(toEditable);
      setAnnotations(targetAnnotations);
      setDeletedIds([]);
      setSelectedId(null);
      setTool('select');
      setDraftBox(null);
      setDraftSeg([]);
      setSaveError('');
      const targetAsset = assets.find((asset) => asset.id === targetId);
      setImageStatus(targetAsset?.unavailable ? 'error' : 'loading');
      setNaturalSize(parseDimensions(targetAsset));
    },
    []
  );

  const fetchDataset = useCallback(
    async (preferredAssetId: string, silent = false) => {
      if (!silent) setLoading(true);
      setLoadError('');
      try {
        const detail = await apiClient.getAnnotationDataset(collectionId);
        applyDetail(detail, preferredAssetId);
        return detail;
      } catch (err) {
        const message = describeError(err, '加载标注失败');
        setLoadError(message);
        return null;
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [applyDetail, collectionId]
  );

  useEffect(() => {
    let active = true;
    setLoading(true);
    setLoadError('');
    apiClient
      .getAnnotationDataset(collectionId)
      .then((detail) => {
        if (!active) return;
        applyDetail(detail, currentAssetIdRef.current);
        setLoading(false);
      })
      .catch((err) => {
        if (!active) return;
        setLoadError(describeError(err, '加载标注失败'));
        setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [applyDetail, collectionId]);

  useEffect(() => {
    if (currentAsset?.unavailable) {
      setImageStatus('error');
    } else {
      setImageStatus('loading');
    }
    setNaturalSize(parseDimensions(currentAsset));
  }, [
    currentAsset?.id,
    currentAsset?.unavailable,
    currentAsset?.dimensions,
    currentAsset?.width,
    currentAsset?.height,
    currentAsset?.numericRatio,
  ]);

  useEffect(() => {
    const element = stageRef.current;
    if (!element) return;
    const updateFromRect = (rect: DOMRectReadOnly | DOMRect) => {
      if (rect.width > 0 && rect.height > 0) {
        setStageSize({ w: rect.width, h: rect.height });
      }
    };
    updateFromRect(element.getBoundingClientRect());
    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (entry) updateFromRect(entry.contentRect);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [loading, dataset]);

  useEffect(() => {
    if (!isDirty) return;
    const handler = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, [isDirty]);

  const confirmDiscard = useCallback(
    (actionLabel: string) => {
      if (!isDirty) return true;
      return window.confirm(
        `有 ${dirtyCount} 处未保存的标注修改。${actionLabel}将丢失这些修改，确定继续吗？`
      );
    },
    [dirtyCount, isDirty]
  );

  const requestClose = useCallback(() => {
    if (confirmDiscard('关闭编辑器')) onClose();
  }, [confirmDiscard, onClose]);

  const switchAsset = useCallback(
    (assetId: string) => {
      if (!dataset || assetId === currentAssetId) return;
      if (!confirmDiscard('切换图片')) return;
      applyDetail(dataset, assetId);
      setNotice('');
      setSaveError('');
    },
    [applyDetail, confirmDiscard, currentAssetId, dataset]
  );

  const updateAnnotation = useCallback(
    (id: string, updater: (annotation: EditableAnnotation) => EditableAnnotation) => {
      if (!canEdit) return;
      setAnnotations((prev) =>
        prev.map((annotation) =>
          annotation.id === id ? { ...updater(annotation), dirty: true } : annotation
        )
      );
    },
    [canEdit]
  );

  const removeAnnotation = useCallback(
    (id: string) => {
      if (!canEdit) return;
      const target = annotations.find((annotation) => annotation.id === id);
      if (!target) return;
      setAnnotations((prev) => prev.filter((annotation) => annotation.id !== id));
      if (!target.isNew) {
        setDeletedIds((prev) => (prev.includes(id) ? prev : [...prev, id]));
      }
      setSelectedId((prev) => (prev === id ? null : prev));
    },
    [annotations, canEdit]
  );

  const addAnnotation = useCallback(
    (geometry: AnnotationGeometry) => {
      if (!canEdit) return;
      tempIdRef.current += 1;
      const now = Date.now();
      const newAnnotation: EditableAnnotation = {
        id: `tmp_${now}_${tempIdRef.current}`,
        collectionId,
        assetId: currentAssetId,
        sourceAssetId: currentAssetId,
        label: '新标注',
        geometry,
        confidence: null,
        model: '',
        sourceRun: '',
        reviewed: false,
        createdAt: now,
        updatedAt: now,
        isNew: true,
        dirty: true,
      };
      setAnnotations((prev) => [...prev, newAnnotation]);
      setSelectedId(newAnnotation.id);
      setTool('select');
      setDraftBox(null);
      setDraftSeg([]);
    },
    [canEdit, collectionId, currentAssetId]
  );

  const finishSeg = useCallback(() => {
    if (!canEdit || draftSeg.length < 3) return;
    addAnnotation({
      kind: 'seg',
      points: draftSeg.map(([x, y]) => [round6(x), round6(y)] as [number, number]),
    });
  }, [addAnnotation, canEdit, draftSeg]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.isComposing || event.keyCode === 229) return;
      const target = event.target as HTMLElement | null;
      const typing =
        Boolean(target) &&
        (target!.tagName === 'INPUT' ||
          target!.tagName === 'TEXTAREA' ||
          target!.isContentEditable);
      if (typing) return;

      if (event.key === 'Delete' || event.key === 'Backspace') {
        if (selectedId && canEdit) {
          event.preventDefault();
          removeAnnotation(selectedId);
        }
        return;
      }
      if (event.key === 'Enter' && tool === 'add-seg' && draftSeg.length >= 3 && canEdit) {
        event.preventDefault();
        finishSeg();
        return;
      }
      if (event.key === 'Escape') {
        event.preventDefault();
        if (tool !== 'select' || draftBox || draftSeg.length > 0) {
          setTool('select');
          setDraftBox(null);
          setDraftSeg([]);
          return;
        }
        requestClose();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    canEdit,
    draftBox,
    draftSeg.length,
    finishSeg,
    removeAnnotation,
    requestClose,
    selectedId,
    tool,
  ]);

  const toNorm = useCallback((clientX: number, clientY: number): [number, number] => {
    const rect = frameRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return [0, 0];
    return [
      clamp01((clientX - rect.left) / rect.width),
      clamp01((clientY - rect.top) / rect.height),
    ];
  }, []);

  const startHandleDrag = useCallback(
    (
      event: React.PointerEvent,
      annotationId: string,
      handle: BBoxHandle | { vertex: number } | 'move-seg'
    ) => {
      if (!canEdit || tool !== 'select') return;
      event.preventDefault();
      event.stopPropagation();
      setSelectedId(annotationId);
      const annotation = annotations.find((item) => item.id === annotationId);
      const frameRect = frameRef.current?.getBoundingClientRect();
      if (!annotation || !frameRect || frameRect.width <= 0 || frameRect.height <= 0) {
        return;
      }
      const initial = cloneGeometry(annotation.geometry);
      const startX = event.clientX;
      const startY = event.clientY;

      const onMove = (moveEvent: PointerEvent) => {
        const dx = (moveEvent.clientX - startX) / frameRect.width;
        const dy = (moveEvent.clientY - startY) / frameRect.height;
        let next: AnnotationGeometry;
        if (initial.kind === 'bbox') {
          if (handle === 'move' || handle === 'move-seg') {
            next = moveBBox(initial, dx, dy);
          } else if (typeof handle === 'string') {
            next = resizeBBox(initial, handle, dx, dy);
          } else {
            next = initial;
          }
        } else if (typeof handle === 'object' && 'vertex' in handle) {
          next = moveSegVertex(initial, handle.vertex, dx, dy);
        } else if (handle === 'move' || handle === 'move-seg') {
          next = moveSeg(initial, dx, dy);
        } else {
          next = initial;
        }
        setAnnotations((prev) =>
          prev.map((item) =>
            item.id === annotationId ? { ...item, geometry: next, dirty: true } : item
          )
        );
      };

      const onUp = () => {
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
      };
      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
    },
    [annotations, canEdit, tool]
  );

  const handleOverlayPointerDown = useCallback(
    (event: React.PointerEvent<SVGSVGElement>) => {
      if (tool === 'add-bbox' && canEdit) {
        event.preventDefault();
        const [startX, startY] = toNorm(event.clientX, event.clientY);
        setDraftBox({ kind: 'bbox', x: startX, y: startY, w: 0, h: 0 });
        const onMove = (moveEvent: PointerEvent) => {
          const [cx, cy] = toNorm(moveEvent.clientX, moveEvent.clientY);
          setDraftBox({
            kind: 'bbox',
            x: Math.min(startX, cx),
            y: Math.min(startY, cy),
            w: Math.abs(cx - startX),
            h: Math.abs(cy - startY),
          });
        };
        const onUp = (upEvent: PointerEvent) => {
          window.removeEventListener('pointermove', onMove);
          window.removeEventListener('pointerup', onUp);
          const [endX, endY] = toNorm(upEvent.clientX, upEvent.clientY);
          let x = Math.min(startX, endX);
          let y = Math.min(startY, endY);
          let w = Math.abs(endX - startX);
          let h = Math.abs(endY - startY);
          if (w < 0.01 || h < 0.01) {
            w = 0.2;
            h = 0.2;
            x = clamp01(startX - 0.1);
            y = clamp01(startY - 0.1);
          }
          x = Math.min(x, 1 - w);
          y = Math.min(y, 1 - h);
          setDraftBox(null);
          addAnnotation({
            kind: 'bbox',
            x: round6(x),
            y: round6(y),
            w: round6(w),
            h: round6(h),
          });
        };
        window.addEventListener('pointermove', onMove);
        window.addEventListener('pointerup', onUp);
        return;
      }
      if (tool === 'add-seg' && canEdit) {
        event.preventDefault();
        const [x, y] = toNorm(event.clientX, event.clientY);
        setDraftSeg((prev) => [...prev, [round6(x), round6(y)]]);
        return;
      }
      if (tool === 'select') {
        setSelectedId(null);
      }
    },
    [addAnnotation, canEdit, toNorm, tool]
  );

  const updateLabel = useCallback(
    (id: string, value: string) => {
      updateAnnotation(id, (annotation) => ({ ...annotation, label: value }));
    },
    [updateAnnotation]
  );

  const updateReviewed = useCallback(
    (id: string, value: boolean) => {
      updateAnnotation(id, (annotation) => ({ ...annotation, reviewed: value }));
    },
    [updateAnnotation]
  );

  const updateBBoxField = useCallback(
    (id: string, field: 'x' | 'y' | 'w' | 'h', raw: string) => {
      const value = Number(raw);
      if (!Number.isFinite(value)) return;
      updateAnnotation(id, (annotation) => {
        if (annotation.geometry.kind !== 'bbox') return annotation;
        const next = { ...annotation.geometry };
        if (field === 'x') {
          next.x = Math.min(clamp01(value), 1 - MIN_BOX_SIZE);
          next.w = Math.min(next.w, 1 - next.x);
        } else if (field === 'y') {
          next.y = Math.min(clamp01(value), 1 - MIN_BOX_SIZE);
          next.h = Math.min(next.h, 1 - next.y);
        } else if (field === 'w') {
          next.w = Math.max(MIN_BOX_SIZE, Math.min(1 - next.x, value));
        } else {
          next.h = Math.max(MIN_BOX_SIZE, Math.min(1 - next.y, value));
        }
        return {
          ...annotation,
          geometry: {
            kind: 'bbox',
            x: round6(next.x),
            y: round6(next.y),
            w: round6(next.w),
            h: round6(next.h),
          },
        };
      });
    },
    [updateAnnotation]
  );

  const updateSegPoint = useCallback(
    (id: string, index: number, axis: 0 | 1, raw: string) => {
      const value = Number(raw);
      if (!Number.isFinite(value)) return;
      updateAnnotation(id, (annotation) => {
        if (annotation.geometry.kind !== 'seg') return annotation;
        const points = annotation.geometry.points.map(([x, y], idx) =>
          idx === index
            ? axis === 0
              ? ([round6(clamp01(value)), y] as [number, number])
              : ([x, round6(clamp01(value))] as [number, number])
            : ([x, y] as [number, number])
        );
        return { ...annotation, geometry: { kind: 'seg', points } };
      });
    },
    [updateAnnotation]
  );

  const removeSegVertex = useCallback(
    (id: string, index: number) => {
      updateAnnotation(id, (annotation) => {
        if (annotation.geometry.kind !== 'seg') return annotation;
        if (annotation.geometry.points.length <= 3) return annotation;
        return {
          ...annotation,
          geometry: {
            kind: 'seg',
            points: annotation.geometry.points.filter((_, idx) => idx !== index),
          },
        };
      });
    },
    [updateAnnotation]
  );

  const handleSave = useCallback(async () => {
    if (!canEdit || saving || !isDirty) return;
    setSaving(true);
    setSaveError('');
    setNotice('');
    const working = annotations.map((annotation) => ({ ...annotation }));
    let workingDeleted = [...deletedIds];
    const failures: string[] = [];

    for (let idx = 0; idx < working.length; idx += 1) {
      const annotation = working[idx];
      if (!annotation.isNew) continue;
      try {
        const created = await apiClient.createAnnotation(collectionId, {
          assetId: currentAssetId,
          label: annotation.label.trim() || '未命名标注',
          geometry: annotation.geometry,
          confidence: annotation.confidence,
          model: annotation.model,
          sourceRun: annotation.sourceRun,
          reviewed: annotation.reviewed,
        });
        working[idx] = toEditable(created);
        setAnnotations([...working]);
      } catch (err) {
        failures.push(
          describeError(err, `新增“${annotation.label || '未命名标注'}”失败`)
        );
      }
    }

    for (let idx = 0; idx < working.length; idx += 1) {
      const annotation = working[idx];
      if (annotation.isNew || !annotation.dirty) continue;
      try {
        const updated = await apiClient.updateAnnotation(
          collectionId,
          annotation.id,
          {
            label: annotation.label.trim() || '未命名标注',
            geometry: annotation.geometry,
            confidence: annotation.confidence,
            reviewed: annotation.reviewed,
          },
          annotation.updatedAt
        );
        working[idx] = toEditable(updated);
        setAnnotations([...working]);
      } catch (err) {
        failures.push(
          describeError(err, `更新“${annotation.label || '未命名标注'}”失败`)
        );
      }
    }

    for (const id of [...workingDeleted]) {
      try {
        await apiClient.deleteAnnotation(collectionId, id);
        workingDeleted = workingDeleted.filter((item) => item !== id);
        setDeletedIds([...workingDeleted]);
      } catch (err) {
        failures.push(describeError(err, '删除标注失败'));
      }
    }

    if (failures.length > 0) {
      setSaveError(`${failures.join('；')}。未保存的修改仍保留在编辑器中。`);
      setSaving(false);
      return;
    }

    try {
      const fresh = await apiClient.getAnnotationDataset(collectionId);
      const freshAsset =
        fresh.assets?.find((asset) => asset.id === currentAssetId) || fresh.assets?.[0];
      const targetId = freshAsset?.id || currentAssetId;
      setDataset(fresh);
      setCurrentAssetId(targetId);
      setAnnotations(
        (fresh.annotations || [])
          .filter((annotation) => annotationAssetId(annotation) === targetId)
          .map(toEditable)
      );
      setDeletedIds([]);
      setSelectedId(null);
      if (freshAsset?.unavailable) {
        setImageStatus('error');
      } else if (imageFailed) {
        setImageStatus('loading');
        setImageRetryKey((key) => key + 1);
      }
      setNaturalSize(parseDimensions(freshAsset));
      setNotice('已保存到标注文件');
      window.dispatchEvent(
        new CustomEvent('lf:annotation-updated', { detail: { collectionId } })
      );
    } catch {
      setAnnotations(working.map((annotation) => ({ ...annotation, isNew: false, dirty: false })));
      setDeletedIds([]);
      setNotice('标注已保存；刷新列表失败，重新打开可确认最新位置');
      window.dispatchEvent(
        new CustomEvent('lf:annotation-updated', { detail: { collectionId } })
      );
    }
    setSaving(false);
  }, [
    annotations,
    canEdit,
    collectionId,
    currentAssetId,
    deletedIds,
    imageFailed,
    isDirty,
    saving,
  ]);

  const aspect = naturalSize.w > 0 && naturalSize.h > 0 ? naturalSize.w / naturalSize.h : 1;
  const frameWidth = stageSize.w > 0 ? Math.max(120, stageSize.w - 8) : 640;
  const frameHeight = frameWidth / aspect;
  const maxFrameHeight = stageSize.h > 0 ? Math.max(120, stageSize.h - 8) : 480;
  const fitted =
    frameHeight > maxFrameHeight
      ? { width: maxFrameHeight * aspect, height: maxFrameHeight }
      : { width: frameWidth, height: frameHeight };

  const renderAnnotation = (annotation: EditableAnnotation) => {
    const selected = annotation.id === selectedId;
    const stroke =
      selected ? '#ffffff' : annotation.geometry.kind === 'bbox' ? '#60a5fa' : '#fbbf24';
    const fill =
      annotation.geometry.kind === 'bbox'
        ? 'rgba(96, 165, 250, 0.16)'
        : 'rgba(251, 191, 36, 0.16)';
    if (annotation.geometry.kind === 'bbox') {
      const geometry = annotation.geometry;
      const px = geometry.x * fitted.width;
      const py = geometry.y * fitted.height;
      const pw = geometry.w * fitted.width;
      const ph = geometry.h * fitted.height;
      const handles: Array<{ id: BBoxHandle; cx: number; cy: number }> = [
        { id: 'nw', cx: px, cy: py },
        { id: 'n', cx: px + pw / 2, cy: py },
        { id: 'ne', cx: px + pw, cy: py },
        { id: 'e', cx: px + pw, cy: py + ph / 2 },
        { id: 'se', cx: px + pw, cy: py + ph },
        { id: 's', cx: px + pw / 2, cy: py + ph },
        { id: 'sw', cx: px, cy: py + ph },
        { id: 'w', cx: px, cy: py + ph / 2 },
      ];
      return (
        <g key={annotation.id}>
          <rect
            x={px}
            y={py}
            width={Math.max(1, pw)}
            height={Math.max(1, ph)}
            fill={fill}
            stroke={stroke}
            strokeWidth={selected ? 2.5 : 1.8}
            className={canEdit ? 'annotation-shape editable' : 'annotation-shape'}
            onPointerDown={(event) => {
              if (tool !== 'select') return;
              event.stopPropagation();
              setSelectedId(annotation.id);
              if (canEdit) startHandleDrag(event, annotation.id, 'move');
            }}
          />
          {selected && canEdit &&
            handles.map((handle) => (
              <circle
                key={handle.id}
                cx={handle.cx}
                cy={handle.cy}
                r={5.5}
                className="annotation-handle"
                onPointerDown={(event) => startHandleDrag(event, annotation.id, handle.id)}
              />
            ))}
          {selected && (
            <text
              x={px + 4}
              y={Math.max(14, py - 6)}
              className="annotation-label-text"
              pointerEvents="none"
            >
              {annotation.label || '未命名标注'}
            </text>
          )}
        </g>
      );
    }
    const points = annotation.geometry.points
      .map(([x, y]) => `${x * fitted.width},${y * fitted.height}`)
      .join(' ');
    const first = annotation.geometry.points[0] || [0, 0];
    return (
      <g key={annotation.id}>
        <polygon
          points={points}
          fill={fill}
          stroke={stroke}
          strokeWidth={selected ? 2.5 : 1.8}
          className={canEdit ? 'annotation-shape editable' : 'annotation-shape'}
          onPointerDown={(event) => {
            if (tool !== 'select') return;
            event.stopPropagation();
            setSelectedId(annotation.id);
            if (canEdit) startHandleDrag(event, annotation.id, 'move-seg');
          }}
        />
        {selected && canEdit &&
          annotation.geometry.points.map(([x, y], idx) => (
            <circle
              key={idx}
              cx={x * fitted.width}
              cy={y * fitted.height}
              r={5.5}
              className="annotation-handle"
              onPointerDown={(event) =>
                startHandleDrag(event, annotation.id, { vertex: idx })
              }
            />
          ))}
        {selected && (
          <text
            x={first[0] * fitted.width + 4}
            y={Math.max(14, first[1] * fitted.height - 6)}
            className="annotation-label-text"
            pointerEvents="none"
          >
            {annotation.label || '未命名标注'}
          </text>
        )}
      </g>
    );
  };

  const renderSelectedInspector = () => {
    if (!selectedAnnotation) {
      return (
        <div className="annotation-inspector-empty">
          选择画布或列表中的标注以查看并编辑控制点坐标。
        </div>
      );
    }
    const geometry = selectedAnnotation.geometry;
    return (
      <div className="annotation-inspector">
        <div className="annotation-inspector-title">
          <span>{geometry.kind === 'bbox' ? '矩形标注' : '多边形标注'}</span>
          {selectedAnnotation.dirty && <span className="annotation-dirty-pill">未保存</span>}
        </div>
        <label className="annotation-field-label">
          <span>标签</span>
          <input
            className="annotation-input"
            value={selectedAnnotation.label}
            disabled={!canEdit}
            onChange={(event) => updateLabel(selectedAnnotation.id, event.target.value)}
          />
        </label>
        <label className="annotation-checkbox-row">
          <input
            type="checkbox"
            checked={selectedAnnotation.reviewed}
            disabled={!canEdit}
            onChange={(event) => updateReviewed(selectedAnnotation.id, event.target.checked)}
          />
          <span>已人工确认</span>
        </label>
        {geometry.kind === 'bbox' ? (
          <div className="annotation-coord-grid">
            {(['x', 'y', 'w', 'h'] as const).map((field) => (
              <label key={field} className="annotation-coord-field">
                <span>{field.toUpperCase()}</span>
                <input
                  type="number"
                  step="0.001"
                  min={0}
                  max={1}
                  disabled={!canEdit}
                  value={Number(geometry[field].toFixed(4))}
                  onChange={(event) =>
                    updateBBoxField(selectedAnnotation.id, field, event.target.value)
                  }
                />
              </label>
            ))}
          </div>
        ) : (
          <div className="annotation-vertex-list">
            {geometry.points.map(([x, y], idx) => (
              <div key={idx} className="annotation-vertex-row">
                <span>P{idx + 1}</span>
                <input
                  type="number"
                  step="0.001"
                  min={0}
                  max={1}
                  disabled={!canEdit}
                  value={Number(x.toFixed(4))}
                  onChange={(event) =>
                    updateSegPoint(selectedAnnotation.id, idx, 0, event.target.value)
                  }
                />
                <input
                  type="number"
                  step="0.001"
                  min={0}
                  max={1}
                  disabled={!canEdit}
                  value={Number(y.toFixed(4))}
                  onChange={(event) =>
                    updateSegPoint(selectedAnnotation.id, idx, 1, event.target.value)
                  }
                />
                {canEdit && geometry.points.length > 3 && (
                  <button
                    type="button"
                    className="mini-icon-btn"
                    title="删除顶点"
                    onClick={() => removeSegVertex(selectedAnnotation.id, idx)}
                  >
                    <MaterialIcon name="close" size={14} />
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
        {canEdit && (
          <button
            type="button"
            className="annotation-delete-btn"
            onClick={() => removeAnnotation(selectedAnnotation.id)}
          >
            <MaterialIcon name="delete" size={15} />
            <span>删除此标注（Delete）</span>
          </button>
        )}
      </div>
    );
  };

  const imageUrl = currentAsset
    ? `/media/${encodeURIComponent(currentAsset.id)}/orig?r=${imageRetryKey}`
    : '';

  return (
    <div
      className="annotation-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="标注编辑器"
      onPointerDown={(event) => {
        if (event.target === event.currentTarget) requestClose();
      }}
    >
      <div className="annotation-modal-shell">
        <header className="annotation-modal-header">
          <div className="annotation-modal-head-left">
            <button type="button" className="icon-btn" title="返回列表" onClick={requestClose}>
              <MaterialIcon name="arrow_back" size={20} />
            </button>
            <div className="annotation-modal-heading">
              <div className="annotation-modal-title">
                {currentAsset?.title || initialAsset.title}
              </div>
              <div className="annotation-modal-subtitle">
                {dataset?.name || '标注数据集'} · 归一化坐标 (0–1)
              </div>
            </div>
            {datasetWritable ? (
              <span className="annotation-chip linked">
                <MaterialIcon name="link" size={12} />
                源图链接
              </span>
            ) : (
              <span className="annotation-chip readonly">只读</span>
            )}
          </div>
          <div className="annotation-modal-head-right">
            {isDirty && (
              <span className="annotation-unsaved-pill">{dirtyCount} 处未保存</span>
            )}
            <button
              type="button"
              className="editor-primary-pill"
              disabled={!canEdit || !isDirty || saving}
              onClick={() => void handleSave()}
            >
              <MaterialIcon name="save" size={15} />
              <span>{saving ? '保存中…' : '保存标注'}</span>
            </button>
          </div>
        </header>

        {readOnlyReason && (
          <div className="annotation-banner warning" role="status">
            <MaterialIcon name="lock" size={15} />
            <span>{readOnlyReason}。已有标注仍可查看。</span>
          </div>
        )}
        {loadError && (
          <div className="annotation-banner error" role="alert">
            <span>{loadError}</span>
            <button
              type="button"
              className="annotation-banner-btn"
              onClick={() => void fetchDataset(currentAssetId)}
            >
              重试
            </button>
          </div>
        )}
        {saveError && (
          <div className="annotation-banner error" role="alert">
            <span>{saveError}</span>
          </div>
        )}
        {notice && (
          <div className="annotation-banner success" role="status">
            <MaterialIcon name="check_circle" size={15} />
            <span>{notice}</span>
          </div>
        )}

        <div className="annotation-modal-body">
          <section className="annotation-stage-column">
            <div className="annotation-toolbar">
              <div className="annotation-tool-group">
                <button
                  type="button"
                  className={`annotation-tool-btn ${tool === 'select' ? 'active' : ''}`}
                  disabled={!canEdit}
                  onClick={() => {
                    setTool('select');
                    setDraftBox(null);
                    setDraftSeg([]);
                  }}
                >
                  <MaterialIcon name="near_me" size={15} />
                  <span>选择 / 拖动</span>
                </button>
                <button
                  type="button"
                  className={`annotation-tool-btn ${tool === 'add-bbox' ? 'active' : ''}`}
                  disabled={!canEdit}
                  onClick={() => {
                    setTool('add-bbox');
                    setDraftSeg([]);
                  }}
                >
                  <MaterialIcon name="crop_free" size={15} />
                  <span>添加矩形</span>
                </button>
                <button
                  type="button"
                  className={`annotation-tool-btn ${tool === 'add-seg' ? 'active' : ''}`}
                  disabled={!canEdit}
                  onClick={() => {
                    setTool('add-seg');
                    setDraftBox(null);
                    setDraftSeg([]);
                  }}
                >
                  <MaterialIcon name="polyline" size={15} />
                  <span>添加多边形</span>
                </button>
                {tool === 'add-seg' && (
                  <>
                    <button
                      type="button"
                      className="annotation-tool-btn"
                      disabled={draftSeg.length < 3}
                      onClick={finishSeg}
                    >
                      完成（{draftSeg.length}）
                    </button>
                    <button
                      type="button"
                      className="annotation-tool-btn"
                      onClick={() => {
                        setDraftSeg([]);
                        setTool('select');
                      }}
                    >
                      取消
                    </button>
                  </>
                )}
              </div>
              <div className="annotation-toolbar-hint">
                {tool === 'add-bbox'
                  ? '在图像上拖拽绘制矩形（单击可放置默认大小）'
                  : tool === 'add-seg'
                    ? '点击图像添加顶点，至少 3 个后按 Enter 或双击完成'
                    : '拖动控制点调整位置；选中后按 Delete/Backspace 删除'}
              </div>
            </div>

            <div className="annotation-stage" ref={stageRef}>
              {loading && !dataset ? (
                <div className="annotation-stage-message">加载标注中…</div>
              ) : (
                <div
                  ref={frameRef}
                  className={`annotation-canvas-frame ${tool !== 'select' ? 'drawing' : ''}`}
                  style={{ width: fitted.width, height: fitted.height }}
                >
                  {!imageFailed ? (
                    <img
                      key={`${currentAsset.id}-${imageRetryKey}`}
                      className="annotation-canvas-img"
                      src={imageUrl}
                      alt={currentAsset.title}
                      draggable={false}
                      onLoad={(event) => {
                        const img = event.currentTarget;
                        setNaturalSize({
                          w: img.naturalWidth || 1,
                          h: img.naturalHeight || 1,
                        });
                        setImageStatus('loaded');
                      }}
                      onError={() => setImageStatus('error')}
                    />
                  ) : (
                    <div className="annotation-image-unavailable">
                      <MaterialIcon name="image_not_supported" size={40} />
                      <div>源图不可用 · 只读</div>
                      <div className="annotation-unavailable-reason">
                        {availabilityText || '无法加载源图'}
                      </div>
                      {!currentAsset?.unavailable && (
                        <button
                          type="button"
                          className="annotation-banner-btn"
                          onClick={() => {
                            setImageStatus('loading');
                            setImageRetryKey((key) => key + 1);
                          }}
                        >
                          重试加载
                        </button>
                      )}
                    </div>
                  )}
                  {imageStatus === 'loading' && !currentAsset?.unavailable && (
                    <div className="annotation-image-loading">图像加载中…</div>
                  )}
                  <svg
                    className="annotation-overlay-svg"
                    width={fitted.width}
                    height={fitted.height}
                    viewBox={`0 0 ${fitted.width} ${fitted.height}`}
                    onPointerDown={handleOverlayPointerDown}
                    onDoubleClick={(event) => {
                      if (tool === 'add-seg' && draftSeg.length >= 3) {
                        event.preventDefault();
                        finishSeg();
                      }
                    }}
                  >
                    {annotations.map(renderAnnotation)}
                    {draftBox && (
                      <rect
                        x={draftBox.x * fitted.width}
                        y={draftBox.y * fitted.height}
                        width={Math.max(1, draftBox.w * fitted.width)}
                        height={Math.max(1, draftBox.h * fitted.height)}
                        fill="rgba(96, 165, 250, 0.2)"
                        stroke="#ffffff"
                        strokeDasharray="6 4"
                        strokeWidth={2}
                      />
                    )}
                    {draftSeg.length > 0 && (
                      <>
                        <polyline
                          points={draftSeg
                            .map(([x, y]) => `${x * fitted.width},${y * fitted.height}`)
                            .join(' ')}
                          fill="rgba(251, 191, 36, 0.12)"
                          stroke="#ffffff"
                          strokeDasharray="6 4"
                          strokeWidth={2}
                        />
                        {draftSeg.map(([x, y], idx) => (
                          <circle
                            key={idx}
                            cx={x * fitted.width}
                            cy={y * fitted.height}
                            r={4.5}
                            className="annotation-handle"
                          />
                        ))}
                      </>
                    )}
                  </svg>
                </div>
              )}
            </div>

            <div className="annotation-stage-foot">
              <span>
                {annotations.length} 条标注
                {deletedIds.length > 0 ? ` · 待删除 ${deletedIds.length}` : ''}
              </span>
              <span>{currentAsset?.dimensions || `${naturalSize.w}×${naturalSize.h}`}</span>
            </div>
          </section>

          <aside className="annotation-sidebar">
            <div className="annotation-sidebar-section">
              <div className="annotation-sidebar-heading">
                <span>当前图片标注</span>
                <span className="annotation-sidebar-count">{annotations.length}</span>
              </div>
              <div className="annotation-list">
                {annotations.length === 0 ? (
                  <div className="annotation-list-empty">此图片暂无标注，可添加矩形或多边形。</div>
                ) : (
                  annotations.map((annotation) => {
                    const selected = annotation.id === selectedId;
                    return (
                      <div
                        key={annotation.id}
                        className={`annotation-list-item ${selected ? 'selected' : ''}`}
                        onClick={() => setSelectedId(annotation.id)}
                      >
                        <span className={`annotation-kind-badge ${annotation.geometry.kind}`}>
                          {annotation.geometry.kind === 'bbox' ? '矩形' : '多边形'}
                        </span>
                        <span className="annotation-list-label">
                          {annotation.label || '未命名标注'}
                        </span>
                        {annotation.isNew && (
                          <span className="annotation-new-badge">新</span>
                        )}
                        {(annotation.isNew || annotation.dirty) && (
                          <span className="annotation-dirty-dot" title="未保存" />
                        )}
                        {canEdit && (
                          <button
                            type="button"
                            className="mini-icon-btn"
                            title="删除标注"
                            onClick={(event) => {
                              event.stopPropagation();
                              removeAnnotation(annotation.id);
                            }}
                          >
                            <MaterialIcon name="delete" size={15} />
                          </button>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            </div>

            <div className="annotation-sidebar-section">{renderSelectedInspector()}</div>

            <div className="annotation-sidebar-section annotation-filmstrip-section">
              <div className="annotation-sidebar-heading">
                <span>数据集图片</span>
                <span className="annotation-sidebar-count">{assetList.length}</span>
              </div>
              <div className="annotation-filmstrip">
                {assetList.map((asset) => {
                  const count = asset.annotationCount ?? asset.annotations?.length ?? 0;
                  return (
                    <button
                      key={asset.id}
                      type="button"
                      className={`annotation-filmstrip-item ${
                        asset.id === currentAssetId ? 'active' : ''
                      }`}
                      title={asset.title}
                      onClick={() => switchAsset(asset.id)}
                    >
                      {asset.unavailable || !asset.thumbnailUrl ? (
                        <MaterialIcon name="image_not_supported" size={18} />
                      ) : (
                        <img src={asset.thumbnailUrl} alt={asset.title} />
                      )}
                      {count > 0 && (
                        <span className="annotation-filmstrip-count">{count}</span>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
          </aside>
        </div>
      </div>
    </div>
  );
};
