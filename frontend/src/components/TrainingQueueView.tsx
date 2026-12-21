import React, { useEffect, useMemo, useState } from 'react';
import { apiClient } from '../services/apiClient';
import type {
  ColabServerConfig,
  HfBackupConfig,
  HfBackupFile,
  MediaAsset,
  RemoteTrainingHistoryRun,
  RemoteTrainingRun,
  ServerInstance,
  TrainingJob,
  TrainingSample,
  TrainingSampleRefItem,
} from '../types/flow';
import { MaterialIcon } from './MaterialIcon';
import { FilterSelect } from './FilterSelect';
import { PairCompareModal } from './PairCompareModal';
import {
  formatEpochRemainingSteps,
  formatTrainingSpeed,
  ResourceStatsBar,
  TrainingJobDetailModal,
} from './TrainingJobDetailModal';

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
  onStopRemoteRun: (serverId: string) => Promise<void>;
  onDeleteRemoteRun: (serverId: string, runId: string) => Promise<void>;
  onUploadToHf: (
    jobId: string,
    executor?: 'auto' | 'modal-cpu' | 'fizgig-host',
    targetLora?: string
  ) => Promise<void>;
  onApproveTest: (jobId: string) => void;
  onContinue: (jobId: string, extraEpochs: number, serverId?: string) => void;
  onStop: (jobId: string) => void;
  onRetry: (jobId: string) => void;
  onDelete: (jobId: string) => void;
  onOpenPushNew: () => void;
  onOpenServers: () => void;
  onToast: (msg: string) => void;
}

const PHASE_LABELS: Record<TrainingJob['phase'], { label: string; color: string }> = {
  queued: { label: '排队中', color: '#c4c7c5' },
  modal_starting: { label: 'Modal GPU 冷启动中…', color: '#fdd663' },
  uploading: { label: '上传数据集/测试集中…', color: '#a8c7fa' },
  testing: { label: '0.25 MP 测试训练中', color: '#a8c7fa' },
  awaiting_approval: { label: '等待人工确认样例', color: '#fdd663' },
  training: { label: '正式高分训练中', color: '#34d399' },
  completed: { label: '已完成', color: '#34d399' },
  stopped: { label: '已停止', color: '#f28b82' },
  blocked: { label: '配置被拦截', color: '#fdd663' },
  failed: { label: '执行失败', color: '#f28b82' },
};

function isJobRunningPhase(phase: TrainingJob['phase']): boolean {
  return (
    phase === 'modal_starting' ||
    phase === 'uploading' ||
    phase === 'testing' ||
    phase === 'training'
  );
}

function formatTimestamp(ms?: number | null): string {
  if (!ms || ms <= 0) return '—';
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return '—';
  const pad = (n: number) => String(n).padStart(2, '0');
  const nowYear = new Date().getFullYear();
  const datePart =
    d.getFullYear() === nowYear
      ? `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
      : `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  return `${datePart} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function formatFullTimestamp(ms?: number | null): string | undefined {
  if (!ms || ms <= 0) return undefined;
  const d = new Date(ms);
  return Number.isNaN(d.getTime()) ? undefined : d.toLocaleString();
}

function formatRunDuration(
  startMs?: number | null,
  endMs?: number | null,
  nowMs?: number
): string {
  if (!startMs || startMs <= 0) return '—';
  const effectiveEnd = endMs && endMs > 0 ? endMs : nowMs ?? Date.now();
  const sec = Math.max(0, Math.round((effectiveEnd - startMs) / 1000));
  if (sec < 60) return `${sec}s`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m ${sec % 60}s`;
  const hours = Math.floor(sec / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  return `${hours}h ${String(mins).padStart(2, '0')}m`;
}

function formatSecondsDuration(rawSec: number): string {
  const sec = Math.round(rawSec || 0);
  if (sec <= 0) return '计算中…';
  if (sec < 60) return `${sec}s`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m ${sec % 60}s`;
  const hours = Math.floor(sec / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  return `${hours}h ${mins}m`;
}

function formatJobEta(job: TrainingJob): string {
  const sec = Math.round(job.etaSec || 0);
  if (sec > 0) {
    return formatSecondsDuration(sec);
  }
  switch (job.phase) {
    case 'completed':
      return '已完成';
    case 'awaiting_approval':
      return '待确认';
    case 'stopped':
      return '已停止';
    case 'failed':
      return '已失败';
    case 'blocked':
      return '已拦截';
    case 'queued':
      return '排队中';
    case 'modal_starting':
      return '启动中…';
    case 'uploading':
      return '上传中…';
    case 'testing':
    case 'training':
      return '计算中…';
    default:
      return '—';
  }
}

interface SampleCompareContext {
  title: string;
  samples: TrainingSample[];
  index: number;
  refs?: TrainingSampleRefItem[];
  compareBase: 'ref' | 'epoch0';
}

function toVirtualMediaAsset(id: string, title: string, url: string): MediaAsset {
  return {
    id,
    title,
    kind: 'image',
    origin: 'generated',
    aspectRatio: '1:1',
    numericRatio: 1,
    thumbnailUrl: url,
    favorite: false,
    collectionId: null,
    dateGroup: '今天',
    createdAt: 0,
    trashed: false,
  };
}

function toFullRefMediaUrl(url: string): string {
  const idx = url.indexOf('/thumb');
  if (idx >= 0 && url.startsWith('/media/')) {
    return `${url.slice(0, idx)}${url.slice(idx + '/thumb'.length)}`;
  }
  return url;
}

/**
 * HF backup file list, tolerant of legacy payloads.
 *
 * Restored legacy queue rows stored ``files`` as a COUNT next to a ``paths``
 * list. ``20 || []`` is truthy, so the old ``files || []`` fallback let a bare
 * number through and ``.some()``/``.filter()`` crashed the whole queue view.
 */
function hfBackupFiles(job: TrainingJob): HfBackupFile[] {
  const files = job.hfBackup?.files;
  return Array.isArray(files) ? files : [];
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
  onApproveTest,
  onContinue,
  onStop,
  onRetry,
  onDelete,
  onOpenPushNew,
  onOpenServers,
  onToast,
}) => {
  const [sampleCompare, setSampleCompare] = useState<SampleCompareContext | null>(null);
  const [detailJobId, setDetailJobId] = useState<string | null>(null);
  const [continueExtraByJob, setContinueExtraByJob] = useState<Record<string, number>>({});
  const [continueServerByJob, setContinueServerByJob] = useState<Record<string, string>>({});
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
  const [groupExpanded, setGroupExpanded] = useState<Record<string, boolean>>({});
  const [selectedLoraFileByJob, setSelectedLoraFileByJob] = useState<Record<string, string>>({});
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const [stoppingServerId, setStoppingServerId] = useState<string | null>(null);
  const [deletingRemoteKey, setDeletingRemoteKey] = useState<string | null>(null);
  const [hfConfigOpen, setHfConfigOpen] = useState(false);
  const [hfConfig, setHfConfig] = useState<HfBackupConfig | null>(null);
  const [hfDraft, setHfDraft] = useState<{
    enabled: boolean;
    repo: string;
    path: string;
    private: boolean;
    modal_secret_name: string;
    include: { loras: boolean; samples: boolean; states: boolean; dataset: boolean };
    delete_after_upload: boolean;
  } | null>(null);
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
        if (isJobRunningPhase(j.phase) || j.phase === 'awaiting_approval' || j.phase === 'queued') {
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
    setStoppingServerId(run.serverId);
    try {
      await onStopRemoteRun(run.serverId);
    } finally {
      setStoppingServerId(null);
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
        <div className="train-hf-config-panel">
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 10,
              flexWrap: 'wrap',
              marginBottom: 10,
            }}
          >
            <div>
              <div style={{ fontSize: 13.5, fontWeight: 600 }}>
                Hugging Face 自动归档配置（训练端直传）
              </div>
              <div style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.56)', marginTop: 2 }}>
                由 Modal CPU 容器（不占 GPU、离线可传）或训练机 Fizgig 进程直接上传，权重不经 Studio 中转
                {hfConfig?.tokenSync?.syncedAt && (
                  <span
                    style={{
                      marginLeft: 8,
                      color: hfConfig.tokenSync.ok ? '#34d399' : '#f28b82',
                    }}
                  >
                    · 上次同步 Token：{hfConfig.tokenSync.serverName || hfConfig.tokenSync.host} ·{' '}
                    {formatTimestamp(hfConfig.tokenSync.syncedAt)}
                    {hfConfig.tokenSync.ok ? '（成功）' : '（失败）'}
                  </span>
                )}
              </div>
            </div>
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              {selfHostedFizgigServers.length > 1 && (
                <FilterSelect
                  className="hf-token-sync"
                  ariaLabel="选择要同步 HF Token 的自建训练机"
                  value={syncHostServerId || selfHostedFizgigServers[0]?.id || ''}
                  onChange={(val) => setSyncHostServerId(val)}
                  options={selfHostedFizgigServers.map((s) => ({
                    value: s.id,
                    label: `${s.name} (${s.status === 'online' ? '在线' : '离线'})`,
                  }))}
                />
              )}
              {selfHostedFizgigServers.length > 0 && (
                <button
                  type="button"
                  className="pairing-btn"
                  style={{ height: 30, fontSize: 12 }}
                  disabled={hfTokenSyncing || hfSaving || (!hfConfig?.tokenSet && !hfTokenInput.trim())}
                  title={
                    hfConfig?.tokenSync?.syncedAt
                      ? `上次同步：${hfConfig.tokenSync.serverName || hfConfig.tokenSync.host} · ${formatFullTimestamp(hfConfig.tokenSync.syncedAt)}${hfConfig.tokenSync.ok ? '（成功）' : `（失败：${hfConfig.tokenSync.error || ''}）`}`
                      : '通过 SSH 管道将 Studio 的 HF Token 同步至自建机 ~/.huggingface/token (0600)'
                  }
                  onClick={() => void handleSyncHfTokenToHost()}
                >
                  <MaterialIcon name="sync" size={14} />
                  <span>
                    {hfTokenSyncing
                      ? '同步中…'
                      : `同步 Token 到 ${
                          selfHostedFizgigServers.find(
                            (s) => s.id === (syncHostServerId || selfHostedFizgigServers[0]?.id)
                          )?.name || '自建机'
                        }`}
                  </span>
                </button>
              )}
              <button
                type="button"
                className="editor-primary-pill"
                style={{ height: 30, fontSize: 12 }}
                disabled={hfSaving || !hfDraft}
                onClick={() => void handleSaveHfConfig()}
              >
                {hfSaving ? '保存中…' : '保存配置'}
              </button>
            </div>
          </div>

          {!hfDraft ? (
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.5)' }}>读取配置中…</div>
          ) : (
            <div className="train-hf-config-grid">
              <label className="train-hf-field">
                <span>HF 仓库模板（如 owner/{'{target}'}）</span>
                <input
                  type="text"
                  value={hfDraft.repo}
                  placeholder="SurpassHR/{target}"
                  onChange={(e) => setHfDraft({ ...hfDraft, repo: e.target.value })}
                />
              </label>
              <label className="train-hf-field">
                <span>子目录模板（如 {'{version}'}）</span>
                <input
                  type="text"
                  value={hfDraft.path}
                  placeholder="{version}"
                  onChange={(e) => setHfDraft({ ...hfDraft, path: e.target.value })}
                />
              </label>
              <label className="train-hf-field">
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                  <span>HF Token（Write 权限，只写保存 0600）</span>
                  {hfConfig && (
                    <span
                      className="forge-micro-badge"
                      style={{
                        color: hfConfig.tokenSet || hfConfig.localTokenDetected ? '#34d399' : '#fdd663',
                        borderColor:
                          hfConfig.tokenSet || hfConfig.localTokenDetected
                            ? 'rgba(52,211,153,0.4)'
                            : 'rgba(253,214,99,0.4)',
                      }}
                    >
                      {hfConfig.tokenSource === 'studio'
                        ? '已保存 Studio Token'
                        : hfConfig.tokenSource === 'env'
                          ? '来自环境变量'
                          : hfConfig.tokenSource === 'local'
                            ? '来自 ~/.huggingface/token'
                            : '未检测到 Token'}
                    </span>
                  )}
                  <a
                    className="train-hf-link-pill"
                    href="https://huggingface.co/settings/tokens/new?tokenType=write"
                    target="_blank"
                    rel="noopener noreferrer"
                    style={{ marginLeft: 'auto', height: 20, fontSize: 11, padding: '0 8px' }}
                    title="在 Hugging Face 打开创建 Write Token 页面"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <MaterialIcon name="open_in_new" size={12} />
                    <span>创建 Token</span>
                  </a>
                </span>
                <div style={{ display: 'flex', gap: 6 }}>
                  <input
                    type="password"
                    autoComplete="new-password"
                    style={{ flex: 1, minWidth: 0 }}
                    value={hfTokenInput}
                    placeholder={
                      hfConfig?.tokenSource === 'studio'
                        ? '已保存，留空保持不变'
                        : 'hf_...（用于 Modal CPU 上传）'
                    }
                    onChange={(e) => setHfTokenInput(e.target.value)}
                  />
                  {hfConfig?.tokenSource === 'studio' && (
                    <button
                      type="button"
                      disabled={hfSaving}
                      style={{
                        height: 32,
                        padding: '0 10px',
                        borderRadius: 8,
                        background: 'rgba(242,139,130,0.14)',
                        color: '#f28b82',
                        fontSize: 12,
                        whiteSpace: 'nowrap',
                      }}
                      onClick={() => void handleClearHfToken()}
                    >
                      清除
                    </button>
                  )}
                </div>
              </label>
              <label className="train-hf-field">
                <span>Modal Secret 名（可选，未填 Token 时使用）</span>
                <input
                  type="text"
                  value={hfDraft.modal_secret_name}
                  placeholder="huggingface-secret"
                  onChange={(e) =>
                    setHfDraft({ ...hfDraft, modal_secret_name: e.target.value })
                  }
                />
              </label>
              <div
                style={{
                  gridColumn: '1 / -1',
                  fontSize: 11.5,
                  color: 'rgba(255,255,255,0.52)',
                }}
              >
                若上传报 403 Forbidden，说明当前使用的 Token 没有目标命名空间（如你的 HF 用户名）的创建/写入权限；
                请在 HF 生成具备 <strong>Write</strong>（或 Fine-grained 勾选 Repositories write）的 Token 后填在这里保存。自有 Fizgig 训练机直传使用训练机本机的 HF_TOKEN / ~/.huggingface/token。
                {' '}示例归档结构：<code>{(hfDraft.repo || 'owner/{target}').replace('{target}', 'rmstyle')}/{(hfDraft.path || '{version}').replace('{version}', 'v1').replace('{lora}', 'rmstyle_v1').replace('{dataset}', 'ds')}/{'{loras,samples,states,dataset}/'}</code>
              </div>
              <div className="train-hf-checks">
                <label>
                  <input
                    type="checkbox"
                    checked={hfDraft.enabled}
                    onChange={(e) => setHfDraft({ ...hfDraft, enabled: e.target.checked })}
                  />
                  <span>启用完训自动上传</span>
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={hfDraft.private}
                    onChange={(e) => setHfDraft({ ...hfDraft, private: e.target.checked })}
                  />
                  <span>私有仓库</span>
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={hfDraft.include.loras}
                    onChange={(e) =>
                      setHfDraft({
                        ...hfDraft,
                        include: { ...hfDraft.include, loras: e.target.checked },
                      })
                    }
                  />
                  <span>LoRA 权重</span>
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={hfDraft.include.samples}
                    onChange={(e) =>
                      setHfDraft({
                        ...hfDraft,
                        include: { ...hfDraft.include, samples: e.target.checked },
                      })
                    }
                  />
                  <span>采样图</span>
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={hfDraft.include.states}
                    onChange={(e) =>
                      setHfDraft({
                        ...hfDraft,
                        include: { ...hfDraft.include, states: e.target.checked },
                      })
                    }
                  />
                  <span>续训 State</span>
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={hfDraft.include.dataset}
                    onChange={(e) =>
                      setHfDraft({
                        ...hfDraft,
                        include: { ...hfDraft.include, dataset: e.target.checked },
                      })
                    }
                  />
                  <span>训练数据集与 caption</span>
                </label>
              </div>
            </div>
          )}
        </div>
      )}

      {visibleRemoteRuns.length > 0 && (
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
                      onClick={() => void handleStopRemoteRun(run)}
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
                    <div style={{ display: 'flex', gap: 10, overflowX: 'auto', paddingBottom: 4 }}>
                      {run.samples.map((smp, idx) => (
                        <button
                          key={smp.id}
                          type="button"
                          onClick={() =>
                            setSampleCompare({
                              title: run.loraName || run.datasetName,
                              samples: run.samples,
                              index: idx,
                              compareBase: 'ref',
                            })
                          }
                          style={{
                            width: 116,
                            height: 138,
                            borderRadius: 12,
                            overflow: 'hidden',
                            position: 'relative',
                            border: '1px solid rgba(255,255,255,0.14)',
                            flexShrink: 0,
                          }}
                        >
                          <img
                            src={smp.thumbnailUrl}
                            alt={smp.prompt}
                            style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                          />
                          <div
                            style={{
                              position: 'absolute',
                              inset: 'auto 0 0 0',
                              padding: '14px 6px 5px',
                              background: 'linear-gradient(transparent, rgba(0,0,0,0.82))',
                              fontSize: 10.5,
                              textAlign: 'left',
                            }}
                          >
                            Epoch {smp.epoch}
                          </div>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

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
                    {group.jobs.map((job) => {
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
                        <div key={job.id} className="train-job-card">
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
                    onClick={() => setDetailJobId(job.id)}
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
                      onClick={() => setDetailJobId(job.id)}
                    >
                      <MaterialIcon name="terminal" size={14} />
                      <span>详情</span>
                    </button>
                    {job.phase === 'awaiting_approval' && (
                      <button
                        type="button"
                        className="editor-primary-pill"
                        style={{ height: 30, fontSize: 12 }}
                        onClick={() => onApproveTest(job.id)}
                      >
                        <MaterialIcon name="check_circle" size={15} />
                        <span>确认样例并启动正式训练</span>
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
                              setContinueExtraByJob((prev) => ({ ...prev, [job.id]: val }));
                            }}
                          />
                          <span className="train-continue-unit">ep</span>
                          {trainServers.length > 1 && (
                            <FilterSelect
                              className="train-continue-select"
                              ariaLabel={`选择任务 ${job.datasetName} 续训目标训练机`}
                              value={selectedServerId}
                              onChange={(val) => {
                                setContinueServerByJob((prev) => ({ ...prev, [job.id]: val }));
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

                    {job.phase === 'completed' && (
                      <a
                        className="editor-primary-pill"
                        style={{ height: 30, fontSize: 12, textDecoration: 'none' }}
                        title={
                          job.hfBackup?.finalDownloadUrl
                            ? '从 Hugging Face 直链下载'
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
                          title="训练（及 HF 归档）完成后通过 SSH 自动关闭该 Linux 训练机"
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

                {/* Progress Bar */}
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
                      节点：{job.serverName} · {job.systemStats?.deviceName || job.gpu}
                    </span>
                    <span>
                      Epoch {job.currentEpoch}/{job.epochs} · Step {job.step}/{job.totalSteps} ({pct}%)
                    </span>
                  </div>
                  <div className="train-progress-track">
                    <div className="train-progress-fill" style={{ width: `${pct}%` }} />
                  </div>
                </div>

                {/* Telemetry Grid */}
                <div className="train-metric-grid">
                  <div className="train-metric-box">
                    <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>Loss</div>
                    <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>{job.loss}</div>
                  </div>
                  <div className="train-metric-box">
                    <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>学习率 LR</div>
                    <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>{job.lr}</div>
                  </div>
                  <div className="train-metric-box">
                    <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>训练速度</div>
                    <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                      {formatTrainingSpeed(job.speedItPerSec)}
                    </div>
                  </div>
                  <div className="train-metric-box">
                    <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>本轮剩余步数</div>
                    <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                      {formatEpochRemainingSteps(job)}
                    </div>
                  </div>
                  <div className="train-metric-box">
                    <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>预计剩余 ETA</div>
                    <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                      {formatJobEta(job)}
                    </div>
                  </div>
                  {job.loraFilename && (
                    <div className="train-metric-box" style={{ gridColumn: 'span 2' }}>
                      <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>
                        {job.hfBackup?.state === 'done'
                          ? 'HF 已归档产物'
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
                      >
                        {job.hfBackup?.state === 'done' && job.loraName
                          ? `${job.loraName}.safetensors`
                          : job.loraName
                            ? `${job.loraName}.safetensors`
                            : job.loraFilename}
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

                {/* Hugging Face Training-side Backup Status & Direct Links */}
                {job.hfBackup && job.phase !== 'uploading' && (
                  <div className="train-hf-backup-bar">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <span className="forge-micro-badge">
                        {job.hfBackup.executor === 'modal-cpu' ? 'Modal CPU' : '训练机直传'}
                      </span>
                      <span
                        style={{
                          fontSize: 12,
                          color:
                            job.hfBackup.state === 'done'
                              ? hasHfLora
                                ? '#34d399'
                                : '#fdd663'
                              : job.hfBackup.state === 'running'
                                ? '#a8c7fa'
                                : '#f28b82',
                        }}
                      >
                        {job.hfBackup.state === 'done'
                          ? hasHfLora
                            ? `HF 已归档${job.hfBackup.repo ? ` · ${job.hfBackup.repo}` : ''}`
                            : `仅归档数据集（无 LoRA）${job.hfBackup.repo ? ` · ${job.hfBackup.repo}` : ''}`
                          : job.hfBackup.state === 'running'
                            ? `上传中${
                                job.hfBackup.total
                                  ? ` (${job.hfBackup.done || 0}/${job.hfBackup.total})`
                                  : '…'
                              }`
                            : job.hfBackup.state === 'partial'
                              ? `部分完成：${job.hfBackup.error || '存在缺失文件'}`
                              : `上传失败：${job.hfBackup.error || '未知错误'}`}
                      </span>
                    </div>

                    <div className="train-hf-actions">
                      {job.hfBackup.repoUrl &&
                        (job.hfBackup.repoUrl.startsWith('https://') ||
                          job.hfBackup.repoUrl.startsWith('http://')) && (
                          <a
                            className="train-hf-link-pill"
                            href={job.hfBackup.repoUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            <MaterialIcon name="open_in_new" size={13} />
                            <span>打开 HF 仓库</span>
                          </a>
                        )}
                      {(() => {
                        const loraFiles = hfBackupFiles(job).filter(
                          (f) =>
                            f.kind === 'lora' &&
                            f.downloadUrl &&
                            (f.downloadUrl.startsWith('https://') ||
                              f.downloadUrl.startsWith('http://'))
                        );
                        if (loraFiles.length === 0) return null;
                        const finalName = job.loraName ? `${job.loraName}.safetensors` : '';
                        const defaultFile =
                          loraFiles.find((f) => finalName && f.name === finalName) ||
                          loraFiles[loraFiles.length - 1];
                        const chosenKey =
                          selectedLoraFileByJob[job.id] ||
                          defaultFile.repoPath ||
                          defaultFile.name;
                        const activeFile =
                          loraFiles.find((f) => (f.repoPath || f.name) === chosenKey) ||
                          defaultFile;
                        const safeName = activeFile.name.replace(/"/g, '');
                        const curlCmd = `curl -L -H "Authorization: Bearer $HF_TOKEN" -o "${safeName}" "${activeFile.downloadUrl}"`;
                        const wgetCmd = `wget --header="Authorization: Bearer $HF_TOKEN" -O "${safeName}" "${activeFile.downloadUrl}"`;
                        const hfCliCmd =
                          job.hfBackup.repo && activeFile.repoPath
                            ? `hf download "${job.hfBackup.repo}" "${activeFile.repoPath}" --local-dir .`
                            : '';
                        return (
                          <div className="train-hf-download-control">
                            <FilterSelect
                              className="train-hf-select"
                              ariaLabel={`选择 ${job.loraName || job.datasetName} 的 LoRA 文件`}
                              value={activeFile.repoPath || activeFile.name}
                              onChange={(val) =>
                                setSelectedLoraFileByJob((prev) => ({
                                  ...prev,
                                  [job.id]: val,
                                }))
                              }
                              options={[...loraFiles].reverse().map((f) => {
                                const sizeMb =
                                  typeof f.size === 'number' && f.size > 0
                                    ? ` · ${(f.size / (1024 * 1024)).toFixed(1)} MB`
                                    : '';
                                const tag = finalName && f.name === finalName ? '（最终）' : '';
                                return {
                                  value: f.repoPath || f.name,
                                  label: `${f.name}${tag}${sizeMb}`,
                                };
                              })}
                            />
                            <a
                              className="train-hf-link-pill"
                              href={activeFile.downloadUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                              title={activeFile.repoPath || activeFile.name}
                            >
                              <MaterialIcon name="download" size={13} />
                              <span>下载</span>
                            </a>
                            <button
                              type="button"
                              className="train-hf-link-pill"
                              title={`复制命令：${curlCmd}`}
                              onClick={() => void handleCopyCommand(curlCmd, 'curl')}
                            >
                              <MaterialIcon name="content_copy" size={12} />
                              <span>curl</span>
                            </button>
                            <button
                              type="button"
                              className="train-hf-link-pill"
                              title={`复制命令：${wgetCmd}`}
                              onClick={() => void handleCopyCommand(wgetCmd, 'wget')}
                            >
                              <MaterialIcon name="content_copy" size={12} />
                              <span>wget</span>
                            </button>
                            {hfCliCmd && (
                              <button
                                type="button"
                                className="train-hf-link-pill"
                                title={`复制命令：${hfCliCmd}`}
                                onClick={() => void handleCopyCommand(hfCliCmd, 'hf')}
                              >
                                <MaterialIcon name="content_copy" size={12} />
                                <span>hf</span>
                              </button>
                            )}
                          </div>
                        );
                      })()}
                    </div>
                  </div>
                )}

                {/* Sample Test Set Summary */}
                {(job.sampleConfig?.valCollectionName ||
                  (job.sampleConfig?.refs && job.sampleConfig.refs.length > 0)) && (
                  <div className="train-sample-refs-bar">
                    <span style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.65)' }}>
                      {job.sampleConfig.valCollectionName
                        ? `验证集：${job.sampleConfig.valCollectionName}`
                        : '采样测试集'}
                      （{job.sampleConfig.refs?.length
                        ? `${job.sampleConfig.refs.length} 张参考图`
                        : `${job.samplePrompts.length} 条提示词`}
                      {' · '}每 {job.sampleConfig.everyNEpochs || '默认'} epoch · 首轮采样：
                      {(job.sampleAtFirst ?? job.sampleConfig.sampleAtFirst ?? true) ? '开' : '关'}）：
                    </span>
                    {job.sampleConfig.refs && job.sampleConfig.refs.length > 0 && (
                      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        {job.sampleConfig.refs.map((ref) => (
                          <img
                            key={ref.id}
                            src={ref.thumbnailUrl}
                            alt={ref.title}
                            title={ref.title}
                            style={{
                              width: 30,
                              height: 30,
                              borderRadius: 6,
                              objectFit: 'cover',
                              border: '1px solid rgba(255,255,255,0.16)',
                            }}
                          />
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {/* Live Epoch Sample Previews */}
                {job.samples.length > 0 && (
                  <div>
                    <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 8 }}>
                      Epoch 实时采样预览（点击放大对比）
                    </div>
                    <div style={{ display: 'flex', gap: 10, overflowX: 'auto', paddingBottom: 4 }}>
                      {job.samples.map((smp, idx) => (
                        <button
                          key={smp.id}
                          type="button"
                          onClick={() =>
                            setSampleCompare({
                              title: job.loraName || job.datasetName,
                              samples: job.samples,
                              index: idx,
                              refs: job.sampleConfig?.refs,
                              compareBase: 'ref',
                            })
                          }
                          style={{
                            width: 116,
                            height: 138,
                            borderRadius: 12,
                            overflow: 'hidden',
                            position: 'relative',
                            border: '1px solid rgba(255,255,255,0.14)',
                            flexShrink: 0,
                          }}
                        >
                          <img
                            src={smp.thumbnailUrl}
                            alt={smp.prompt}
                            style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                          />
                          <div
                            style={{
                              position: 'absolute',
                              inset: 'auto 0 0 0',
                              padding: '14px 6px 5px',
                              background: 'linear-gradient(transparent, rgba(0,0,0,0.82))',
                              fontSize: 10.5,
                              textAlign: 'left',
                            }}
                          >
                            Epoch {smp.epoch}
                          </div>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
                      );
                    })}
                  </div>
                )}
              </section>
            );
          })}
        </div>
      )}

      {remoteHistoryRuns.length > 0 && (
        <div className="train-remote-history">
          <button
            type="button"
            className="train-remote-history-toggle"
            onClick={() => setHistoryExpanded((prev) => !prev)}
          >
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <MaterialIcon name={historyExpanded ? 'expand_less' : 'expand_more'} size={18} />
              <span>Fizgig 远端历史 Runs（{remoteHistoryRuns.length}）</span>
            </span>
            <span style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.52)' }}>
              {historyExpanded ? '收起' : '展开管理 / 清理重名运行'}
            </span>
          </button>

          {historyExpanded && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 10 }}>
              {remoteHistoryRuns.map((item) => {
                const key = `${item.serverId}:${item.id}`;
                const deleting = deletingRemoteKey === key;
                return (
                  <div key={key} className="train-remote-history-row">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <span style={{ fontWeight: 600, fontSize: 13.5 }}>{item.loraName}</span>
                      <span className="forge-micro-badge">{item.serverName}</span>
                      <span className="forge-micro-badge">
                        {item.family ? `${item.family} · ` : ''}
                        r{item.rank} · {item.currentEpoch}/{item.epochs}e · {item.megapixels} MP
                      </span>
                      <span className="forge-micro-badge">{item.result}</span>
                      {item.canContinue && (
                        <span
                          className="forge-micro-badge"
                          style={{ color: '#a8c7fa', borderColor: 'rgba(168,199,250,0.4)' }}
                        >
                          可续训
                        </span>
                      )}
                      {item.startedAt > 0 && (
                        <span
                          className="forge-micro-badge"
                          title={formatFullTimestamp(item.startedAt)}
                        >
                          {formatTimestamp(item.startedAt)}
                          {item.endedAt > item.startedAt
                            ? ` · ${formatRunDuration(item.startedAt, item.endedAt)}`
                            : ''}
                        </span>
                      )}
                    </div>

                    <button
                      type="button"
                      className="mini-icon-btn"
                      disabled={deleting}
                      title="删除远端历史记录及 checkpoint"
                      onClick={() => void handleDeleteRemoteRun(item)}
                    >
                      <MaterialIcon name="delete" size={16} />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {sampleCompare && (() => {
        const activeSample = sampleCompare.samples[sampleCompare.index];
        if (!activeSample) return null;

        let refUrl = activeSample.refUrl || '';
        let refTitle = activeSample.refTitle || '参考原图';
        if (!refUrl && sampleCompare.refs && sampleCompare.refs.length > 0) {
          const refIdx =
            typeof activeSample.idx === 'number'
              ? activeSample.idx
              : sampleCompare.index % sampleCompare.refs.length;
          const fallbackRef = sampleCompare.refs[refIdx];
          if (fallbackRef) {
            refUrl = toFullRefMediaUrl(fallbackRef.thumbnailUrl);
            refTitle = fallbackRef.title || refTitle;
          }
        }

        const epoch0Sample =
          activeSample.epoch > 0
            ? sampleCompare.samples.find(
                (s) =>
                  s.epoch === 0 &&
                  (typeof activeSample.idx === 'number' && typeof s.idx === 'number'
                    ? s.idx === activeSample.idx
                    : s.prompt === activeSample.prompt)
              )
            : undefined;

        const hasBothModes = Boolean(refUrl && epoch0Sample);
        const useEpoch0 =
          Boolean(epoch0Sample) && (sampleCompare.compareBase === 'epoch0' || !refUrl);
        const singleImageOnly = !refUrl && !epoch0Sample;
        const leftUrl = useEpoch0 ? epoch0Sample!.thumbnailUrl : refUrl || activeSample.thumbnailUrl;
        const leftTitle = useEpoch0 ? `Epoch 0 基线` : refTitle;
        const leftLabel = useEpoch0 ? 'Epoch 0 基线' : '参考原图';
        const rightLabel = `Epoch ${activeSample.epoch} 输出`;

        const startAsset = toVirtualMediaAsset(
          `cmp-start-${activeSample.id}`,
          leftTitle,
          leftUrl
        );
        const endAsset = toVirtualMediaAsset(
          `cmp-end-${activeSample.id}`,
          `Epoch ${activeSample.epoch} · ${activeSample.id}`,
          activeSample.thumbnailUrl
        );
        const totalSamples = sampleCompare.samples.length;

        return (
          <PairCompareModal
            title={`采样对比与指令 · ${sampleCompare.title} · Epoch ${activeSample.epoch}`}
            subtitle={
              singleImageOnly
                ? `${activeSample.id}`
                : `${leftTitle} → Epoch ${activeSample.epoch} 输出`
            }
            leftLabel={leftLabel}
            rightLabel={rightLabel}
            hideRatioMeta
            singleImageOnly={singleImageOnly}
            defaultCompareLayout="side-by-side"
            readOnlyInstruction
            primaryActionLabel="复制指令"
            compareModeLabel={
              hasBothModes
                ? sampleCompare.compareBase === 'ref'
                  ? '切换对比：Epoch 0'
                  : '切换对比：参考原图'
                : undefined
            }
            onToggleCompareMode={
              hasBothModes
                ? () =>
                    setSampleCompare((prev) =>
                      prev
                        ? { ...prev, compareBase: prev.compareBase === 'ref' ? 'epoch0' : 'ref' }
                        : null
                    )
                : undefined
            }
            counterLabel={totalSamples > 1 ? `${sampleCompare.index + 1} / ${totalSamples}` : undefined}
            onPrev={
              totalSamples > 1
                ? () =>
                    setSampleCompare((prev) =>
                      prev
                        ? {
                            ...prev,
                            index: (prev.index - 1 + prev.samples.length) % prev.samples.length,
                          }
                        : null
                    )
                : undefined
            }
            onNext={
              totalSamples > 1
                ? () =>
                    setSampleCompare((prev) =>
                      prev ? { ...prev, index: (prev.index + 1) % prev.samples.length } : null
                    )
                : undefined
            }
            startAsset={startAsset}
            endAsset={endAsset}
            instruction={activeSample.prompt || ''}
            onClose={() => setSampleCompare(null)}
            onSave={(inst) => {
              if (inst && navigator.clipboard?.writeText) {
                void navigator.clipboard.writeText(inst).then(
                  () => onToast('已复制采样指令'),
                  () => onToast('复制指令失败')
                );
              } else if (inst) {
                onToast('当前环境不支持剪贴板写入');
              }
            }}
          />
        );
      })()}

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
            onStop={onStop}
            onRetry={onRetry}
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
    </div>
  );
};
