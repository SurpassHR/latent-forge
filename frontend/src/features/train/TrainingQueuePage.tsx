import { useEffect, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useParams } from 'react-router-dom';
import { useDatasets, useFizgig, useModalRuntime, useServerStatus, useTrainingQueue } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { AppShell } from '../../components/AppShell';
import { Badge, Button, EmptyState, Field, Icon, Input, MetricGrid, Page, PageHeader, Progress, Select } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import { ConfirmDialog, Modal } from '@xmsthc/studio-ui';
import { useToast } from '@xmsthc/studio-ui';
import { ModalRuntimeCard } from '../../components/ModalRuntimeCard';
import { ModalRuntimeModal } from '../../components/ModalRuntimeModal';
import { formatDate, nextProjectStage } from '../../lib/project';
import type {
  ModalRuntimeInput, TrainingQueueJob, TrainingQueueStatus, TrainingSample,
} from '../../api/types';
import styles from './TrainingQueuePage.module.css';
import { TrainingJobDetailModal } from './TrainingJobDetailModal';
import { SampleImageModal } from './SampleImageModal';

const STATUS_LABEL: Record<TrainingQueueStatus, string> = {
  queued: '排队中', uploading: '上传中', starting: '启动中', running: '训练中',
  waiting_approval: '测试完成 · 待确认', completed: '已完成', approved: '测试已通过',
  failed: '失败', blocked: '待处理', stopped: '已停止', canceled: '已取消',
  paused: '已暂停', interrupted: '已中断',
};

const ACTIVE_STATUS = ['uploading', 'starting', 'running'];
const RANK: Record<string, number> = {
  running: 0, starting: 1, uploading: 2, waiting_approval: 3, queued: 4,
  blocked: 5, interrupted: 6, failed: 7, paused: 8, stopped: 9,
  completed: 10, approved: 11, canceled: 12,
};

type TrainingGroup = {
  dataset: string;
  jobs: TrainingQueueJob[];
  rank: number;
  latest: number;
  activeCount: number;
  waitingCount: number;
  queuedCount: number;
  completedCount: number;
  problemCount: number;
};

function compareQueueJobs(a: TrainingQueueJob, b: TrainingQueueJob) {
  return (RANK[a.status] ?? 99) - (RANK[b.status] ?? 99) || b.created - a.created;
}

function toneFor(status: TrainingQueueStatus) {
  if (['running', 'starting', 'uploading', 'completed'].includes(status)) return 'accent' as const;
  if (status === 'waiting_approval') return 'warn' as const;
  if (['failed', 'blocked', 'interrupted'].includes(status)) return 'danger' as const;
  return 'default' as const;
}

function strategyLabel(strategy: TrainingQueueJob['strategy']) {
  if (strategy === 'test') return '测试';
  if (strategy === 'continue') return '续训';
  return '正式';
}

function percent(job: TrainingQueueJob) {
  return Math.min(1, Math.max(0, (job.progress?.percent ?? 0) / 100));
}

function formatBytes(value: number) {
  if (!value) return '—';
  if (value > 1 << 30) return `${(value / (1 << 30)).toFixed(1)} GB`;
  if (value > 1 << 20) return `${(value / (1 << 20)).toFixed(0)} MB`;
  return `${Math.round(value / 1024)} KB`;
}

export function TrainingQueuePage() {
  const source = useStudioSource();
  const client = useQueryClient();
  const navigate = useWorkspaceNavigate();
  const params = useParams<{ name?: string }>();
  const queueQuery = useTrainingQueue();
  const fizgigQuery = useFizgig();
  const runtimeQuery = useModalRuntime();
  const datasetsQuery = useDatasets();
  const serverQuery = useServerStatus();
  const { pushToast } = useToast();
  const queue = queueQuery.data;
  const fizgig = fizgigQuery.data;
  const runtime = runtimeQuery.data;
  const jobs = useMemo(
    () => [...(queue?.jobs ?? [])].sort(compareQueueJobs),
    [queue?.jobs],
  );
  const groups: TrainingGroup[] = useMemo(() => {
    const byDataset = new Map<string, TrainingQueueJob[]>();
    for (const job of jobs) {
      const dataset = job.name || '未命名数据集';
      const items = byDataset.get(dataset);
      if (items) items.push(job);
      else byDataset.set(dataset, [job]);
    }
    return [...byDataset.entries()].map(([dataset, items]) => {
      const groupJobs = [...items].sort(compareQueueJobs);
      return {
        dataset,
        jobs: groupJobs,
        rank: Math.min(...groupJobs.map((job) => RANK[job.status] ?? 99)),
        latest: Math.max(...groupJobs.map((job) => job.created)),
        activeCount: groupJobs.filter((job) => ACTIVE_STATUS.includes(job.status)).length,
        waitingCount: groupJobs.filter((job) => job.status === 'waiting_approval').length,
        queuedCount: groupJobs.filter((job) => job.status === 'queued').length,
        completedCount: groupJobs.filter((job) => ['completed', 'approved'].includes(job.status)).length,
        problemCount: groupJobs.filter((job) => (
          ['failed', 'blocked', 'interrupted', 'stopped', 'canceled', 'paused'].includes(job.status)
        )).length,
      };
    }).sort((a, b) => (
      a.rank - b.rank || b.latest - a.latest || a.dataset.localeCompare(b.dataset)
    ));
  }, [jobs]);
  const focusedName = params.name ? decodeURIComponent(params.name) : '';
  const focused = focusedName ? groups.find((group) => group.dataset === focusedName) ?? null : null;
  const focusedJobs = focused?.jobs ?? [];
  const focusedActive = focusedJobs.find((job) => ACTIVE_STATUS.includes(job.status)) ?? null;
  const focusedDone = focusedJobs.filter((job) => ['completed', 'approved'].includes(job.status)).length;
  const focusedProblems = focusedJobs.filter((job) => (
    ['failed', 'blocked', 'interrupted', 'stopped', 'canceled', 'paused'].includes(job.status)
  )).length;
  const [runtimeOpen, setRuntimeOpen] = useState(false);
  const [stopRuntimeOpen, setStopRuntimeOpen] = useState(false);
  const [runtimeBusy, setRuntimeBusy] = useState(false);
  const [sampleJob, setSampleJob] = useState<TrainingQueueJob | null>(null);
  const [sampleDetail, setSampleDetail] = useState<{ sample: TrainingSample; job: TrainingQueueJob } | null>(null);
  const [detailJobId, setDetailJobId] = useState<string | null>(null);
  const [approveJob, setApproveJob] = useState<TrainingQueueJob | null>(null);
  const [continueJob, setContinueJob] = useState<TrainingQueueJob | null>(null);
  const [continueEpochs, setContinueEpochs] = useState(18);
  const [continueMode, setContinueMode] = useState<'after_current' | 'now'>('after_current');
  const [removeJob, setRemoveJob] = useState<TrainingQueueJob | null>(null);
  const [approveEpochs, setApproveEpochs] = useState(12);
  const [approveMegapixels, setApproveMegapixels] = useState('1.0');
  const [busy, setBusy] = useState('');
  const detailJob = jobs.find((job) => job.id === detailJobId) ?? null;
  const lastRuntimePhase = useRef(runtime?.phase);

  useEffect(() => {
    if (!approveJob) return;
    setApproveEpochs(approveJob.formal_epochs || 12);
    setApproveMegapixels(approveJob.formal_megapixels || '1.0');
  }, [approveJob]);

  useEffect(() => {
    if (!continueJob) return;
    setContinueEpochs(continueJob.epochs + 6);
    setContinueMode('after_current');
  }, [continueJob]);

  useEffect(() => {
    if (!runtime?.phase) return;
    if (lastRuntimePhase.current !== runtime.phase
        && ['ready', 'stopped', 'error', 'unconfigured'].includes(runtime.phase)) {
      void client.invalidateQueries({ queryKey: queryKeys.fizgig });
    }
    lastRuntimePhase.current = runtime.phase;
  }, [client, runtime?.phase]);

  const refresh = async () => {
    await Promise.all([
      client.invalidateQueries({ queryKey: queryKeys.trainingQueue }),
      client.invalidateQueries({ queryKey: queryKeys.fizgig }),
      client.invalidateQueries({ queryKey: queryKeys.modalRuntime }),
    ]);
  };

  const openDataset = (dataset: string) => {
    navigate(`/train/${encodeURIComponent(dataset)}`);
  };

  const openSamples = async (job: TrainingQueueJob) => {
    setSampleJob(job);
    try {
      const payload = await source.getTrainingSamples(job.id);
      const refreshed = { ...job, samples: payload.items, samples_error: payload.error };
      setSampleJob((current) => current?.id === job.id ? refreshed : current);
      void client.invalidateQueries({ queryKey: queryKeys.trainingQueue });
    } catch {
      // Keep the cached list visible; the image endpoint reports a precise
      // error if a preview is genuinely unavailable.
    }
  };

  const saveRuntime = async (input: ModalRuntimeInput) => {
    const state = await source.saveModalRuntime(input);
    client.setQueryData(queryKeys.modalRuntime, state);
    await client.invalidateQueries({ queryKey: queryKeys.fizgig });
    pushToast({
      message: state.configured ? 'Modal 启动配置已保存' : '配置已保存，但项目路径或 Modal CLI 尚未通过检查',
      tone: state.configured ? 'success' : 'danger',
    });
    return state;
  };

  const startRuntime = async () => {
    setRuntimeBusy(true);
    try {
      const state = await source.startModalRuntime();
      client.setQueryData(queryKeys.modalRuntime, state);
      pushToast({ message: 'Modal 部署已开始；就绪后队列会自动继续', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法启动 Modal', tone: 'danger' });
    } finally {
      setRuntimeBusy(false);
    }
  };

  const stopRuntime = async () => {
    setStopRuntimeOpen(false);
    setRuntimeBusy(true);
    try {
      const state = await source.stopModalRuntime();
      client.setQueryData(queryKeys.modalRuntime, state);
      pushToast({ message: '已停止 Modal，GPU 资源正在释放', tone: 'success' });
      await refresh();
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '停止 Modal 失败', tone: 'danger' });
    } finally {
      setRuntimeBusy(false);
    }
  };

  const run = async (kind: string, job: TrainingQueueJob, action: () => Promise<unknown>) => {
    setBusy(`${kind}:${job.id}`);
    try {
      await action();
      await refresh();
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '操作失败', tone: 'danger' });
    } finally {
      setBusy('');
    }
  };

  const stop = (job: TrainingQueueJob) => run('stop', job, async () => {
    await source.stopTraining(job.id);
    pushToast({ message: `已停止 ${job.name}（已保存的 epoch 保留）`, tone: 'success' });
  });

  const retry = (job: TrainingQueueJob) => run('retry', job, async () => {
    await source.retryTraining(job.id);
    pushToast({ message: `${job.name} 已重新排队`, tone: 'success' });
  });

  const recover = (job: TrainingQueueJob) => run('recover', job, async () => {
    const result = await source.recoverTraining(job.id);
    pushToast({
      message: `已恢复 ${result.samples.length} 张样例、${result.artifacts.length} 个 LoRA 文件`,
      tone: 'success',
    });
  });

  const approve = async () => {
    if (!approveJob) return;
    setBusy(`approve:${approveJob.id}`);
    try {
      await source.approveTraining(approveJob.id, {
        epochs: approveEpochs, megapixels: approveMegapixels,
      });
      pushToast({ message: `${approveJob.name} 已加入正式训练队列`, tone: 'success' });
      setApproveJob(null);
      await refresh();
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法安排正式训练', tone: 'danger' });
    } finally {
      setBusy('');
    }
  };

  const scheduleContinue = async () => {
    if (!continueJob) return;
    setBusy(`continue:${continueJob.id}`);
    try {
      await source.continueTraining(continueJob.id, {
        target_epochs: continueEpochs,
        mode: continueMode,
        confirm_stop: continueMode === 'now',
      });
      pushToast({
        message: continueMode === 'now'
          ? `已停止当前 run，并排队从最新 checkpoint 续训到 ${continueEpochs} epochs`
          : `已排队：当前任务完成后从最新 checkpoint 续训到 ${continueEpochs} epochs`,
        tone: 'success',
      });
      setContinueJob(null);
      await refresh();
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法安排续训', tone: 'danger' });
    } finally {
      setBusy('');
    }
  };

  const active = queue?.active ?? jobs.find((job) => ACTIVE_STATUS.includes(job.status)) ?? null;
  const barJob = focusedActive ?? active;
  const counts = queue?.counts ?? {};
  const finished = (counts.completed ?? 0) + (counts.approved ?? 0) + (counts.failed ?? 0) + (counts.stopped ?? 0);

  const inspector = (
    <div className={styles.inspector}>
      <section className={styles.section}>
        <ModalRuntimeCard
          status={runtime}
          busy={runtimeBusy}
          onConfigure={() => setRuntimeOpen(true)}
          onStart={() => void startRuntime()}
          onStop={() => setStopRuntimeOpen(true)}
        />
        {fizgig?.url && (
          <div className={styles.connection} title={fizgig.url}>{fizgig.url}</div>
        )}
      </section>

      <section className={styles.section}>
        <span className={styles.label}>队列策略</span>
        <div className={styles.policy}>
          <div><strong>1 · 低分辨率测试</strong><span>0.25 MP / 2 epochs；生成每个 epoch 的样例图。</span></div>
          <div><strong>2 · 人工确认</strong><span>测试完成停在队列里，查看样例后才决定是否继续。</span></div>
          <div><strong>3 · 正式训练</strong><span>确认后按高分辨率参数排到同一队列的末尾。</span></div>
        </div>
      </section>

      <section className={styles.section}>
        <span className={styles.label}>{focused ? '数据集概览' : '队列概览'}</span>
        <MetricGrid
          columns={2}
          items={focused ? [
            { label: '任务', value: focusedJobs.length },
            { label: '训练中', value: focusedActive ? 1 : 0, tone: 'accent' as const },
            { label: '已完成', value: focusedDone, tone: 'accent' as const },
            { label: '需处理', value: focusedProblems, tone: focusedProblems ? 'danger' as const : 'default' as const },
          ] : [
            { label: '运行中', value: ACTIVE_STATUS.reduce((sum, status) => sum + (counts[status as TrainingQueueStatus] ?? 0), 0) },
            { label: '待确认', value: counts.waiting_approval ?? 0, tone: 'warn' },
            { label: '排队', value: counts.queued ?? 0 },
            { label: '已结束', value: finished, tone: 'accent' },
          ]}
        />
      </section>
    </div>
  );

  const renderJob = (job: TrainingQueueJob) => (
    <QueueCard
      key={job.id}
      job={job}
      busy={busy}
      sampleUrl={(path) => source.trainingSampleUrl(job.id, path)}
      onSamples={() => void openSamples(job)}
      onSample={(sample) => setSampleDetail({ sample, job })}
      onStop={() => void stop(job)}
      onRetry={() => void retry(job)}
      onRemove={() => setRemoveJob(job)}
      onApprove={() => setApproveJob(job)}
      onContinue={() => setContinueJob(job)}
      onRecover={() => void recover(job)}
      onDetails={() => setDetailJobId(job.id)}
    />
  );

  return (
    <>
      <AppShell
        activeStage="queue"
        serverOnline={Boolean(serverQuery.data?.running)}
        statusText={runtime?.detail || fizgig?.detail || '训练队列'}
        navState={{ queue: { badge: jobs.length, status: active ? 'active' : jobs.length ? 'attention' : 'idle' } }}
        onNavigate={(stage) => {
          if (stage === 'library') navigate('/library');
          else if (stage === 'collect') navigate('/collect');
          else if (stage === 'queue') navigate('/train');
          else if (stage === 'workflows') navigate('/workflows');
          else if (stage === 'settings') navigate('/settings');
        }}
        onOpenProject={(project) => {
          const summary = datasetsQuery.data?.find((item) => item.name === project);
          navigate(`/project/${encodeURIComponent(project)}/${summary ? nextProjectStage(summary) : 'train'}`);
        }}
        datasets={datasetsQuery.data ?? []}
        inspectorTitle={focusedName || '训练队列'}
        inspectorEyebrow={focusedName ? 'DATASET TRAIN' : 'GLOBAL TRAIN'}
        inspector={inspector}
        commandBar={
          <CommandBar
            left={<span className={styles.barMeta}>
              {focused ? `${focused.dataset} · ${focusedJobs.length} 个队列项` : `${jobs.length} 个队列项 · ${groups.length} 个数据集`}
            </span>}
            center={<span>{barJob ? `${barJob.name} · ${STATUS_LABEL[barJob.status]}` : '队列空闲'}</span>}
            progress={barJob ? percent(barJob) : undefined}
            actions={
              <>
                {focused && <Button icon="chevron-left" onClick={() => navigate('/train')}>返回队列</Button>}
                <Button icon="refresh" onClick={refresh} disabled={queueQuery.isFetching}>刷新</Button>
                <Button icon="library" onClick={() => navigate('/library')}>选择数据集</Button>
              </>
            }
          />
        }
      >
        <Page>
          <PageHeader
            kicker={focusedName ? 'DATASET TRAINING HISTORY' : 'GLOBAL TRAINING QUEUE'}
            title={focusedName || '训练队列'}
            description={focusedName
              ? `${focusedJobs.length} 个队列项 · ${focusedDone} 个已完成 · ${focusedActive ? `正在训练 ${STATUS_LABEL[focusedActive.status]}` : '当前空闲'}`
              : '所有数据集的测试与正式训练共享一个 GPU 队列。先低分辨率看样例，确认后再排正式训练。'}
            actions={
              <div className={styles.headerStatus}>
              {focusedName && (
                <Button size="sm" icon="chevron-left" onClick={() => navigate('/train')}>返回训练队列</Button>
              )}
              <Badge tone={runtime?.phase === 'ready' ? 'accent' : runtime?.phase === 'error' ? 'danger' : 'warn'} dot>
                {runtime?.phase === 'ready' ? 'Modal · Fizgig 就绪' : (focusedActive ?? active) ? 'GPU 训练中' : 'Modal 未就绪'}
              </Badge>
              {fizgig?.stats?.device_name && <span className={styles.device}>{fizgig.stats.device_name}</span>}
              </div>
            }
          />

          <MetricGrid
            columns={4}
            items={focusedName ? [
              { label: '队列项', value: focusedJobs.length },
              { label: '训练中', value: focusedActive ? 1 : 0, tone: 'accent' as const },
              { label: '已完成', value: focusedDone, tone: 'accent' as const },
              { label: '需处理', value: focusedProblems, tone: focusedProblems ? 'danger' as const : 'default' as const },
            ] : [
              { label: '运行中', value: ACTIVE_STATUS.reduce((sum, status) => sum + (counts[status as TrainingQueueStatus] ?? 0), 0) },
              { label: '待确认', value: counts.waiting_approval ?? 0, tone: 'warn' },
              { label: '排队中', value: counts.queued ?? 0 },
              { label: '已结束', value: finished, tone: 'accent' },
            ]}
          />

          {runtime && runtime.phase !== 'ready' && (
            <div className={styles.runtimeNotice}>
              <div>
                <strong>{runtime.configured ? 'Modal / Fizgig 尚未就绪' : '先配置 Modal 启动方式'}</strong>
                <span>{runtime.detail || '队列会保留任务，直到 Modal 和 Fizgig 可以接收训练。'}</span>
              </div>
              <div className={styles.runtimeNoticeActions}>
                <Button size="sm" icon="settings" onClick={() => setRuntimeOpen(true)}>启动配置</Button>
                {runtime.configured && ['stopped', 'error', 'unconfigured'].includes(runtime.phase) && (
                  <Button size="sm" variant="accent" icon="play" onClick={() => void startRuntime()} disabled={runtimeBusy}>
                    启动 Modal + Fizgig
                  </Button>
                )}
              </div>
            </div>
          )}

          {queueQuery.isLoading ? (
            <div className={styles.loading}>正在读取训练队列…</div>
          ) : queueQuery.isError ? (
            <EmptyState icon="warning" title="无法读取训练队列" action={<Button onClick={() => queueQuery.refetch()}>重试</Button>}>
              {queueQuery.error instanceof Error ? queueQuery.error.message : '服务端没有返回队列数据。'}
            </EmptyState>
          ) : focusedName ? (
            focused ? (
              <section className={styles.group} aria-label={`${focused.dataset} 训练历史`}>
                <div className={styles.historyHead}>
                  <span className={styles.label}>训练历史</span>
                  <div className={styles.groupSummary}>
                    {focused.activeCount > 0 && <Badge tone="accent" dot>{focused.activeCount} 训练中</Badge>}
                    {focused.waitingCount > 0 && <Badge tone="warn" dot>{focused.waitingCount} 待确认</Badge>}
                    {focused.queuedCount > 0 && <Badge>{focused.queuedCount} 排队</Badge>}
                    {focused.completedCount > 0 && <Badge tone="accent">{focused.completedCount} 已完成</Badge>}
                    {focused.problemCount > 0 && <Badge tone="danger">{focused.problemCount} 需处理</Badge>}
                    <span className={styles.groupCount}>{focused.jobs.length} 个任务</span>
                  </div>
                </div>
                <div className={styles.jobs}>{focused.jobs.map(renderJob)}</div>
              </section>
            ) : (
              <EmptyState
                icon="warning"
                title="没有这个数据集的训练记录"
                action={<Button onClick={() => navigate('/train')}>返回训练队列</Button>}
              >
                URL 中的数据集不在当前队列里，可能已经被移除或改名。
              </EmptyState>
            )
          ) : jobs.length === 0 ? (
            <EmptyState icon="play" title="训练队列还是空的" action={<Button variant="accent" onClick={() => navigate('/library')}>从数据集开始</Button>}>
              在项目的「训练」页把数据集加入队列；测试完成后再回到这里确认正式训练。
            </EmptyState>
          ) : (
            <div className={styles.groups}>
              {groups.map((group) => (
                <DatasetGroupCard
                  key={group.dataset}
                  group={group}
                  onOpen={() => openDataset(group.dataset)}
                />
              ))}
            </div>
          )}
        </Page>
      </AppShell>

      <ModalRuntimeModal
        open={runtimeOpen}
        initial={runtime}
        onClose={() => setRuntimeOpen(false)}
        onSave={saveRuntime}
      />

      <ConfirmDialog
        open={stopRuntimeOpen}
        title="停止 Modal 并释放 GPU？"
        message={active
          ? `队列中的「${active.name}」还在${STATUS_LABEL[active.status]}。停止 Modal 会中断当前训练；已提交到 Volume 的 epoch 会保留。`
          : '停止后 Fizgig 和 Modal GPU 容器会退出，模型、数据集和训练产物仍保留在 Volume。需要时可以在训练队列重新启动。'}
        confirmLabel="停止并释放"
        dangerous
        onClose={() => setStopRuntimeOpen(false)}
        onConfirm={() => void stopRuntime()}
      />

      <SamplesModal
        job={sampleJob}
        onClose={() => setSampleJob(null)}
        onApprove={(job) => { setSampleJob(null); setApproveJob(job); }}
        onSample={(sample) => sampleJob && setSampleDetail({ sample, job: sampleJob })}
        sampleUrl={(path) => sampleJob ? source.trainingSampleUrl(sampleJob.id, path) : ''}
      />

      <TrainingJobDetailModal
        job={detailJob}
        runtime={runtime}
        sampleUrl={(path) => detailJob ? source.trainingSampleUrl(detailJob.id, path) : ''}
        onClose={() => setDetailJobId(null)}
        onSamples={() => {
          if (!detailJob) return;
          const current = detailJob;
          setDetailJobId(null);
          void openSamples(current);
        }}
        onSample={(sample) => detailJob && setSampleDetail({ sample, job: detailJob })}
      />

      <SampleImageModal
        sample={sampleDetail?.sample ?? null}
        job={sampleDetail?.job ?? null}
        url={sampleDetail ? source.trainingSampleUrl(sampleDetail.job.id, sampleDetail.sample.path) : ''}
        onClose={() => setSampleDetail(null)}
      />

      <Modal
        open={Boolean(approveJob)}
        title="通过测试，安排正式训练"
        onClose={() => setApproveJob(null)}
        footer={<><Button onClick={() => setApproveJob(null)}>取消</Button><Button variant="primary" icon="play" onClick={approve} disabled={Boolean(busy)}>加入正式队列</Button></>}
      >
        {approveJob && (
          <div className={styles.approveForm}>
            <p className={styles.hint}>测试通过的是 <strong>{approveJob.name}</strong>；正式训练会使用同一个数据集和 LoRA 名称，但队列里使用新的输出名。</p>
            <Field label="正式 Epochs">
              <Input type="number" min={1} max={100} value={approveEpochs} onChange={(event) => setApproveEpochs(Math.max(1, Number(event.target.value) || 1))} />
            </Field>
            <Field label="正式 MP">
              <Select value={approveMegapixels} onChange={(event) => setApproveMegapixels(event.target.value)}>
                {['0.5', '0.75', '1.0', '1.5', '2.0'].map((value) => <option key={value} value={value}>{value}</option>)}
              </Select>
            </Field>
            <p className={styles.hint}>正式训练会排在当前队列末尾；GPU 计费从实际启动时开始。</p>
          </div>
        )}
      </Modal>

      <Modal
        open={Boolean(continueJob)}
        title="从 checkpoint 续训"
        onClose={() => setContinueJob(null)}
        footer={(
          <>
            <Button onClick={() => setContinueJob(null)}>取消</Button>
            <Button
              variant={continueMode === 'now' ? 'danger' : 'primary'}
              icon="refresh"
              onClick={() => void scheduleContinue()}
              disabled={Boolean(busy) || !continueJob
                || continueEpochs < continueJob.epochs
                || (continueEpochs === continueJob.epochs
                  && !['stopped', 'failed', 'paused', 'interrupted', 'blocked'].includes(continueJob.status))}
            >
              {continueMode === 'now' ? '停止并续训' : '加入续训队列'}
            </Button>
          </>
        )}
      >
        {continueJob && (
          <div className={styles.approveForm}>
            <p className={styles.hint}>
              <strong>{continueJob.lora_name}</strong> 当前计划 {continueJob.epochs} epochs。
              续训不会改动这个任务本身，而是新增一个队列项，从 Fizgig 最新保存的 state 继续。
            </p>
            <Field label="续训后的总 Epochs" hint="填写总轮次，不是新增轮次；默认在当前基础上增加 6。">
              <Input
                type="number"
                min={continueJob.epochs}
                max={500}
                value={continueEpochs}
                onChange={(event) => setContinueEpochs(Math.max(1, Number(event.target.value) || 1))}
              />
            </Field>
            {ACTIVE_STATUS.includes(continueJob.status) && (
              <Field label="执行方式">
                <Select
                  value={continueMode}
                  onChange={(event) => setContinueMode(event.target.value as 'after_current' | 'now')}
                >
                  <option value="after_current">等当前 run 完成后自动续训</option>
                  <option value="now">立即停止当前 run 并续训</option>
                </Select>
              </Field>
            )}
            {continueMode === 'now' && ACTIVE_STATUS.includes(continueJob.status) && (
              <p className={styles.dangerLine}>
                会中止当前 run；已保存到 Volume 的 epoch/checkpoint 保留，续训从最新 state 继续。
              </p>
            )}
          </div>
        )}
      </Modal>

      <ConfirmDialog
        open={Boolean(removeJob)}
        title={`移除队列项「${removeJob?.name || ''}」？`}
        message="只移除队列记录，不删除已经生成的 LoRA 或 Fizgig 上的文件。"
        confirmLabel="移除"
        onClose={() => setRemoveJob(null)}
        onConfirm={() => {
          if (!removeJob) return;
          const job = removeJob;
          setRemoveJob(null);
          void run('remove', job, async () => {
            await source.removeTraining(job.id);
            pushToast({ message: '队列项已移除', tone: 'success' });
          });
        }}
      />
    </>
  );
}

function GroupHead({ group }: { group: TrainingGroup }) {
  return (
    <header className={styles.groupHead}>
      <div className={styles.groupIdentity}>
        <span className={styles.groupMark} aria-hidden="true">
          <Icon name="folder" size={15} />
        </span>
        <div className={styles.groupTitle}>
          <span>DATASET</span>
          <h2 title={group.dataset}>{group.dataset}</h2>
        </div>
      </div>
      <div className={styles.groupSummary}>
        {group.activeCount > 0 && <Badge tone="accent" dot>{group.activeCount} 训练中</Badge>}
        {group.waitingCount > 0 && <Badge tone="warn" dot>{group.waitingCount} 待确认</Badge>}
        {group.queuedCount > 0 && <Badge>{group.queuedCount} 排队</Badge>}
        {group.completedCount > 0 && <Badge tone="accent">{group.completedCount} 已完成</Badge>}
        {group.problemCount > 0 && <Badge tone="danger">{group.problemCount} 需处理</Badge>}
        <span className={styles.groupCount}>{group.jobs.length} 个任务</span>
      </div>
    </header>
  );
}

function DatasetGroupCard({ group, onOpen }: { group: TrainingGroup; onOpen: () => void }) {
  const lead = group.jobs.find((job) => ACTIVE_STATUS.includes(job.status))
    ?? group.jobs.find((job) => job.status === 'waiting_approval')
    ?? group.jobs[0];
  if (!lead) return null;
  const active = ACTIVE_STATUS.includes(lead.status);
  return (
    <article
      className={styles.datasetCard}
      role="button"
      tabIndex={0}
      aria-label={`${group.dataset} 训练历史`}
      onClick={onOpen}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          onOpen();
        }
      }}
    >
      <GroupHead group={group} />
      <div className={styles.datasetBody}>
        <div className={styles.datasetLead}>
          <Badge tone={lead.strategy === 'test' ? 'warn' : 'accent'}>{strategyLabel(lead.strategy)}</Badge>
          <strong>{lead.lora_name || lead.name}</strong>
          <span>{lead.epochs} epochs · {lead.megapixels} MP</span>
          <Badge tone={toneFor(lead.status)} dot>{STATUS_LABEL[lead.status]}</Badge>
        </div>
        {active && <Progress value={percent(lead)} />}
        <div className={styles.datasetFoot}>
          <span>{group.jobs.length} 个队列项</span>
          {active && lead.progress?.epoch != null && (
            <span>epoch {lead.progress.epoch}/{lead.progress.total_epochs ?? '—'}</span>
          )}
          {active && lead.progress?.eta && <span>ETA {lead.progress.eta}</span>}
          <span className={styles.datasetOpen}>训练历史 <Icon name="arrow-right" size={12} /></span>
        </div>
      </div>
    </article>
  );
}

function QueueCard({
  job, busy, sampleUrl, onSamples, onSample, onStop, onRetry, onRemove, onApprove, onContinue, onRecover, onDetails,
}: {
  job: TrainingQueueJob;
  busy: string;
  sampleUrl: (path: string) => string;
  onSamples: () => void;
  onSample: (sample: TrainingSample) => void;
  onStop: () => void;
  onRetry: () => void;
  onRemove: () => void;
  onApprove: () => void;
  onContinue: () => void;
  onRecover: () => void;
  onDetails: () => void;
}) {
  const active = ACTIVE_STATUS.includes(job.status);
  const waiting = job.status === 'waiting_approval';
  const samples = job.samples ?? [];
  const artifacts = job.artifacts ?? [];
  const recoverable = ['completed', 'stopped', 'failed', 'interrupted'].includes(job.status);
  const promptCount = job.sample_prompts?.length
    ?? job.sample_prompt.split('\n').filter((line) => line.trim()).length;
  return (
    <article
      className={`${styles.job} ${active ? styles.jobActive : ''} ${waiting ? styles.jobWaiting : ''}`}
      tabIndex={0}
      aria-label={`查看 ${job.name} 训练任务详情`}
      onClick={(event) => {
        const target = event.target as HTMLElement;
        if (target.closest('button,a,input,select,textarea,label')) return;
        onDetails();
      }}
      onKeyDown={(event) => {
        const target = event.target as HTMLElement;
        if (target.closest('button,a,input,select,textarea,label')) return;
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          onDetails();
        }
      }}
    >
      <div className={styles.jobHead}>
        <div className={styles.jobTitle}>
          <Badge tone={job.strategy === 'test' ? 'warn' : 'accent'}>{strategyLabel(job.strategy)}</Badge>
          <strong>{job.name}</strong>
          <span>{job.lora_name}</span>
        </div>
        <Badge tone={toneFor(job.status)} dot>{STATUS_LABEL[job.status]}</Badge>
      </div>
      <div className={styles.jobMeta}>
        <span>{job.family}</span><i />
        <span>{job.epochs} epochs</span><i />
        <span>{job.megapixels} MP</span><i />
        {promptCount ? <><span title={job.sample_prompts?.join('\n') || job.sample_prompt}>{promptCount} prompts</span><i /></> : null}
        <span>{formatDate(job.created)}</span>
        {job.parent_test && <><i /><span>测试通过后的正式训练</span></>}
        {job.strategy === 'continue' && <><i /><span>从上一 run 续训到 {job.epochs} epochs</span></>}
      </div>
      {(active || waiting) && <Progress value={waiting ? 1 : percent(job)} />}
      {job.progress && (active || waiting) && (
        <div className={styles.progressText}>
          {job.progress.epoch != null && <span>epoch {job.progress.epoch}/{job.progress.total_epochs ?? '—'}</span>}
          {job.progress.eta && <span>ETA {job.progress.eta}</span>}
          {job.progress.loss && <span>loss {job.progress.loss}</span>}
        </div>
      )}
      {active && samples.length === 0 && (
        <div className={styles.liveSamples}>
          <span className={styles.liveDot} /> 样例图会在每个 epoch 结束后自动出现在这里
        </div>
      )}
      {Boolean(job.error || job.warnings?.length || job.problems?.length || job.samples_error) && (
        <div className={job.waiting_for_runtime ? styles.jobWaitingRuntime : styles.jobError}>
          {job.error && <span>{job.error}</span>}
          {job.warnings?.map((warning) => <span key={warning}>⚠ {warning}</span>)}
          {job.problems?.map((problem) => <span key={problem}>✕ {problem}</span>)}
          {job.samples_error && <span>⚠ {job.samples_error}</span>}
        </div>
      )}
      {samples.length > 0 && (
        <div className={styles.samples}>
          {samples.slice(0, 5).map((sample) => (
            <button
              key={`${sample.path}:${sample.local ?? ''}`}
              type="button"
              className={styles.sampleThumb}
              aria-label={`查看 ${sample.name} 图片详情`}
              onClick={() => onSample(sample)}
            >
              <img src={sampleUrl(sample.path)} alt={sample.name} loading="lazy" />
            </button>
          ))}
          <button type="button" className={styles.samplesMore} onClick={onSamples}>
            {samples.length} 张样例 · {active ? '实时查看' : '查看'}
          </button>
        </div>
      )}
      {artifacts.length > 0 && (
        <div className={styles.artifacts}>
          <span className={styles.label}>
            {job.strategy === 'test' ? '测试 LoRA' : job.strategy === 'continue' ? '续训 LoRA' : '正式训练 LoRA'}
          </span>
          {artifacts.map((artifact) => (
            <a
              key={artifact.path}
              href={artifact.url}
              download={artifact.name}
              title={`${job.strategy === 'test' ? '测试' : '正式'}训练产物 · ${job.epochs} epochs`}
            >
              <Icon name="download" size={12} />
              <span>{artifact.name}</span>
              <small>{formatBytes(artifact.size)}</small>
            </a>
          ))}
        </div>
      )}
      <div className={styles.jobActions}>
        {waiting && <Button size="sm" variant="accent" icon="check" onClick={onApprove}>通过测试，排正式训练</Button>}
        {active && <Button size="sm" variant="danger" icon="close" onClick={onStop} disabled={busy === `stop:${job.id}`}>停止</Button>}
        {job.strategy !== 'test' && job.status !== 'canceled' && (
          <Button size="sm" icon="refresh" onClick={onContinue} disabled={busy === `continue:${job.id}`}>续训</Button>
        )}
        {['failed', 'blocked', 'stopped', 'interrupted', 'paused'].includes(job.status) && (
          <Button size="sm" icon="refresh" onClick={onRetry} disabled={busy === `retry:${job.id}`}>重试</Button>
        )}
        {samples.length > 0 && <Button size="sm" icon="zoom" onClick={onSamples}>查看样例</Button>}
        <Button size="sm" icon="list" onClick={onDetails}>详情</Button>
        {recoverable && (samples.length === 0 || artifacts.length === 0) && (
          <Button size="sm" icon="download" onClick={onRecover} disabled={busy === `recover:${job.id}`}>
            {busy === `recover:${job.id}` ? '恢复中…' : '恢复产物'}
          </Button>
        )}
        {!active && <Button size="sm" variant="quiet" icon="trash" onClick={onRemove}>移除</Button>}
      </div>
    </article>
  );
}

function SamplesModal({
  job, onClose, onApprove, onSample, sampleUrl,
}: {
  job: TrainingQueueJob | null;
  onClose: () => void;
  onApprove: (job: TrainingQueueJob) => void;
  onSample: (sample: TrainingSample) => void;
  sampleUrl: (path: string) => string;
}) {
  const samples: TrainingSample[] = job?.samples ?? [];
  return (
    <Modal
      open={Boolean(job)}
      wide
      title={job ? `${job.name} · ${job.strategy === 'continue' ? '续训样例' : job.strategy === 'test' ? '测试样例' : '训练样例'}` : '训练样例'}
      onClose={onClose}
      footer={<><Button onClick={onClose}>关闭</Button>{job?.status === 'waiting_approval' && <Button variant="accent" icon="check" onClick={() => onApprove(job)}>通过测试，安排正式训练</Button>}</>}
    >
      {job?.samples_error && <p className={styles.hint}>⚠ {job.samples_error}</p>}
      {samples.length ? (
        <div className={styles.sampleGrid}>
          {samples.map((sample) => (
            <figure
              key={`${sample.path}:${sample.local ?? ''}`}
              role="button"
              tabIndex={0}
              aria-label={`查看 ${sample.name} 图片详情`}
              onClick={() => onSample(sample)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' || event.key === ' ') {
                  event.preventDefault();
                  onSample(sample);
                }
              }}
            >
              <img src={sampleUrl(sample.path)} alt={sample.name} loading="lazy" />
              <figcaption>epoch {sample.epoch ?? '—'} · {sample.prompt || sample.name}</figcaption>
            </figure>
          ))}
        </div>
      ) : <p className={styles.hint}>这个 run 还没有生成样例。</p>}
    </Modal>
  );
}
