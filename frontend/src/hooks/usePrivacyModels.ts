import { useCallback, useState } from 'react';
import { apiClient } from '../services/apiClient';
import type { PrivacyDetectionModelStatus } from '../types/flow';
import { errorMessage } from '../components/privacy/utils';

export function usePrivacyModels(onToast: (message: string) => void) {
  const [modelStatus, setModelStatus] = useState<PrivacyDetectionModelStatus | null>(
    null
  );
  const [modelLoading, setModelLoading] = useState(true);
  const [modelError, setModelError] = useState('');
  const [downloadingModels, setDownloadingModels] = useState(false);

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

  const modelDependencyHint =
    modelStatus && !modelStatus.dependencies.ultralytics
      ? '未检测到 ultralytics 依赖；可执行 pip install "ultralytics>=8.3" 后重启服务。'
      : '';

  return {
    modelStatus,
    modelLoading,
    modelError,
    downloadingModels,
    loadModelStatus,
    handleModelStatusChange,
    downloadModels,
    bboxAvailableCount,
    effectiveSegModel,
    effectiveBboxModels,
    modelMissing,
    modelDependencyHint,
  };
}
