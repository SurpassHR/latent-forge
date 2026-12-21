import React from 'react';
import type {
  AnnotationDatasetAsset,
  AnnotationDatasetDetail,
  AnnotationDatasetSummary,
} from '../../types/flow';
import { MaterialIcon } from '../MaterialIcon';
import { ImageViewport } from './ImageViewport';
import type { OverlayItem } from './types';

interface SavedDatasetListProps {
  datasetsLoading: boolean;
  annotationDatasets: AnnotationDatasetSummary[];
  savedDatasetId: string | null;
  loadAnnotationDatasets: (preferId?: string | null) => Promise<void>;
  loadSavedDataset: (collectionId: string) => Promise<void>;
  savedDatasetError: string;
  savedDatasetLoading: boolean;
  savedDataset: AnnotationDatasetDetail | null;
  onOpenCollection: (collectionId: string) => void;
  savedAssets: AnnotationDatasetAsset[];
  savedAssetIndex: number;
  setSavedAssetIndex: (index: number) => void;
  savedAsset: AnnotationDatasetAsset | null;
  savedOverlayItems: OverlayItem[];
}

export const SavedDatasetList: React.FC<SavedDatasetListProps> = ({
  datasetsLoading,
  annotationDatasets,
  savedDatasetId,
  loadAnnotationDatasets,
  loadSavedDataset,
  savedDatasetError,
  savedDatasetLoading,
  savedDataset,
  onOpenCollection,
  savedAssets,
  savedAssetIndex,
  setSavedAssetIndex,
  savedAsset,
  savedOverlayItems,
}) => {
  return (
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
  );
};
