import React from 'react';
import type {
  AnnotationDatasetDetail,
  AnnotationDatasetSummary,
  PrivacyDetectionSaveResult,
} from '../../types/flow';
import { FilterSelect } from '../FilterSelect';
import { MaterialIcon } from '../MaterialIcon';
import type { KeptDetections } from './types';

interface SaveDatasetCardProps {
  saveTargetMode: 'new' | 'existing';
  setSaveTargetMode: (mode: 'new' | 'existing') => void;
  newDatasetName: string;
  setNewDatasetName: (value: string) => void;
  saveDatasetId: string;
  setSaveDatasetId: (value: string) => void;
  annotationDatasets: AnnotationDatasetSummary[];
  targetError: string;
  selectedSaveTargetName: string;
  keptCount: number;
  saveableAssetIds: string[];
  reviewedCount: number;
  existingTargetSummary: AnnotationDatasetSummary | null;
  keptDetections: KeptDetections;
  activeJob: boolean;
  canSave: boolean;
  saveAnnotations: () => Promise<void>;
  saving: boolean;
  savedDataset: AnnotationDatasetDetail | null;
  onOpenCollection: (collectionId: string) => void;
  saveError: string;
  saveResult: PrivacyDetectionSaveResult | null;
}

export const SaveDatasetCard: React.FC<SaveDatasetCardProps> = ({
  saveTargetMode,
  setSaveTargetMode,
  newDatasetName,
  setNewDatasetName,
  saveDatasetId,
  setSaveDatasetId,
  annotationDatasets,
  targetError,
  selectedSaveTargetName,
  keptCount,
  saveableAssetIds,
  reviewedCount,
  existingTargetSummary,
  keptDetections,
  activeJob,
  canSave,
  saveAnnotations,
  saving,
  savedDataset,
  onOpenCollection,
  saveError,
  saveResult,
}) => {
  return (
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
  );
};
