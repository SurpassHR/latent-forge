import React from 'react';
import type { RemoteTrainingRun } from '../../types/flow';
import { MaterialIcon } from '../MaterialIcon';
import { formatTrainingSpeed } from '../TrainingJobDetailModal';
import {
  formatFullTimestamp,
  formatRunDuration,
  formatSecondsDuration,
  formatTimestamp,
  type SampleCompareContext,
} from './trainingFormatters';
import { TrainingSampleStrip } from './TrainingSamplePreview';

interface TrainingRemoteRunsProps {
  visibleRemoteRuns: RemoteTrainingRun[];
  stoppingServerId: string | null;
  nowMs: number;
  onStopRemoteRun: (run: RemoteTrainingRun) => Promise<void>;
  onOpenSampleCompare: React.Dispatch<React.SetStateAction<SampleCompareContext | null>>;
}

export const TrainingRemoteRuns: React.FC<TrainingRemoteRunsProps> = ({
  visibleRemoteRuns,
  stoppingServerId,
  nowMs,
  onStopRemoteRun,
  onOpenSampleCompare,
}) => {
  if (visibleRemoteRuns.length === 0) return null;

  return (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, marginBottom: 18 }}>
          {visibleRemoteRuns.map((run) => {
            const pct = Math.max(0, Math.min(100, Math.round(run.percent || 0)));
            const safeHttpUrl =
              run.serverUrl &&
              (run.serverUrl.startsWith('http://') || run.serverUrl.startsWith('https://'))
                ? run.serverUrl
                : '';

            return (
              <div key={`${run.serverId}:${run.id}`} className="train-job-card train-job-card-remote">
                <div
                  style={{
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'stretch',
                    gap: 10,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                    <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 600 }}>
                      {run.loraName}
                    </span>
                    {run.datasetName && run.datasetName !== run.loraName && (
                      <span className="forge-micro-badge">{run.datasetName}</span>
                    )}
                    <span className="forge-micro-badge">{run.id}</span>
                    <span className="forge-micro-badge">
                      {run.family ? `${run.family} · ` : ''}
                      {run.trainMode.toUpperCase()} · r{run.rank} · {run.epochs}e · {run.megapixels} MP
                    </span>
                    <span
                      className="forge-micro-badge"
                      style={{ color: '#34d399', borderColor: '#34d39955' }}
                    >
                      Fizgig 实时运行 · {run.stage || '训练中'}
                    </span>
                  </div>

                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    {safeHttpUrl && (
                      <a
                        href={safeHttpUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        style={{
                          height: 30,
                          padding: '0 12px',
                          borderRadius: 999,
                          background: 'rgba(168,199,250,0.14)',
                          color: '#a8c7fa',
                          fontSize: 12,
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 4,
                          textDecoration: 'none',
                        }}
                      >
                        <MaterialIcon name="open_in_new" size={14} />
                        <span>打开 Fizgig</span>
                      </a>
                    )}
                    <button
                      type="button"
                      disabled={stoppingServerId === run.serverId}
                      style={{
                        height: 30,
                        padding: '0 12px',
                        borderRadius: 999,
                        background: 'rgba(242,139,130,0.16)',
                        color: '#f28b82',
                        fontSize: 12,
                        opacity: stoppingServerId === run.serverId ? 0.6 : 1,
                      }}
                      onClick={() => void onStopRemoteRun(run)}
                    >
                      {stoppingServerId === run.serverId ? '停止中…' : '停止'}
                    </button>
                  </div>
                </div>

                <div>
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      fontSize: 12,
                      color: 'rgba(255,255,255,0.68)',
                      marginBottom: 6,
                    }}
                  >
                    <span>
                      节点：{run.serverName}
                      {run.gpu ? ` · ${run.gpu}` : ''}
                    </span>
                    <span>
                      Epoch {run.currentEpoch}/{run.epochs} · Step {run.step}/{run.totalSteps} ({pct}%)
                    </span>
                  </div>
                  <div className="train-progress-track">
                    <div className="train-progress-fill" style={{ width: `${pct}%` }} />
                  </div>
                </div>

                <div className="train-metric-grid">
                  <div className="train-metric-box">
                    <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>Loss</div>
                    <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>{run.loss}</div>
                  </div>
                  <div className="train-metric-box">
                    <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>学习率 LR</div>
                    <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>{run.lr || '—'}</div>
                  </div>
                  <div className="train-metric-box">
                    <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>训练速度</div>
                    <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                      {formatTrainingSpeed(run.speedItPerSec, run.speedText)}
                    </div>
                  </div>
                  <div className="train-metric-box">
                    <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>预计剩余 ETA</div>
                    <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                      {run.etaText || formatSecondsDuration(run.etaSec)}
                    </div>
                  </div>
                </div>

                <div className="train-time-meta">
                  <span title={formatFullTimestamp(run.startedAt)}>
                    开始：<strong>{formatTimestamp(run.startedAt)}</strong>
                  </span>
                  <span>
                    结束：<strong>进行中</strong>
                  </span>
                  <span>
                    已运行：<strong>{formatRunDuration(run.startedAt, null, nowMs)}</strong>
                  </span>
                </div>

                {run.samples.length > 0 && (
                  <div>
                    <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 8 }}>
                      Epoch 实时采样预览（点击放大对比）
                    </div>
                    <TrainingSampleStrip
                      samples={run.samples}
                      onSelectSample={(idx) =>
                        onOpenSampleCompare({
                          title: run.loraName || run.datasetName,
                          samples: run.samples,
                          index: idx,
                          compareBase: 'ref',
                        })
                      }
                    />
                  </div>
                )}
              </div>
            );
          })}
        </div>
  );
};
