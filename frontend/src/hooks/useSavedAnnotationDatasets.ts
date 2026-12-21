import { useCallback, useMemo, useState } from 'react';
import type { Dispatch, SetStateAction } from 'react';
import { apiClient } from '../services/apiClient';
import type {
  AnnotationDatasetDetail,
  AnnotationDatasetSummary,
} from '../types/flow';
import type { OverlayItem } from '../components/privacy/types';
import {
  errorMessage,
  readStoredState,
  writeStoredState,
} from '../components/privacy/utils';

export function useSavedAnnotationDatasets(
  initialSavedDatasetId: string | null,
  setSaveDatasetId: Dispatch<SetStateAction<string>>
) {
  const [annotationDatasets, setAnnotationDatasets] = useState<
    AnnotationDatasetSummary[]
  >([]);
  const [datasetsLoading, setDatasetsLoading] = useState(false);
  const [savedDatasetId, setSavedDatasetId] = useState<string | null>(
    initialSavedDatasetId
  );
  const [savedDataset, setSavedDataset] = useState<AnnotationDatasetDetail | null>(
    null
  );
  const [savedDatasetError, setSavedDatasetError] = useState('');
  const [savedDatasetLoading, setSavedDatasetLoading] = useState(false);
  const [savedAssetIndex, setSavedAssetIndex] = useState(0);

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
    [setSaveDatasetId]
  );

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

  return {
    annotationDatasets,
    datasetsLoading,
    savedDatasetId,
    setSavedDatasetId,
    savedDataset,
    setSavedDataset,
    savedDatasetError,
    savedDatasetLoading,
    savedAssetIndex,
    setSavedAssetIndex,
    loadSavedDataset,
    loadAnnotationDatasets,
    savedAsset,
    savedAssets,
    savedOverlayItems,
  };
}
