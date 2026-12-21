import React from 'react';
import type { MediaAsset, PrivacyDetectionResult } from '../../types/flow';
import { MaterialIcon } from '../MaterialIcon';
import { DetectionItemEditor } from './DetectionItemEditor';
import { ImageViewport } from './ImageViewport';
import { detectionKey, displayError, sourceAssetId, sourceTitle } from './utils';
import type { DetectionEdits, OverlayItem, VisibleDetection } from './types';

interface DetectionResultListProps {
  allResults: PrivacyDetectionResult[];
  keptCount: number;
  assetById: Map<string, MediaAsset>;
  edits: DetectionEdits;
  selectedResult: PrivacyDetectionResult | null;
  selectedAsset: MediaAsset | undefined;
  setSelectedResultIndex: (index: number) => void;
  selectedDetectionKey: string | null;
  setSelectedDetectionKey: (key: string | null) => void;
  visibleDetections: VisibleDetection[];
  selectedOverlayItems: OverlayItem[];
  markResultReviewed: (result: PrivacyDetectionResult, reviewed: boolean) => void;
  retryFailed: () => Promise<void>;
  toggleReviewed: (key: string, nextValue?: boolean) => void;
  deleteDetection: (key: string) => void;
}

export const DetectionResultList: React.FC<DetectionResultListProps> = ({
  allResults,
  keptCount,
  assetById,
  edits,
  selectedResult,
  selectedAsset,
  setSelectedResultIndex,
  selectedDetectionKey,
  setSelectedDetectionKey,
  visibleDetections,
  selectedOverlayItems,
  markResultReviewed,
  retryFailed,
  toggleReviewed,
  deleteDetection,
}) => {
  return (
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
                          <DetectionItemEditor
                            visibleDetections={visibleDetections}
                            selectedDetectionKey={selectedDetectionKey}
                            setSelectedDetectionKey={setSelectedDetectionKey}
                            toggleReviewed={toggleReviewed}
                            deleteDetection={deleteDetection}
                          />
                        )}
                      </>
                    ) : null}
                  </div>
                </div>
              </div>
  );
};
