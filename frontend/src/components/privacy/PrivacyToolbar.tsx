import React from 'react';
import type {
  MediaAsset,
  PrivacyDetectionJob,
  PrivacyDetectionManagedModel,
  PrivacyDetectionModelStatus,
} from '../../types/flow';
import { FilterSelect } from '../FilterSelect';
import { MaterialIcon } from '../MaterialIcon';
import type { CollectionOption, LocalImageItem } from './types';
import { LIBRARY_SOURCE_ID } from './utils';

interface PrivacyToolbarProps {
  pendingCount: number;
  sourceMode: 'collection' | 'local';
  setSourceMode: (mode: 'collection' | 'local') => void;
  selectedCollectionId: string;
  setSelectedCollectionId: (value: string) => void;
  includeSubcollections: boolean;
  setIncludeSubcollections: (value: boolean) => void;
  collectionOptions: CollectionOption[];
  pendingCollectionAssets: MediaAsset[];
  dragActive: boolean;
  localFileInputRef: React.RefObject<HTMLInputElement | null>;
  localItems: LocalImageItem[];
  removeLocalItem: (id: string) => void;
  clearLocalItems: () => void;
  confidence: number;
  setConfidence: (value: number) => void;
  device: string;
  setDevice: (value: string) => void;
  activeJob: boolean;
  canceling: boolean;
  job: PrivacyDetectionJob | null;
  cancelDetection: () => Promise<void>;
  canStart: boolean;
  starting: boolean;
  startDetection: () => Promise<void>;
  modelMissing: boolean;
  downloadingModels: boolean;
  downloadModels: () => Promise<void>;
  jobError: string;
  modelLoading: boolean;
  setModelManagerOpen: (open: boolean) => void;
  modelStatus: PrivacyDetectionModelStatus | null;
  effectiveSegModel: PrivacyDetectionManagedModel | null;
  effectiveBboxModels: PrivacyDetectionManagedModel[];
  bboxAvailableCount: number;
  modelDependencyHint: string;
  modelError: string;
}

export const PrivacyToolbar: React.FC<PrivacyToolbarProps> = ({
  pendingCount,
  sourceMode,
  setSourceMode,
  selectedCollectionId,
  setSelectedCollectionId,
  includeSubcollections,
  setIncludeSubcollections,
  collectionOptions,
  pendingCollectionAssets,
  dragActive,
  localFileInputRef,
  localItems,
  removeLocalItem,
  clearLocalItems,
  confidence,
  setConfidence,
  device,
  setDevice,
  activeJob,
  canceling,
  job,
  cancelDetection,
  canStart,
  starting,
  startDetection,
  modelMissing,
  downloadingModels,
  downloadModels,
  jobError,
  modelLoading,
  setModelManagerOpen,
  modelStatus,
  effectiveSegModel,
  effectiveBboxModels,
  bboxAvailableCount,
  modelDependencyHint,
  modelError,
}) => {
  return (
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
  );
};
