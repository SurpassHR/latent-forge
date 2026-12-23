import React from 'react';
import type { TrainingJob } from '../../types/flow';
import { MaterialIcon } from '../MaterialIcon';
import {
  formatEpochRemainingSteps,
  formatTrainingSpeed,
  ResourceStatsBar,
} from '../TrainingJobDetailModal';
import { formatFullTimestamp, formatJobEta, formatTimestamp, hfBackupFiles } from './trainingFormatters';
import { RollingNumber } from './RollingNumber';

interface TrainingJobTelemetryPanelProps {
  job: TrainingJob;
  pct: number;
  isRunning: boolean;
  startMs: number | null;
  durationText: string;
}

export const TrainingJobTelemetryPanel: React.FC<TrainingJobTelemetryPanelProps> = ({
  job,
  pct,
  isRunning,
  startMs,
  durationText,
}) => {
  const hfLoraFiles = hfBackupFiles(job).filter((f) => f.kind === 'lora');
  const latestHfLora = hfLoraFiles.length > 0 ? hfLoraFiles[hfLoraFiles.length - 1] : null;
  const archivedFileName =
    latestHfLora?.name ||
    (job.hfBackup?.state === 'done' && job.loraName
      ? `${job.loraName}.safetensors`
      : job.loraName
        ? `${job.loraName}.safetensors`
        : job.loraFilename || '');
  const showProductBox = Boolean(
    job.loraFilename ||
      latestHfLora ||
      (job.hfBackup?.state === 'done' && job.loraName)
  );
  return (
  <>
                {/* Progress Bar */}
                <div>
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 12,
                      fontSize: 12,
                      color: 'rgba(255,255,255,0.68)',
                      marginBottom: 6,
                    }}
                  >
                    <span
                      style={{
                        minWidth: 0,
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      节点：{job.serverName} · {job.systemStats?.deviceName || job.gpu}
                    </span>
                    <span
                      style={{
                        flexShrink: 0,
                        whiteSpace: 'nowrap',
                        fontVariantNumeric: 'tabular-nums',
                      }}
                    >
                      Step {job.step}/{job.totalSteps} ({pct}%)
                    </span>
                  </div>
                  <div className="train-progress-track">
                    <div className="train-progress-fill" style={{ width: `${pct}%` }} />
                  </div>
                </div>

                {/* Telemetry Grid */}
                <div className="train-metric-grid">
                  <div className="train-metric-box">
                    <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>Epoch</div>
                    <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                      <RollingNumber value={`${job.currentEpoch}/${job.epochs}`} />
                    </div>
                  </div>
                  <div className="train-metric-box">
                    <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>Loss</div>
                    <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                      <RollingNumber value={job.loss} />
                    </div>
                  </div>
                  <div className="train-metric-box">
                    <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>学习率 LR</div>
                    <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                      <RollingNumber value={job.lr} />
                    </div>
                  </div>
                  <div className="train-metric-box">
                    <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>训练速度</div>
                    <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                      <RollingNumber value={formatTrainingSpeed(job.speedItPerSec)} />
                    </div>
                  </div>
                  <div className="train-metric-box">
                    <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>本轮剩余步数</div>
                    <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                      <RollingNumber value={formatEpochRemainingSteps(job)} />
                    </div>
                  </div>
                  <div className="train-metric-box">
                    <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>预计剩余 ETA</div>
                    <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                      <RollingNumber value={formatJobEta(job)} />
                    </div>
                  </div>
                  {showProductBox && (
                    <div className="train-metric-box" style={{ gridColumn: 'span 2' }}>
                      <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>
                        {job.hfBackup?.state === 'done'
                          ? isRunning
                            ? 'HF 已归档最新检查点'
                            : 'HF 已归档产物'
                          : '产物名（仅在训练端，尚未归档 HF）'}
                      </div>
                      <div
                        style={{
                          fontSize: 12.5,
                          fontWeight: 600,
                          marginTop: 2,
                          color: job.hfBackup?.state === 'done' ? '#34d399' : '#fdd663',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                        title={archivedFileName}
                      >
                        {archivedFileName}
                      </div>
                    </div>
                  )}
                </div>

                {/* Timestamps & Elapsed Duration */}
                <div className="train-time-meta">
                  <span title={formatFullTimestamp(startMs)}>
                    开始：<strong>{formatTimestamp(startMs)}</strong>
                  </span>
                  <span title={isRunning ? undefined : formatFullTimestamp(job.endedAt)}>
                    结束：<strong>{isRunning ? '进行中' : formatTimestamp(job.endedAt)}</strong>
                  </span>
                  <span>
                    {isRunning ? '已运行' : '运行时长'}：<strong>{durationText}</strong>
                  </span>
                  <span
                    className="train-time-meta-created"
                    title={formatFullTimestamp(job.createdAt)}
                  >
                    创建：{formatTimestamp(job.createdAt)}
                  </span>
                </div>

                {/* Machine Resource Usage (VRAM / RAM / Disk) */}
                <ResourceStatsBar stats={job.systemStats} live={isRunning} />

                {/* Error Callout */}
                {job.error && (
                  <div className="train-job-error">
                    <MaterialIcon name="error_outline" size={15} />
                    <span>{job.error}</span>
                  </div>
                )}
  </>
  );
};
