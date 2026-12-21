import React from 'react';
import { MaterialIcon } from '../MaterialIcon';
import { toOverlayGeometry } from './geometry';
import type { VisibleDetection } from './types';

interface DetectionItemEditorProps {
  visibleDetections: VisibleDetection[];
  selectedDetectionKey: string | null;
  setSelectedDetectionKey: (key: string | null) => void;
  toggleReviewed: (key: string, nextValue?: boolean) => void;
  deleteDetection: (key: string) => void;
}

export const DetectionItemEditor: React.FC<DetectionItemEditorProps> = ({
  visibleDetections,
  selectedDetectionKey,
  setSelectedDetectionKey,
  toggleReviewed,
  deleteDetection,
}) => {
  return (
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
  );
};
