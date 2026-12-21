import React from 'react';
import type { PrivacyDetectionJob, PrivacyDetectionResult } from '../../types/flow';
import { MaterialIcon } from '../MaterialIcon';
import { displayError, jobStatusLabel, jobStatusTitle } from './utils';

interface DetectionJobCardProps {
  jobLoading: boolean;
  job: PrivacyDetectionJob | null;
  activeJob: boolean;
  currentTitle: string;
  jobError: string;
  failedAssetIds: string[];
  allResults: PrivacyDetectionResult[];
  retryFailed: () => Promise<void>;
  restartDetection: () => Promise<void>;
}

export const DetectionJobCard: React.FC<DetectionJobCardProps> = ({
  jobLoading,
  job,
  activeJob,
  currentTitle,
  jobError,
  failedAssetIds,
  allResults,
  retryFailed,
  restartDetection,
}) => {
  return (
    <>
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
    </>
  );
};
