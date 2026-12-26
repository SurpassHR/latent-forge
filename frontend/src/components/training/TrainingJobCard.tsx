import React from 'react';
import { apiClient } from '../../services/apiClient';
import type { ServerInstance, TrainingJob } from '../../types/flow';
import { FilterSelect } from '../FilterSelect';
import { MaterialIcon } from '../MaterialIcon';
import { PHASE_LABELS, isJobRunningPhase } from './phaseLabels';
import {
  formatRunDuration,
  hfBackupFiles,
  type SampleCompareContext,
} from './trainingFormatters';
import { TrainingHfBackupPanel } from './TrainingHfBackupPanel';
import { TrainingJobTelemetryPanel } from './TrainingJobTelemetryPanel';
import { TrainingSamplePreview } from './TrainingSamplePreview';

export interface TrainingJobCardProps {
  job: TrainingJob;
  viewedWorkspaceId?: string | null;
  servers: ServerInstance[];
  trainServers: ServerInstance[];
  continueExtraByJob: Record<string, number>;
  continueServerByJob: Record<string, string>;
  selectedLoraFileByJob: Record<string, string>;
  setSelectedLoraFileByJob: React.Dispatch<React.SetStateAction<Record<string, string>>>;
  nowMs: number;
  onContinue: (jobId: string, extraEpochs: number, serverId?: string) => void;
  onResume: (jobId: string) => void;
  onUploadToHf: (
    jobId: string,
    executor?: 'auto' | 'modal-cpu' | 'fizgig-host',
    targetLora?: string
  ) => Promise<void>;
  onStop: (jobId: string) => void;
  onPause: (jobId: string) => void;
  onRetry: (jobId: string) => void;
  onDelete: (jobId: string) => void;
  onOpenDetail: (jobId: string) => void;
  onSaveTemplate?: (job: TrainingJob) => void;
  onOpenSampleCompare: React.Dispatch<React.SetStateAction<SampleCompareContext | null>>;
  onSetContinueExtra: (jobId: string, value: number) => void;
  onSetContinueServer: (jobId: string, value: string) => void;
  onCopyCommand: (cmd: string, label: string) => Promise<void>;
  onToast: (msg: string) => void;
}

export const TrainingJobCard: React.FC<TrainingJobCardProps> = ({
  job,
  viewedWorkspaceId = null,
  servers,
  trainServers,
  continueExtraByJob,
  continueServerByJob,
  selectedLoraFileByJob,
  setSelectedLoraFileByJob,
  nowMs,
  onContinue,
  onResume,
  onUploadToHf,
  onPause,
  onStop,
  onRetry,
  onDelete,
  onOpenDetail,
  onSaveTemplate,
  onOpenSampleCompare,
  onSetContinueExtra,
  onSetContinueServer,
  onCopyCommand,
  onToast,
}) => {
          const basePhaseMeta =
            PHASE_LABELS[job.phase] || { label: job.phase, color: '#c4c7c5' };
          const hfFiles = hfBackupFiles(job);
          const hasHfLora = Boolean(
            job.hfBackup?.finalDownloadUrl ||
              hfFiles.some((f) => f.kind === 'lora')
          );
          const phaseMeta =
            job.phase === 'completed'
              ? job.hfBackup?.state === 'done'
                ? hasHfLora
                  ? { label: '已完成 · 已归档 HF', color: '#34d399' }
                  : { label: '已完成 · 仅归档数据集', color: '#fdd663' }
                : job.hfBackup?.state === 'running'
                  ? { label: '已完成 · HF 上传中…', color: '#a8c7fa' }
                  : job.hfBackup?.state === 'error' || job.hfBackup?.state === 'partial'
                    ? { label: '已完成 · HF 归档异常', color: '#f28b82' }
                    : { label: '已完成 · 仅在训练端', color: '#fdd663' }
              : basePhaseMeta;
          const pct =
            job.totalSteps > 0 ? Math.round((job.step / job.totalSteps) * 100) : 0;
          const isRunning = isJobRunningPhase(job.phase);
          const startMs = job.startedAt || (isRunning ? job.createdAt : null);
          const durationText = isRunning
            ? formatRunDuration(startMs, null, nowMs)
            : formatRunDuration(job.startedAt, job.endedAt, nowMs);

          return (
            <div className="train-job-card">
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'stretch',
        gap: 10,
      }}
    >
      <div
        style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', cursor: 'pointer' }}
        title="点击查看任务详情与 Fizgig 训练日志"
        onClick={() => onOpenDetail(job.id)}
      >
        <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 600 }}>
          {job.datasetName}
        </span>
        {/* The queue is global, so every job carries its origin. Show
            it only when it differs from the workspace in view. */}
        {job.workspaceName && job.workspaceId !== viewedWorkspaceId && (
          <span
            className="forge-micro-badge"
            title={`工作区：${job.workspaceName}`}
            style={{ color: '#a8c7fa', borderColor: 'rgba(168,199,250,0.35)' }}
          >
            {job.workspaceName}
          </span>
        )}
        {job.loraName && job.loraName !== job.datasetName && (
          <span className="forge-micro-badge">{job.loraName}</span>
        )}
        {job.targetLora && job.targetLora !== job.loraName && (
          <span
            className="forge-micro-badge"
            title="HF 归档仓库组名 (target)"
            style={{ color: '#a8c7fa', borderColor: 'rgba(168,199,250,0.35)' }}
          >
            仓库组：{job.targetLora}
          </span>
        )}
        <span className="forge-micro-badge">{job.id}</span>
        <span className="forge-micro-badge">
          {job.family ? `${job.family} · ` : ''}
          {job.trainMode.toUpperCase()} · r{job.rank} · {job.epochs}e ·{' '}
          {job.megapixels || job.sampleConfig?.megapixels || '1.0'} MP
        </span>
        <span
          className="forge-micro-badge"
          style={{ color: phaseMeta.color, borderColor: `${phaseMeta.color}55` }}
        >
          {phaseMeta.label}
        </span>
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        {onSaveTemplate && (
          <button
            type="button"
            style={{
              height: 30,
              padding: '0 11px',
              borderRadius: 999,
              background: 'rgba(255,255,255,0.08)',
              color: 'rgba(255,255,255,0.9)',
              fontSize: 12,
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
            }}
            title="将当前训练任务参数保存为训练模板"
            onClick={() => onSaveTemplate(job)}
          >
            <MaterialIcon name="save" size={14} />
            <span>存为模板</span>
          </button>
        )}
        <button
          type="button"
          style={{
            height: 30,
            padding: '0 11px',
            borderRadius: 999,
            background: 'rgba(255,255,255,0.08)',
            color: 'rgba(255,255,255,0.9)',
            fontSize: 12,
            display: 'inline-flex',
            alignItems: 'center',
            gap: 4,
          }}
          title="展开任务详情与 Fizgig 训练日志"
          onClick={() => onOpenDetail(job.id)}
        >
          <MaterialIcon name="terminal" size={14} />
          <span>详情</span>
        </button>
        {(job.phase === 'stopped' || job.phase === 'failed') &&
          job.currentEpoch > 0 &&
          job.currentEpoch < job.epochs && (
            <button
              type="button"
              className="train-continue-btn"
              title={`从最新保存的 state 继续完成原定 ${job.epochs} epochs（不增加训练轮数）`}
              onClick={() => onResume(job.id)}
            >
              <MaterialIcon name="play_arrow" size={14} />
              <span>继续完成</span>
            </button>
          )}

        {(job.phase === 'completed' || job.phase === 'stopped') && (() => {
          const origServerId =
            job.serverId ||
            trainServers.find((s) => s.name === job.serverName)?.id ||
            '';
          const selectedServerId =
            continueServerByJob[job.id] ?? origServerId;
          const isCrossMachine = Boolean(
            selectedServerId && origServerId && selectedServerId !== origServerId
          );
          const hasHfState = Boolean(
            job.hfBackup?.repo && hfFiles.some((f) => f.kind === 'state')
          );
          const targetSrv = trainServers.find((s) => s.id === selectedServerId);
          const targetOffline = Boolean(
            isCrossMachine && targetSrv && targetSrv.status !== 'online'
          );
          return (
            <div
              className="train-continue-group"
              title={
                isCrossMachine
                  ? hasHfState
                    ? `跨机续训：从 HF 拉取续训 State 与数据集至 ${targetSrv?.name || selectedServerId} 并续训至 ${
                        job.epochs + (continueExtraByJob[job.id] ?? 10)
                      } epochs`
                    : '跨机续训前请先勾选「续训 State」并上传到 HF'
                  : `从原训练机最新保存的 checkpoint 续训至 ${
                      job.epochs + (continueExtraByJob[job.id] ?? 10)
                    } epochs`
              }
            >
              <span className="train-continue-prefix">+</span>
              <input
                type="number"
                min={1}
                max={100}
                aria-label={`任务 ${job.datasetName} 追加 epochs 数`}
                className="train-continue-input"
                value={continueExtraByJob[job.id] ?? 10}
                onChange={(e) => {
                  const val = Math.max(1, Math.min(100, Number(e.target.value) || 1));
                  onSetContinueExtra(job.id, val);
                }}
              />
              <span className="train-continue-unit">ep</span>
              {trainServers.length > 1 && (
                <FilterSelect
                  className="train-continue-select"
                  ariaLabel={`选择任务 ${job.datasetName} 续训目标训练机`}
                  value={selectedServerId}
                  onChange={(val) => {
                    onSetContinueServer(job.id, val);
                  }}
                  options={trainServers.map((s) => {
                    const isOrig = s.id === origServerId;
                    const suffix = isOrig
                      ? ' (原机)'
                      : s.status === 'online'
                        ? ' (跨机)'
                        : ' (离线)';
                    return { value: s.id, label: `${s.name}${suffix}` };
                  })}
                />
              )}
              <button
                type="button"
                className="train-continue-btn"
                style={
                  isCrossMachine && (!hasHfState || targetOffline)
                    ? { opacity: 0.72 }
                    : undefined
                }
                onClick={() =>
                  onContinue(
                    job.id,
                    continueExtraByJob[job.id] ?? 10,
                    selectedServerId || undefined
                  )
                }
              >
                <MaterialIcon
                  name={isCrossMachine ? 'swap_horiz' : 'fast_forward'}
                  size={14}
                />
                <span>{isCrossMachine ? '跨机续训' : '续训'}</span>
              </button>
            </div>
          );
        })()}

        {(job.phase === 'completed' || job.phase === 'stopped') && (
          <button
            type="button"
            disabled={job.hfBackup?.state === 'running'}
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
              opacity: job.hfBackup?.state === 'running' ? 0.65 : 1,
            }}
            onClick={() => void onUploadToHf(job.id, 'auto')}
          >
            <MaterialIcon name="cloud_upload" size={14} />
            <span>
              {job.hfBackup?.state === 'running'
                ? job.hfBackup.executor === 'modal-cpu'
                  ? 'Modal CPU 上传中…'
                  : '训练机直传中…'
                : job.hfBackup?.state === 'error' || job.hfBackup?.state === 'partial'
                  ? '重新上传 HF'
                  : job.hfBackup?.state === 'done'
                    ? '同步 HF'
                    : '上传到 HF'}
            </span>
          </button>
        )}

        {(job.phase === 'completed' || hasHfLora) && (
          <a
            className="editor-primary-pill"
            style={{ height: 30, fontSize: 12, textDecoration: 'none' }}
            title={
              job.hfBackup?.finalDownloadUrl
                ? job.phase === 'completed'
                  ? '从 Hugging Face 直链下载'
                  : '从 Hugging Face 直链下载最新自动归档的 LoRA'
                : '当前未上传 HF，将从在线训练节点流式下载'
            }
            href={
              job.hfBackup?.finalDownloadUrl &&
              (job.hfBackup.finalDownloadUrl.startsWith('https://') ||
                job.hfBackup.finalDownloadUrl.startsWith('http://'))
                ? job.hfBackup.finalDownloadUrl
                : `/api/training/jobs/${encodeURIComponent(job.id)}/download`
            }
            target="_blank"
            rel="noopener noreferrer"
          >
            <MaterialIcon name="download" size={15} />
            <span>{job.hfBackup?.finalDownloadUrl ? '下载 LoRA (HF)' : '下载 LoRA'}</span>
          </a>
        )}

        {isRunning && (() => {
          const jobSrv = servers.find((s) => s.id === job.serverId);
          const isModalJob =
            jobSrv?.kind === 'modal' ||
            jobSrv?.kind === 'colab' ||
            Boolean(jobSrv?.url?.includes('.modal.run'));
          if (isModalJob) return null;
          const armed = Boolean(job.sampleConfig?.shutdownAfterTrain);
          return (
            <button
              type="button"
              title="训练（及 HF 归档）完成后自动关闭/释放训练算力：Linux 主机通过 SSH 关机，Colab 会话自动停止并释放算力"
              style={{
                height: 30,
                padding: '0 10px',
                borderRadius: 999,
                background: armed ? 'rgba(242,139,130,0.18)' : 'rgba(255,255,255,0.06)',
                border: armed
                  ? '1px solid rgba(242,139,130,0.4)'
                  : '1px solid rgba(255,255,255,0.12)',
                color: armed ? '#f28b82' : 'rgba(255,255,255,0.72)',
                fontSize: 12,
                display: 'inline-flex',
                alignItems: 'center',
                gap: 4,
              }}
              onClick={async () => {
                try {
                  await apiClient.patchTrainingJobShutdown(job.id, !armed);
                } catch (err) {
                  onToast(
                    `设置失败：${err instanceof Error ? err.message : String(err)}`
                  );
                }
              }}
            >
              <MaterialIcon name="power_settings_new" size={14} />
              <span>{armed ? '已设完训关机' : '结束后关机'}</span>
            </button>
          );
        })()}

        {isRunning && (
          <button
            type="button"
            title="调用 Fizgig 暂停：在当前 epoch 结束时保存 state 并暂停，之后可「继续完成」"
            style={{
              height: 30,
              padding: '0 12px',
              borderRadius: 999,
              background: 'rgba(253,214,99,0.16)',
              color: '#fdd663',
              fontSize: 12,
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
            }}
            onClick={() => onPause(job.id)}
          >
            <MaterialIcon name="pause" size={14} />
            <span>暂停</span>
          </button>
        )}

        {isRunning && (
          <button
            type="button"
            style={{
              height: 30,
              padding: '0 12px',
              borderRadius: 999,
              background: 'rgba(242,139,130,0.16)',
              color: '#f28b82',
              fontSize: 12,
            }}
            onClick={() => onStop(job.id)}
          >
            停止
          </button>
        )}

        {(job.phase === 'stopped' || job.phase === 'failed' || job.phase === 'blocked') && (
          <button
            type="button"
            style={{
              height: 30,
              padding: '0 12px',
              borderRadius: 999,
              background: 'rgba(255,255,255,0.1)',
              fontSize: 12,
            }}
            onClick={() => onRetry(job.id)}
          >
            重试
          </button>
        )}

        <button
          type="button"
          className="mini-icon-btn"
          title="删除任务（在线时同步停止并清理 Fizgig 远端任务）"
          onClick={() => onDelete(job.id)}
        >
          <MaterialIcon name="delete" size={16} />
        </button>
      </div>
    </div>

    {/* Progress Bar / Telemetry / Timestamps / Resource Stats / Error */}
    <TrainingJobTelemetryPanel
      job={job}
      pct={pct}
      isRunning={isRunning}
      startMs={startMs}
      durationText={durationText}
    />

    {/* Hugging Face Training-side Backup Status & Direct Links */}
    <TrainingHfBackupPanel
      job={job}
      hasHfLora={hasHfLora}
      selectedLoraFileByJob={selectedLoraFileByJob}
      setSelectedLoraFileByJob={setSelectedLoraFileByJob}
      onCopyCommand={onCopyCommand}
    />

    {/* Sample Test Set Summary + Live Epoch Sample Previews */}
    <TrainingSamplePreview
      job={job}
      onOpenSample={(idx) =>
        onOpenSampleCompare({
          title: job.loraName || job.datasetName,
          samples: job.samples,
          index: idx,
          refs: job.sampleConfig?.refs,
          compareBase: 'ref',
        })
      }
    />
    </div>
          );
};
