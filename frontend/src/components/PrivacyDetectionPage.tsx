import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { apiClient } from '../services/apiClient';
import type {
  AnnotationDatasetDetail,
  AnnotationDatasetSummary,
  AnnotationGeometry,
  CollectionItem,
  MediaAsset,
  PrivacyDetectionJob,
  PrivacyDetectionModelStatus,
  PrivacyDetectionResult,
  PrivacyDetectionSaveResult,
} from '../types/flow';
import { MaterialIcon } from './MaterialIcon';
import { PrivacyModelManagerModal } from './PrivacyModelManagerModal';
import { usePrivacyDetectionJobs } from '../hooks/usePrivacyDetectionJobs';
import { DetectionJobCard } from './privacy/DetectionJobCard';
import { DetectionResultList } from './privacy/DetectionResultList';
import { PrivacyToolbar } from './privacy/PrivacyToolbar';
import { SaveDatasetCard } from './privacy/SaveDatasetCard';
import { SavedDatasetList } from './privacy/SavedDatasetList';
import { toAnnotationGeometry, toOverlayGeometry } from './privacy/geometry';
import {
  ACTIVE_JOB_STATUSES,
  IMAGE_EXT_RE,
  LIBRARY_SOURCE_ID,
  detectionKey,
  errorMessage,
  isEditableElement,
  makeDefaultDatasetName,
  readStoredState,
  sourceAssetId,
  writeStoredState,
} from './privacy/utils';
import type { StoredPrivacyState } from './privacy/utils';
import type { OverlayItem } from './privacy/types';

interface PrivacyDetectionPageProps {
  collections: CollectionItem[];
  assets: MediaAsset[];
  getResolvedCollectionAssets: (collectionId: string) => MediaAsset[];
  onAssetsUploaded: (assets: MediaAsset[]) => void;
  onRefreshWorkspace: () => Promise<void>;
  onOpenCollection: (collectionId: string) => void;
  onToast: (message: string) => void;
}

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

  const [starting, setStarting] = useState(false);
  const [canceling, setCanceling] = useState(false);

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

  const resetReviewState = useCallback(() => {
    setSelectedResultIndex(0);
    setSelectedDetectionKey(null);
    setEdits({});
  }, []);

  const { job, setJob, jobLoading, jobError, setJobError, applyJob } =
    usePrivacyDetectionJobs(resetReviewState);

  useEffect(() => {
    localItemsRef.current = localItems;
  }, [localItems]);

  useEffect(
    () => () => {
      localItemsRef.current.forEach((item) => URL.revokeObjectURL(item.previewUrl));
    },
    []
  );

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
    writeStoredState({
      sourceMode,
      selectedCollectionId: selectedCollectionId || undefined,
      includeSubcollections,
    });
  }, [sourceMode, selectedCollectionId, includeSubcollections]);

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

            <PrivacyToolbar
              pendingCount={pendingCount}
              sourceMode={sourceMode}
              setSourceMode={setSourceMode}
              selectedCollectionId={selectedCollectionId}
              setSelectedCollectionId={setSelectedCollectionId}
              includeSubcollections={includeSubcollections}
              setIncludeSubcollections={setIncludeSubcollections}
              collectionOptions={collectionOptions}
              pendingCollectionAssets={pendingCollectionAssets}
              dragActive={dragActive}
              localFileInputRef={localFileInputRef}
              localItems={localItems}
              removeLocalItem={removeLocalItem}
              clearLocalItems={clearLocalItems}
              confidence={confidence}
              setConfidence={setConfidence}
              device={device}
              setDevice={setDevice}
              activeJob={activeJob}
              canceling={canceling}
              job={job}
              cancelDetection={cancelDetection}
              canStart={canStart}
              starting={starting}
              startDetection={startDetection}
              modelMissing={modelMissing}
              downloadingModels={downloadingModels}
              downloadModels={downloadModels}
              jobError={jobError}
              modelLoading={modelLoading}
              setModelManagerOpen={setModelManagerOpen}
              modelStatus={modelStatus}
              effectiveSegModel={effectiveSegModel}
              effectiveBboxModels={effectiveBboxModels}
              bboxAvailableCount={bboxAvailableCount}
              modelDependencyHint={modelDependencyHint}
              modelError={modelError}
            />

            <section className="privacy-main-column">
              <DetectionJobCard
                jobLoading={jobLoading}
                job={job}
                activeJob={activeJob}
                currentTitle={currentTitle}
                jobError={jobError}
                failedAssetIds={failedAssetIds}
                allResults={allResults}
                retryFailed={retryFailed}
                restartDetection={restartDetection}
              />

              {allResults.length > 0 && (
                <DetectionResultList
                  allResults={allResults}
                  keptCount={keptCount}
                  assetById={assetById}
                  edits={edits}
                  selectedResult={selectedResult}
                  selectedAsset={selectedAsset}
                  setSelectedResultIndex={setSelectedResultIndex}
                  selectedDetectionKey={selectedDetectionKey}
                  setSelectedDetectionKey={setSelectedDetectionKey}
                  visibleDetections={visibleDetections}
                  selectedOverlayItems={selectedOverlayItems}
                  markResultReviewed={markResultReviewed}
                  retryFailed={retryFailed}
                  toggleReviewed={toggleReviewed}
                  deleteDetection={deleteDetection}
                />
              )}

              {allResults.length > 0 && (
                <SaveDatasetCard
                  saveTargetMode={saveTargetMode}
                  setSaveTargetMode={setSaveTargetMode}
                  newDatasetName={newDatasetName}
                  setNewDatasetName={setNewDatasetName}
                  saveDatasetId={saveDatasetId}
                  setSaveDatasetId={setSaveDatasetId}
                  annotationDatasets={annotationDatasets}
                  targetError={targetError}
                  selectedSaveTargetName={selectedSaveTargetName}
                  keptCount={keptCount}
                  saveableAssetIds={saveableAssetIds}
                  reviewedCount={reviewedCount}
                  existingTargetSummary={existingTargetSummary}
                  keptDetections={keptDetections}
                  activeJob={activeJob}
                  canSave={canSave}
                  saveAnnotations={saveAnnotations}
                  saving={saving}
                  savedDataset={savedDataset}
                  onOpenCollection={onOpenCollection}
                  saveError={saveError}
                  saveResult={saveResult}
                />
              )}

              <SavedDatasetList
                datasetsLoading={datasetsLoading}
                annotationDatasets={annotationDatasets}
                savedDatasetId={savedDatasetId}
                loadAnnotationDatasets={loadAnnotationDatasets}
                loadSavedDataset={loadSavedDataset}
                savedDatasetError={savedDatasetError}
                savedDatasetLoading={savedDatasetLoading}
                savedDataset={savedDataset}
                onOpenCollection={onOpenCollection}
                savedAssets={savedAssets}
                savedAssetIndex={savedAssetIndex}
                setSavedAssetIndex={setSavedAssetIndex}
                savedAsset={savedAsset}
                savedOverlayItems={savedOverlayItems}
              />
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
