import { useEffect, useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useDatasets, useFizgig, useServerStatus, useTrainingQueue } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { AppShell } from '../../components/AppShell';
import { Badge, Button, EmptyState, Field, Progress, Select } from '../../components/ui';
import { CommandBar } from '../../components/CommandBar';
import { ConfirmDialog, Modal } from '../../components/Modal';
import { FizgigConnectionModal } from '../../components/FizgigConnectionModal';
import { useStudioStore } from '../../store/studio';
import { formatDate, nextProjectStage } from '../../lib/project';
import type {
  FizgigConnectionInput, TrainingQueueJob, TrainingQueueStatus, TrainingSample,
} from '../../api/types';
import styles from './TrainingQueuePage.module.css';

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

function toneFor(status: TrainingQueueStatus) {
  if (['running', 'starting', 'uploading', 'completed'].includes(status)) return 'accent' as const;
  if (status === 'waiting_approval') return 'warn' as const;
  if (['failed', 'blocked', 'interrupted'].includes(status)) return 'danger' as const;
  return 'default' as const;
}

function percent(job: TrainingQueueJob) {
  return Math.min(1, Math.max(0, (job.progress?.percent ?? 0) / 100));
}

export function TrainingQueuePage() {
  const source = useStudioSource();
  const client = useQueryClient();
  const navigate = useWorkspaceNavigate();
  const queueQuery = useTrainingQueue();
  const fizgigQuery = useFizgig();
  const datasetsQuery = useDatasets();
  const serverQuery = useServerStatus();
  const pushToast = useStudioStore((state) => state.pushToast);
  const queue = queueQuery.data;
  const fizgig = fizgigQuery.data;
  const jobs = useMemo(
    () => [...(queue?.jobs ?? [])].sort((a, b) => (RANK[a.status] ?? 99) - (RANK[b.status] ?? 99) || b.created - a.created),
    [queue?.jobs],
  );
  const [connectOpen, setConnectOpen] = useState(false);
  const [sampleJob, setSampleJob] = useState<TrainingQueueJob | null>(null);
  const [approveJob, setApproveJob] = useState<TrainingQueueJob | null>(null);
  const [removeJob, setRemoveJob] = useState<TrainingQueueJob | null>(null);
  const [approveEpochs, setApproveEpochs] = useState(12);
  const [approveMegapixels, setApproveMegapixels] = useState('1.0');
  const [busy, setBusy] = useState('');

  useEffect(() => {
    if (!approveJob) return;
    setApproveEpochs(approveJob.formal_epochs || 12);
    setApproveMegapixels(approveJob.formal_megapixels || '1.0');
  }, [approveJob]);

  const refresh = async () => {
    await Promise.all([
      client.invalidateQueries({ queryKey: queryKeys.trainingQueue }),
      client.invalidateQueries({ queryKey: queryKeys.fizgig }),
    ]);
  };

  const saveConnection = async (input: FizgigConnectionInput) => {
    const state = await source.saveFizgig(input);
    client.setQueryData(queryKeys.fizgig, state);
    pushToast({ message: state.connected ? 'Fizgig 已连接' : state.detail, tone: state.connected ? 'success' : 'danger' });
    return state;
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

  const active = queue?.active ?? jobs.find((job) => ACTIVE_STATUS.includes(job.status)) ?? null;
  const counts = queue?.counts ?? {};
  const finished = (counts.completed ?? 0) + (counts.approved ?? 0) + (counts.failed ?? 0) + (counts.stopped ?? 0);

  const inspector = (
    <div className={styles.inspector}>
      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <span className={styles.label}>FIZGIG 连接</span>
          <Badge tone={fizgig?.connected ? 'accent' : 'warn'} dot>{fizgig?.connected ? '在线' : '未连接'}</Badge>
        </div>
        <div className={styles.connection}>{fizgig?.url || '尚未配置'}</div>
        <p className={styles.hint}>{fizgig?.detail || '连接 Modal Fizgig 后才能启动队列。'}</p>
        <Button size="sm" icon="server" onClick={() => setConnectOpen(true)}>连接设置</Button>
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
        <span className={styles.label}>队列概览</span>
        <div className={styles.facts}>
          <div><span>运行中</span><strong>{ACTIVE_STATUS.reduce((sum, status) => sum + (counts[status as TrainingQueueStatus] ?? 0), 0)}</strong></div>
          <div><span>待确认</span><strong>{counts.waiting_approval ?? 0}</strong></div>
          <div><span>排队</span><strong>{counts.queued ?? 0}</strong></div>
          <div><span>已结束</span><strong>{finished}</strong></div>
        </div>
      </section>
    </div>
  );

  return (
    <>
      <AppShell
        activeStage="queue"
        serverOnline={Boolean(serverQuery.data?.running)}
        statusText={fizgig?.detail || '训练队列'}
        navState={{ queue: { badge: jobs.length, status: active ? 'active' : jobs.length ? 'attention' : 'idle' } }}
        onNavigate={(stage) => {
          if (stage === 'library') navigate('/library');
          else if (stage === 'collect') navigate('/collect');
          else if (stage === 'queue') navigate('/train');
        }}
        onOpenProject={(project) => {
          const summary = datasetsQuery.data?.find((item) => item.name === project);
          navigate(`/project/${encodeURIComponent(project)}/${summary ? nextProjectStage(summary) : 'train'}`);
        }}
        datasets={datasetsQuery.data ?? []}
        inspectorTitle="训练队列"
        inspectorEyebrow="GLOBAL TRAIN"
        inspector={inspector}
        commandBar={
          <CommandBar
            left={<span className={styles.barMeta}>{jobs.length} 个队列项 · {datasetsQuery.data?.length ?? 0} 个数据集</span>}
            center={<span>{active ? `${active.name} · ${STATUS_LABEL[active.status]}` : '队列空闲'}</span>}
            progress={active ? percent(active) : undefined}
            actions={
              <>
                <Button icon="refresh" onClick={refresh} disabled={queueQuery.isFetching}>刷新</Button>
                <Button icon="library" onClick={() => navigate('/library')}>选择数据集</Button>
              </>
            }
          />
        }
      >
        <div className={styles.page}>
          <div className={styles.pageHeader}>
            <div>
              <span className={styles.kicker}>GLOBAL TRAINING QUEUE</span>
              <h1>训练队列</h1>
              <p>所有数据集的测试与正式训练共享一个 GPU 队列。先低分辨率看样例，确认后再排正式训练。</p>
            </div>
            <div className={styles.headerStatus}>
              <Badge tone={active ? 'accent' : 'warn'} dot>{active ? 'GPU 训练中' : '队列空闲'}</Badge>
              {fizgig?.stats?.device_name && <span className={styles.device}>{fizgig.stats.device_name}</span>}
            </div>
          </div>

          <div className={styles.metrics}>
            <div><span>运行中</span><strong>{ACTIVE_STATUS.reduce((sum, status) => sum + (counts[status as TrainingQueueStatus] ?? 0), 0)}</strong></div>
            <div><span>待确认</span><strong>{counts.waiting_approval ?? 0}</strong></div>
            <div><span>排队中</span><strong>{counts.queued ?? 0}</strong></div>
            <div><span>已结束</span><strong>{finished}</strong></div>
          </div>

          {queueQuery.isLoading ? (
            <div className={styles.loading}>正在读取训练队列…</div>
          ) : queueQuery.isError ? (
            <EmptyState icon="warning" title="无法读取训练队列" action={<Button onClick={() => queueQuery.refetch()}>重试</Button>}>
              {queueQuery.error instanceof Error ? queueQuery.error.message : '服务端没有返回队列数据。'}
            </EmptyState>
          ) : jobs.length === 0 ? (
            <EmptyState icon="play" title="训练队列还是空的" action={<Button variant="accent" onClick={() => navigate('/library')}>从数据集开始</Button>}>
              在项目的「训练」页把数据集加入队列；测试完成后再回到这里确认正式训练。
            </EmptyState>
          ) : (
            <div className={styles.jobs}>
              {jobs.map((job) => (
                <QueueCard
                  key={job.id}
                  job={job}
                  busy={busy}
                  sampleUrl={(path) => source.trainingSampleUrl(job.id, path)}
                  onSamples={() => setSampleJob(job)}
                  onStop={() => void stop(job)}
                  onRetry={() => void retry(job)}
                  onRemove={() => setRemoveJob(job)}
                  onApprove={() => setApproveJob(job)}
                />
              ))}
            </div>
          )}
        </div>
      </AppShell>

      <FizgigConnectionModal
        open={connectOpen}
        initial={fizgig}
        onClose={() => setConnectOpen(false)}
        onSave={saveConnection}
      />

      <SamplesModal job={sampleJob} onClose={() => setSampleJob(null)} onApprove={(job) => { setSampleJob(null); setApproveJob(job); }} sampleUrl={(path) => sampleJob ? source.trainingSampleUrl(sampleJob.id, path) : ''} />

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
              <input className={styles.input} type="number" min={1} max={100} value={approveEpochs} onChange={(event) => setApproveEpochs(Math.max(1, Number(event.target.value) || 1))} />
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

function QueueCard({
  job, busy, sampleUrl, onSamples, onStop, onRetry, onRemove, onApprove,
}: {
  job: TrainingQueueJob;
  busy: string;
  sampleUrl: (path: string) => string;
  onSamples: () => void;
  onStop: () => void;
  onRetry: () => void;
  onRemove: () => void;
  onApprove: () => void;
}) {
  const active = ACTIVE_STATUS.includes(job.status);
  const waiting = job.status === 'waiting_approval';
  const samples = job.samples ?? [];
  return (
    <article className={`${styles.job} ${active ? styles.jobActive : ''} ${waiting ? styles.jobWaiting : ''}`}>
      <div className={styles.jobHead}>
        <div className={styles.jobTitle}>
          <Badge tone={job.strategy === 'test' ? 'warn' : 'accent'}>{job.strategy === 'test' ? '测试' : '正式'}</Badge>
          <strong>{job.name}</strong>
          <span>{job.lora_name}</span>
        </div>
        <Badge tone={toneFor(job.status)} dot>{STATUS_LABEL[job.status]}</Badge>
      </div>
      <div className={styles.jobMeta}>
        <span>{job.family}</span><i />
        <span>{job.epochs} epochs</span><i />
        <span>{job.megapixels} MP</span><i />
        <span>{formatDate(job.created)}</span>
        {job.parent_test && <><i /><span>测试通过后的正式训练</span></>}
      </div>
      {(active || waiting) && <Progress value={waiting ? 1 : percent(job)} />}
      {job.progress && (active || waiting) && (
        <div className={styles.progressText}>
          {job.progress.epoch != null && <span>epoch {job.progress.epoch}/{job.progress.total_epochs ?? '—'}</span>}
          {job.progress.eta && <span>ETA {job.progress.eta}</span>}
          {job.progress.loss && <span>loss {job.progress.loss}</span>}
        </div>
      )}
      {Boolean(job.error || job.warnings?.length || job.problems?.length) && (
        <div className={styles.jobError}>
          {job.error && <span>{job.error}</span>}
          {job.warnings?.map((warning) => <span key={warning}>⚠ {warning}</span>)}
          {job.problems?.map((problem) => <span key={problem}>✕ {problem}</span>)}
        </div>
      )}
      {samples.length > 0 && (
        <button type="button" className={styles.samples} onClick={onSamples}>
          {samples.slice(0, 5).map((sample) => (
            <img key={sample.path} src={sampleUrl(sample.path)} alt={sample.name} loading="lazy" />
          ))}
          <span>{samples.length} 张样例 · 查看</span>
        </button>
      )}
      <div className={styles.jobActions}>
        {waiting && <Button size="sm" variant="accent" icon="check" onClick={onApprove}>通过测试，排正式训练</Button>}
        {active && <Button size="sm" variant="danger" icon="close" onClick={onStop} disabled={busy === `stop:${job.id}`}>停止</Button>}
        {['failed', 'blocked', 'stopped', 'interrupted', 'paused'].includes(job.status) && (
          <Button size="sm" icon="refresh" onClick={onRetry} disabled={busy === `retry:${job.id}`}>重试</Button>
        )}
        {samples.length > 0 && <Button size="sm" icon="zoom" onClick={onSamples}>查看样例</Button>}
        {!active && <Button size="sm" variant="quiet" icon="trash" onClick={onRemove}>移除</Button>}
      </div>
    </article>
  );
}

function SamplesModal({
  job, onClose, onApprove, sampleUrl,
}: {
  job: TrainingQueueJob | null;
  onClose: () => void;
  onApprove: (job: TrainingQueueJob) => void;
  sampleUrl: (path: string) => string;
}) {
  const samples: TrainingSample[] = job?.samples ?? [];
  return (
    <Modal
      open={Boolean(job)}
      wide
      title={job ? `${job.name} · ${job.strategy === 'test' ? '测试样例' : '训练样例'}` : '训练样例'}
      onClose={onClose}
      footer={<><Button onClick={onClose}>关闭</Button>{job?.status === 'waiting_approval' && <Button variant="accent" icon="check" onClick={() => onApprove(job)}>通过测试，安排正式训练</Button>}</>}
    >
      {samples.length ? (
        <div className={styles.sampleGrid}>
          {samples.map((sample) => (
            <figure key={sample.path}>
              <img src={sampleUrl(sample.path)} alt={sample.name} loading="lazy" />
              <figcaption>epoch {sample.epoch ?? '—'} · {sample.prompt || sample.name}</figcaption>
            </figure>
          ))}
        </div>
      ) : <p className={styles.hint}>这个 run 还没有生成样例。</p>}
    </Modal>
  );
}
