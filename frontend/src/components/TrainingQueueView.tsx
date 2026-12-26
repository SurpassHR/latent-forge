import React, { useEffect, useMemo, useState } from 'react';
import { apiClient } from '../services/apiClient';
import type {
  ColabServerConfig,
  FizgigServerConfig,
  HfBackupConfig,
  RemoteTrainingHistoryRun,
  RemoteTrainingRun,
  ServerInstance,
  TrainingJob,
} from '../types/flow';
import { MaterialIcon } from './MaterialIcon';
import { TrainingJobDetailModal } from './TrainingJobDetailModal';
import { useTrainingJobMap } from '../hooks/useTrainingJobMap';
import { PHASE_LABELS, isJobRunningPhase } from './training/phaseLabels';
import {
  formatFullTimestamp,
  formatRunDuration,
  formatTimestamp,
  type SampleCompareContext,
} from './training/trainingFormatters';
import { TrainingHfConfigPanel, type HfBackupDraft } from './training/TrainingHfConfigPanel';
import { TrainingJobCard } from './training/TrainingJobCard';
import { TrainingRemoteHistory } from './training/TrainingRemoteHistory';
import { TrainingRemoteRuns } from './training/TrainingRemoteRuns';
import { TrainingSampleCompareModal } from './training/TrainingSampleCompareModal';
import { SaveTrainingTemplateModal } from './training/SaveTrainingTemplateModal';

interface TrainingQueueViewProps {
  jobs: TrainingJob[];
  /** Workspace currently in view; used to label jobs from other domains. */
  viewedWorkspaceId?: string | null;
  servers?: ServerInstance[];
  remoteActiveRuns: RemoteTrainingRun[];
  remoteHistoryRuns: RemoteTrainingHistoryRun[];
  remoteLoading: boolean;
  onRefreshRemoteRuns: (
    includeHistory?: boolean,
    silent?: boolean,
    force?: boolean,
    manual?: boolean
  ) => Promise<void>;
  onStopRemoteRun: (serverId: string, releaseColab?: boolean) => Promise<void>;
  onDeleteRemoteRun: (serverId: string, runId: string) => Promise<void>;
  onUploadToHf: (
    jobId: string,
    executor?: 'auto' | 'modal-cpu' | 'fizgig-host',
    targetLora?: string
  ) => Promise<void>;
  onContinue: (jobId: string, extraEpochs: number, serverId?: string) => void;
  onResume: (jobId: string) => void;
  onPause: (jobId: string) => void;
  onStop: (jobId: string, releaseColab?: boolean) => void | Promise<void>;
  onRetry: (jobId: string) => void;
  onDelete: (jobId: string) => void;
  onOpenPushNew: () => void;
  onOpenServers: () => void;
  onToast: (msg: string) => void;
}

export const TrainingQueueView: React.FC<TrainingQueueViewProps> = ({
  jobs,
  viewedWorkspaceId = null,
  servers = [],
  remoteActiveRuns,
  remoteHistoryRuns,
  remoteLoading,
  onRefreshRemoteRuns,
  onStopRemoteRun,
  onDeleteRemoteRun,
  onUploadToHf,
  onContinue,
  onResume,
  onPause,
  onStop,
  onRetry,
  onDelete,
  onOpenPushNew,
  onOpenServers,
  onToast,
}) => {
  const [sampleCompare, setSampleCompare] = useState<SampleCompareContext | null>(null);
  const [detailJobId, setDetailJobId] = useState<string | null>(null);
  const [templateJob, setTemplateJob] = useState<TrainingJob | null>(null);
  type StopColabPrompt =
    | { kind: 'job'; jobId: string; label: string; serverName: string }
    | { kind: 'remote'; serverId: string; label: string; serverName: string };
  const [stopColabPrompt, setStopColabPrompt] = useState<StopColabPrompt | null>(null);
  const [stopColabBusy, setStopColabBusy] = useState(false);
  const { map: continueExtraByJob, setEntry: setContinueExtraByJob } = useTrainingJobMap<number>();
  const { map: continueServerByJob, setEntry: setContinueServerByJob } = useTrainingJobMap<string>();
  const trainServers = useMemo(
    () =>
      servers.filter(
        (s) =>
          s.kind === 'modal' ||
          s.kind === 'fizgig' ||
          (s.kind === 'colab' && Boolean((s.config as Partial<ColabServerConfig> | undefined)?.fizgig_enabled))
      ),
    [servers]
  );
  const selfHostedFizgigServers = useMemo(
    () =>
      servers.filter(
        (s) =>
          s.kind === 'fizgig' &&
          !(s.url || '').toLowerCase().includes('.modal.run')
      ),
    [servers]
  );
  const [syncHostServerId, setSyncHostServerId] = useState<string>('');
  const [hfTokenSyncing, setHfTokenSyncing] = useState(false);
  const [historyExpanded, setHistoryExpanded] = useState(false);
  const { map: groupExpanded, setMap: setGroupExpanded } = useTrainingJobMap<boolean>();
  const { map: selectedLoraFileByJob, setMap: setSelectedLoraFileByJob } =
    useTrainingJobMap<string>();
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const [stoppingServerId, setStoppingServerId] = useState<string | null>(null);
  const [deletingRemoteKey, setDeletingRemoteKey] = useState<string | null>(null);
  const [hfConfigOpen, setHfConfigOpen] = useState(false);
  const [hfConfig, setHfConfig] = useState<HfBackupConfig | null>(null);
  const [hfDraft, setHfDraft] = useState<HfBackupDraft | null>(null);
  const [hfTokenInput, setHfTokenInput] = useState('');
  const [hfSaving, setHfSaving] = useState(false);

  const visibleRemoteRuns = remoteActiveRuns;
  const hasActiveRun = useMemo(
    () => visibleRemoteRuns.length > 0 || jobs.some((j) => isJobRunningPhase(j.phase)),
    [visibleRemoteRuns.length, jobs]
  );

  useEffect(() => {
    if (!hasActiveRun) return;
    setNowMs(Date.now());
    const timer = window.setInterval(() => {
      setNowMs(Date.now());
    }, 1000);
    return () => window.clearInterval(timer);
  }, [hasActiveRun]);

  const datasetGroups = useMemo(() => {
    const map = new Map<string, TrainingJob[]>();
    for (const job of jobs) {
      const key = (job.datasetId || '').trim() || (job.datasetName || '').trim() || job.id;
      const list = map.get(key);
      if (list) list.push(job);
      else map.set(key, [job]);
    }
    return Array.from(map.entries()).map(([key, groupJobs]) => {
      let activeCount = 0;
      let completedCount = 0;
      let blockedCount = 0;
      let stoppedOrFailedCount = 0;
      let latestTimeMs = 0;
      for (const j of groupJobs) {
        if (isJobRunningPhase(j.phase) || j.phase === 'queued') {
          activeCount += 1;
        } else if (j.phase === 'completed') {
          completedCount += 1;
        } else if (j.phase === 'blocked') {
          blockedCount += 1;
        } else if (j.phase === 'stopped' || j.phase === 'failed') {
          stoppedOrFailedCount += 1;
        }
        const t = j.startedAt || j.createdAt || 0;
        if (t > latestTimeMs) latestTimeMs = t;
      }
      const newest = groupJobs[0];
      const latestRunning = newest ? isJobRunningPhase(newest.phase) : false;
      const latestDuration = newest
        ? formatRunDuration(
            latestRunning ? newest.startedAt || newest.createdAt : newest.startedAt,
            latestRunning ? null : newest.endedAt,
            nowMs
          )
        : '—';
      return {
        key,
        datasetId: newest?.datasetId || '',
        datasetName: newest?.datasetName || key,
        jobs: groupJobs,
        activeCount,
        completedCount,
        blockedCount,
        stoppedOrFailedCount,
        latestTimeMs,
        latestDuration,
      };
    });
  }, [jobs, nowMs]);

  useEffect(() => {
    if (!hfConfigOpen || hfConfig) return;
    apiClient
      .getHfBackupConfig()
      .then((cfg) => {
        setHfConfig(cfg);
        setHfDraft({
          enabled: cfg.enabled,
          repo: cfg.repo,
          path: cfg.path,
          private: cfg.private,
          modal_secret_name: cfg.modal_secret_name || '',
          include: {
            loras: cfg.include.loras ?? true,
            samples: cfg.include.samples ?? true,
            states: cfg.include.states ?? false,
            dataset: cfg.include.dataset ?? true,
          },
          delete_after_upload: cfg.delete_after_upload,
        });
      })
      .catch((err) => {
        onToast(`读取 HF 归档配置失败：${err instanceof Error ? err.message : String(err)}`);
      });
  }, [hfConfigOpen, hfConfig, onToast]);

  const handleSaveHfConfig = async () => {
    if (!hfDraft) return;
    setHfSaving(true);
    try {
      const saved = await apiClient.updateHfBackupConfig({
        ...hfDraft,
        ...(hfTokenInput.trim() ? { token: hfTokenInput.trim() } : {}),
      });
      setHfConfig(saved);
      setHfTokenInput('');
      setHfDraft({
        enabled: saved.enabled,
        repo: saved.repo,
        path: saved.path,
        private: saved.private,
        modal_secret_name: saved.modal_secret_name || '',
        include: {
          loras: saved.include.loras ?? true,
          samples: saved.include.samples ?? true,
          states: saved.include.states ?? false,
          dataset: saved.include.dataset ?? true,
        },
        delete_after_upload: saved.delete_after_upload,
      });
      onToast('已保存 HF 归档配置');
    } catch (err) {
      onToast(`保存 HF 归档配置失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setHfSaving(false);
    }
  };

  const handleClearHfToken = async () => {
    setHfSaving(true);
    try {
      const saved = await apiClient.updateHfBackupConfig({ clearToken: true });
      setHfConfig(saved);
      setHfTokenInput('');
      onToast('已清除 Studio 本机保存的 HF Token');
    } catch (err) {
      onToast(`清除 HF Token 失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setHfSaving(false);
    }
  };

  const handleSyncHfTokenToHost = async () => {
    const targetId = syncHostServerId || selfHostedFizgigServers[0]?.id || '';
    if (!targetId && selfHostedFizgigServers.length === 0) {
      onToast('未找到自建 Fizgig 训练机，请先在「算力节点」配置');
      return;
    }
    setHfTokenSyncing(true);
    try {
      if (hfTokenInput.trim() && hfDraft) {
        const saved = await apiClient.updateHfBackupConfig({
          ...hfDraft,
          token: hfTokenInput.trim(),
        });
        setHfConfig(saved);
        setHfTokenInput('');
      }
      const res = await apiClient.syncHfTokenToHost(targetId || undefined);
      setHfConfig((prev) => (prev ? { ...prev, tokenSync: res } : prev));
      onToast(`已将 HF Token 同步至 ${res.serverName || res.host}（权限 ${res.mode || '600'}）`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      onToast(`同步 HF Token 失败：${msg}`);
      try {
        const refreshed = await apiClient.getHfBackupConfig();
        setHfConfig(refreshed);
      } catch {
        // ignore refresh error
      }
    } finally {
      setHfTokenSyncing(false);
    }
  };

  useEffect(() => {
    if (!hasActiveRun) return;
    void onRefreshRemoteRuns(true, true, false, false);
  }, [hasActiveRun, onRefreshRemoteRuns]);

  useEffect(() => {
    if (visibleRemoteRuns.length === 0) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      void onRefreshRemoteRuns(false, true, true, false);
    }, 8000);
    return () => window.clearInterval(timer);
  }, [visibleRemoteRuns.length, onRefreshRemoteRuns]);

  const isColabTrainingServer = (server?: ServerInstance): boolean => {
    if (!server) return false;
    if (server.runtime?.colabServerId) return true;
    if (server.kind === 'colab') return true;
    if (server.kind === 'fizgig') {
      const cfg = server.config as Partial<FizgigServerConfig> | undefined;
      return Boolean(cfg?.colab_fizgig?.colab_server_id);
    }
    return false;
  };

  const handleCopyCommand = async (cmd: string, label: string) => {
    try {
      let finalCmd = cmd;
      let missingToken = false;
      if (cmd.includes('$HF_TOKEN')) {
        try {
          const res = await apiClient.getHfDownloadToken();
          if (res?.token) {
            finalCmd = cmd.replace(/\$HF_TOKEN/g, res.token);
          } else {
            missingToken = true;
          }
        } catch {
          missingToken = true;
        }
      }
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(finalCmd);
      } else {
        const ta = document.createElement('textarea');
        ta.value = finalCmd;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
      }
      onToast(
        missingToken
          ? `已复制 ${label} 下载命令（未检测到本地 HF Token，保留 $HF_TOKEN 占位符）`
          : `已复制 ${label} 下载命令`
      );
    } catch {
      onToast(`复制 ${label} 命令失败，请检查剪贴板权限`);
    }
  };

  const handleStopRemoteRun = async (run: RemoteTrainingRun) => {
    const runServer = servers.find((s) => s.id === run.serverId) ||
      servers.find((s) => s.name === run.serverName);
    if (isColabTrainingServer(runServer)) {
      setStopColabPrompt({
        kind: 'remote',
        serverId: run.serverId,
        label: run.loraName || run.serverName || run.id,
        serverName: runServer?.name || run.serverName || 'Colab',
      });
      return;
    }
    setStoppingServerId(run.serverId);
    try {
      await onStopRemoteRun(run.serverId);
    } finally {
      setStoppingServerId(null);
    }
  };

  const handleStopJobRequest = (jobId: string) => {
    const job = jobs.find((item) => item.id === jobId);
    const jobServer = job
      ? servers.find((s) => s.id === job.serverId) ||
        servers.find((s) => s.name === job.serverName)
      : undefined;
    if (job && isColabTrainingServer(jobServer)) {
      setStopColabPrompt({
        kind: 'job',
        jobId,
        label: job.loraName || job.datasetName || job.id,
        serverName: jobServer?.name || job.serverName || 'Colab',
      });
      return;
    }
    void onStop(jobId);
  };

  const executeStopColab = async (releaseColab: boolean) => {
    const target = stopColabPrompt;
    if (!target || stopColabBusy) return;
    setStopColabBusy(true);
    try {
      if (target.kind === 'job') {
        await onStop(target.jobId, releaseColab);
      } else {
        setStoppingServerId(target.serverId);
        try {
          await onStopRemoteRun(target.serverId, releaseColab);
        } finally {
          setStoppingServerId(null);
        }
      }
      setStopColabPrompt(null);
    } finally {
      setStopColabBusy(false);
    }
  };

  const handleDeleteRemoteRun = async (item: RemoteTrainingHistoryRun) => {
    if (!window.confirm(`确定要从 ${item.serverName} 删除远端记录“${item.loraName}”及其 checkpoint 吗？`)) {
      return;
    }
    const key = `${item.serverId}:${item.id}`;
    setDeletingRemoteKey(key);
    try {
      await onDeleteRemoteRun(item.serverId, item.id);
    } finally {
      setDeletingRemoteKey(null);
    }
  };

  return (
    <div className="workspace-scroll" style={{ paddingBottom: 100 }}>
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
          marginBottom: 18,
          flexWrap: 'wrap',
        }}
      >
        <div>
          <h2 style={{ margin: 0, fontFamily: 'var(--font-display)', fontSize: 20, fontWeight: 500 }}>
            训练队列 · Fizgig / Modal
          </h2>
          <div style={{ fontSize: 12.5, color: 'rgba(255,255,255,0.58)', marginTop: 4 }}>
            支持实时 epoch 采样预览、checkpoint 续训、训练端直传 HF 与自动释放 GPU
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <button
            type="button"
            disabled={remoteLoading}
            style={{
              height: 34,
              padding: '0 14px',
              borderRadius: 999,
              background: 'rgba(255,255,255,0.08)',
              fontSize: 12.5,
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              opacity: remoteLoading ? 0.65 : 1,
            }}
            title="手动同步远端状态（空闲时不会自动轮询 Modal 端口，以便容器自动缩容）"
            onClick={() => void onRefreshRemoteRuns(true, false, true, true)}
          >
            <MaterialIcon name="sync" size={16} />
            <span>{remoteLoading ? '同步中…' : '同步远端'}</span>
          </button>
          <button
            type="button"
            style={{
              height: 34,
              padding: '0 14px',
              borderRadius: 999,
              background: hfConfigOpen ? 'rgba(168,199,250,0.2)' : 'rgba(255,255,255,0.08)',
              color: hfConfigOpen ? '#a8c7fa' : undefined,
              fontSize: 12.5,
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
            }}
            onClick={() => setHfConfigOpen((v) => !v)}
          >
            <MaterialIcon name="cloud_upload" size={16} />
            <span>HF 归档配置</span>
          </button>
          <button
            type="button"
            style={{
              height: 34,
              padding: '0 14px',
              borderRadius: 999,
              background: 'rgba(255,255,255,0.08)',
              fontSize: 12.5,
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
            }}
            onClick={onOpenServers}
          >
            <MaterialIcon name="dns" size={16} />
            <span>管理训练服务器</span>
          </button>
          <button type="button" className="editor-primary-pill" onClick={onOpenPushNew}>
            <MaterialIcon name="rocket_launch" size={16} />
            <span>推送新训练</span>
          </button>
        </div>
      </div>
      {hfConfigOpen && (
        <TrainingHfConfigPanel
          hfConfig={hfConfig}
          hfDraft={hfDraft}
          setHfDraft={setHfDraft}
          hfTokenInput={hfTokenInput}
          setHfTokenInput={setHfTokenInput}
          syncHostServerId={syncHostServerId}
          setSyncHostServerId={setSyncHostServerId}
          selfHostedFizgigServers={selfHostedFizgigServers}
          hfTokenSyncing={hfTokenSyncing}
          hfSaving={hfSaving}
          onSave={handleSaveHfConfig}
          onClearToken={handleClearHfToken}
          onSyncToken={handleSyncHfTokenToHost}
        />
      )}

      <TrainingRemoteRuns
        visibleRemoteRuns={visibleRemoteRuns}
        stoppingServerId={stoppingServerId}
        nowMs={nowMs}
        onStopRemoteRun={handleStopRemoteRun}
        onOpenSampleCompare={setSampleCompare}
      />

      {jobs.length === 0 && visibleRemoteRuns.length === 0 ? (
        <div
          style={{
            padding: '70px 20px',
            textAlign: 'center',
            color: 'rgba(255,255,255,0.52)',
            fontSize: 14,
          }}
        >
          暂无训练任务。你可以在左侧集合右键选择「推送训练」，或点击右上角「推送新训练」。
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {datasetGroups.map((group) => {
            const expanded =
              groupExpanded[group.key] ?? group.activeCount > 0;
            const summaryParts: string[] = [];
            if (group.activeCount > 0) summaryParts.push(`进行中 ${group.activeCount}`);
            if (group.completedCount > 0) summaryParts.push(`已完成 ${group.completedCount}`);
            if (group.blockedCount > 0) summaryParts.push(`被拦截 ${group.blockedCount}`);
            if (group.stoppedOrFailedCount > 0) {
              summaryParts.push(`已停止/失败 ${group.stoppedOrFailedCount}`);
            }

            return (
              <section key={group.key} className="train-dataset-group">
                <button
                  type="button"
                  className="train-dataset-group-head"
                  aria-expanded={expanded}
                  onClick={() =>
                    setGroupExpanded((prev) => ({ ...prev, [group.key]: !expanded }))
                  }
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <MaterialIcon name={expanded ? 'expand_less' : 'expand_more'} size={18} />
                    <MaterialIcon name="folder" size={16} />
                    <span
                      className="train-dataset-group-title"
                      title={group.datasetId ? `数据集 ID：${group.datasetId}` : undefined}
                    >
                      {group.datasetName}
                    </span>
                    <span className="forge-micro-badge">{group.jobs.length} 个任务</span>
                    {summaryParts.length > 0 && (
                      <span
                        className="forge-micro-badge"
                        style={
                          group.activeCount > 0
                            ? { color: '#34d399', borderColor: 'rgba(52,211,153,0.4)' }
                            : undefined
                        }
                      >
                        {summaryParts.join(' · ')}
                      </span>
                    )}
                  </div>
                  <div className="train-dataset-group-meta">
                    <span title={formatFullTimestamp(group.latestTimeMs)}>
                      最近：{formatTimestamp(group.latestTimeMs)}
                    </span>
                    {group.latestDuration !== '—' && <span>时长：{group.latestDuration}</span>}
                    <span>{expanded ? '收起' : '展开'}</span>
                  </div>
                </button>

                {expanded && (
                  <div className="train-dataset-group-body">
                    {group.jobs.map((job) => (
                      <TrainingJobCard
                        key={job.id}
                        job={job}
                        viewedWorkspaceId={viewedWorkspaceId}
                        servers={servers}
                        trainServers={trainServers}
                        continueExtraByJob={continueExtraByJob}
                        continueServerByJob={continueServerByJob}
                        selectedLoraFileByJob={selectedLoraFileByJob}
                        setSelectedLoraFileByJob={setSelectedLoraFileByJob}
                        nowMs={nowMs}
                        onContinue={onContinue}
                        onResume={onResume}
                        onUploadToHf={onUploadToHf}
                        onPause={onPause}
                        onStop={handleStopJobRequest}
                        onRetry={onRetry}
                        onDelete={onDelete}
                        onOpenDetail={setDetailJobId}
                        onSaveTemplate={setTemplateJob}
                        onOpenSampleCompare={setSampleCompare}
                        onSetContinueExtra={setContinueExtraByJob}
                        onSetContinueServer={setContinueServerByJob}
                        onCopyCommand={handleCopyCommand}
                        onToast={onToast}
                      />
                    ))}
                  </div>
                )}
              </section>
            );
          })}
        </div>
      )}

      <TrainingRemoteHistory
        remoteHistoryRuns={remoteHistoryRuns}
        historyExpanded={historyExpanded}
        setHistoryExpanded={setHistoryExpanded}
        deletingRemoteKey={deletingRemoteKey}
        onDeleteRemoteRun={handleDeleteRemoteRun}
      />

      <TrainingSampleCompareModal
        sampleCompare={sampleCompare}
        setSampleCompare={setSampleCompare}
        onToast={onToast}
      />

      {(() => {
        const detailJob = detailJobId ? jobs.find((j) => j.id === detailJobId) || null : null;
        if (!detailJob) return null;
        const baseMeta = PHASE_LABELS[detailJob.phase] || { label: detailJob.phase, color: '#c4c7c5' };
        const phaseMeta =
          detailJob.phase === 'completed'
            ? detailJob.hfBackup?.state === 'done'
              ? { label: '已完成 · 已归档 HF', color: '#34d399' }
              : detailJob.hfBackup?.state === 'running'
                ? { label: '已完成 · HF 上传中…', color: '#a8c7fa' }
                : detailJob.hfBackup?.state === 'error' || detailJob.hfBackup?.state === 'partial'
                  ? { label: '已完成 · HF 归档异常', color: '#f28b82' }
                  : { label: '已完成 · 仅在训练端', color: '#fdd663' }
            : baseMeta;
        return (
          <TrainingJobDetailModal
            job={detailJob}
            phaseLabel={phaseMeta.label}
            phaseColor={phaseMeta.color}
            nowMs={nowMs}
            onClose={() => setDetailJobId(null)}
            disableEscape={Boolean(sampleCompare)}
            onPause={onPause}
            onStop={handleStopJobRequest}
            onRetry={onRetry}
            onSaveTemplate={(job) => {
              setDetailJobId(null);
              setTemplateJob(job);
            }}
            onOpenSample={(sampleIndex) =>
              setSampleCompare({
                title: detailJob.loraName || detailJob.datasetName,
                samples: detailJob.samples,
                index: sampleIndex,
                refs: detailJob.sampleConfig?.refs,
                compareBase: 'ref',
              })
            }
            onToast={onToast}
          />
        );
      })()}

      <SaveTrainingTemplateModal
        job={templateJob}
        onClose={() => setTemplateJob(null)}
        onSaved={(template) => {
          setTemplateJob(null);
          onToast(`已存为训练模板「${template.name}」，可在「训练模板」查看`);
        }}
        onToast={onToast}
      />

      {stopColabPrompt && (
        <div
          className="flow-modal-backdrop flow-modal-backdrop--stacked"
          onClick={() => {
            if (!stopColabBusy) setStopColabPrompt(null);
          }}
        >
          <div
            className="flow-modal-card stop-colab-confirm-modal"
            role="alertdialog"
            aria-modal="true"
            aria-label="停止 Colab 训练任务"
            onClick={(e) => e.stopPropagation()}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <MaterialIcon name="power_settings_new" size={20} style={{ color: '#fdd663' }} />
              <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
                停止 Colab 训练任务
              </span>
              <span className="forge-micro-badge" style={{ marginLeft: 'auto' }}>
                {stopColabPrompt.serverName}
              </span>
            </div>
            <p style={{ margin: 0, fontSize: 13, lineHeight: 1.6, color: 'rgba(255,255,255,0.78)' }}>
              即将停止任务「{stopColabPrompt.label}」。是否同时释放该 Colab 会话资源？
            </p>
            <div className="stop-colab-choice-hint">
              <div>
                <strong>停止并释放 Colab</strong>：立即停止训练并释放 Colab 算力。
              </div>
              <div>
                <strong>仅停止训练，保留 Colab</strong>：保留当前 Colab 会话；空闲自动停止与训练结束后的自动释放都会被拦截，直到你在节点卡片手动点击「停止释放」。
              </div>
            </div>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="server-config-btn"
                onClick={() => setStopColabPrompt(null)}
                disabled={stopColabBusy}
              >
                取消
              </button>
              <button
                type="button"
                className="server-config-btn"
                onClick={() => void executeStopColab(false)}
                disabled={stopColabBusy}
              >
                <MaterialIcon name="keep" size={14} />
                <span>仅停止训练，保留 Colab</span>
              </button>
              <button
                type="button"
                className="template-danger-btn"
                onClick={() => void executeStopColab(true)}
                disabled={stopColabBusy}
              >
                <MaterialIcon name="power_settings_new" size={14} />
                <span>停止并释放 Colab</span>
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
