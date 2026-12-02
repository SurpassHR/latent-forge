import { Badge, Button, Icon, Modal, Progress } from '@xmsthc/studio-ui';
import type { ModalRuntimeStatus, TrainingQueueJob, TrainingSample } from '../../api/types';
import { groupSamplesByPrompt } from './samplePrompt';
import styles from './TrainingJobDetailModal.module.css';

function formatDate(ts?: number | null) {
  if (!ts) return '—';
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
  }).format(new Date(ts * 1000));
}

function formatDuration(seconds?: number | null) {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return '—';
  const total = Math.round(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const rest = total % 60;
  if (hours) return `${hours} 小时 ${minutes} 分 ${rest} 秒`;
  if (minutes) return `${minutes} 分 ${rest} 秒`;
  return `${rest} 秒`;
}

function span(start?: number | null, end?: number | null, now = Date.now() / 1000) {
  if (!start) return null;
  return Math.max(0, (end || now) - start);
}

function speedText(speed?: string) {
  const raw = String(speed || '').trim();
  if (!raw) return '—';
  const seconds = /([\d.]+)\s*s\s*\/\s*it/i.exec(raw);
  if (seconds) {
    const value = Number(seconds[1]);
    return `${raw} · ${value > 0 ? (1 / value).toFixed(2) : '—'} it/s`;
  }
  return raw;
}

function strategyLabel(strategy: TrainingQueueJob['strategy']) {
  if (strategy === 'test') return '测试训练';
  if (strategy === 'continue') return '续训';
  return '正式训练';
}

function statusLabel(status: TrainingQueueJob['status']) {
  return ({
    queued: '排队中', uploading: '上传中', starting: '启动中', running: '训练中',
    waiting_approval: '待确认', completed: '已完成', approved: '已通过',
    failed: '失败', blocked: '待处理', stopped: '已停止', canceled: '已取消',
    paused: '已暂停', interrupted: '已中断',
  } as const)[status] || status;
}

function modalPhaseLabel(phase?: string) {
  return ({
    unconfigured: '未配置', stopped: '已停止', preparing: '准备中', deploying: '部署中',
    starting_fizgig: '启动 Fizgig', ready: '已就绪', stopping: '停止中', error: '错误',
  } as Record<string, string>)[phase || ''] || phase || '状态未知';
}

function badgeTone(job: TrainingQueueJob): 'accent' | 'warn' | 'danger' | 'default' {
  if (['running', 'starting', 'uploading', 'completed'].includes(job.status)) return 'accent';
  if (job.status === 'waiting_approval') return 'warn';
  if (['failed', 'blocked', 'interrupted'].includes(job.status)) return 'danger';
  return 'default';
}

export function TrainingJobDetailModal({
  job,
  runtime,
  sampleUrl,
  onClose,
  onSamples,
  onSample,
}: {
  job: TrainingQueueJob | null;
  runtime?: ModalRuntimeStatus;
  sampleUrl: (path: string) => string;
  onClose: () => void;
  onSamples?: () => void;
  onSample?: (sample: TrainingSample) => void;
}) {
  if (!job) return null;
  const run = job.run;
  const progress = job.progress;
  const now = Date.now() / 1000;
  const runStarted = run?.started_at ?? job.started;
  const trainStarted = run?.training_at ?? null;
  const ended = run?.ended_at ?? job.ended;
  const running = ['uploading', 'starting', 'running'].includes(job.status);
  const trainDuration = span(trainStarted, ended, now);
  const totalDuration = span(job.created, ended, now);
  const setupDuration = span(runStarted, trainStarted, now);
  const waitDuration = span(job.created, runStarted, now);
  const modalBoot = runtime?.started_at && runtime?.ready_at
    ? Math.max(0, runtime.ready_at - runtime.started_at) : null;
  const samples = job.samples ?? [];
  const sampleGroups = groupSamplesByPrompt(samples, job.sample_prompts);
  const artifacts = job.artifacts ?? [];
  const hfLoras = (job.backup?.paths ?? []).filter((path) => path.includes('/loras/'));

  return (
    <Modal
      open
      wide
      title="训练任务详情"
      onClose={onClose}
      footer={(
        <>
          <Button onClick={onClose}>关闭</Button>
          {samples.length > 0 && onSamples && (
            <Button icon="zoom" onClick={onSamples}>查看全部 {samples.length} 张样例</Button>
          )}
        </>
      )}
    >
      <div className={styles.detail}>
        <header className={styles.hero}>
          <div>
            <span className={styles.kicker}>{strategyLabel(job.strategy)} · {job.family}</span>
            <h3>{job.name}</h3>
            <p><Icon name="sparkles" size={13} /> {job.lora_name}</p>
          </div>
          <div className={styles.heroBadges}>
            <Badge tone={badgeTone(job)} dot>{statusLabel(job.status)}</Badge>
            <span>{job.epochs} epochs · {job.megapixels} MP</span>
          </div>
        </header>

        <section className={styles.progressBox}>
          <div className={styles.progressHead}>
            <span>训练进度</span>
            <strong>{Math.round((progress?.percent ?? 0) * 10) / 10}%</strong>
          </div>
          <Progress value={Math.max(0, Math.min(1, (progress?.percent ?? 0) / 100))} />
          <div className={styles.progressGrid}>
            <Fact label="Epoch" value={progress?.epoch != null ? `${progress.epoch}/${progress.total_epochs ?? job.epochs}` : '—'} />
            <Fact label="Step" value={progress?.step != null ? `${progress.step}/${progress.total_steps ?? '—'}` : '—'} />
            <Fact label="速度" value={speedText(progress?.speed)} />
            <Fact label="Loss" value={progress?.loss || '—'} />
            <Fact label="ETA" value={progress?.eta || (running ? '计算中' : '—')} />
            <Fact label="LR" value={progress?.lr || '—'} />
          </div>
        </section>

        <section className={styles.timelineBox}>
          <div className={styles.sectionHead}><span>时间线</span><span>{running ? '实时更新' : statusLabel(job.status)}</span></div>
          <div className={styles.timelineGrid}>
            <TimelineItem label="加入队列" value={formatDate(job.created)} />
            <TimelineItem label="Fizgig run 开始" value={formatDate(runStarted)} />
            <TimelineItem label="训练开始" value={formatDate(trainStarted)} />
            <TimelineItem label={running ? '已运行' : '结束'} value={running ? formatDuration(trainDuration) : formatDate(ended)} />
            <TimelineItem label="训练耗时" value={formatDuration(trainDuration)} />
            <TimelineItem label="总耗时" value={formatDuration(totalDuration)} />
            <TimelineItem label="启动到训练" value={formatDuration(setupDuration)} />
            <TimelineItem label="排队等待" value={formatDuration(waitDuration)} />
          </div>
        </section>

        <section className={styles.metaBox}>
          <div className={styles.sectionHead}>
            <span>运行信息</span>
            <span>{runtime?.phase ? `Modal ${modalPhaseLabel(runtime.phase)}` : 'Modal 状态未知'}</span>
          </div>
          <div className={styles.metaGrid}>
            <Fact label="Modal 最近启动耗时" value={formatDuration(modalBoot)} wide />
            <Fact label="Modal 就绪时间" value={formatDate(runtime?.ready_at)} wide />
            <Fact label="Fizgig run ID" value={run?.history_id || job.fizgig_run_id || '—'} wide />
            <Fact label="训练系列" value={job.family} />
            <Fact label="目标 LoRA" value={job.target_lora || job.lora_name} />
            <Fact label="输出目录" value={run?.output_dir || '—'} wide />
            <Fact label="图片文件夹" value={run?.image_folder || '—'} wide />
          </div>
        </section>

        {(samples.length > 0 || artifacts.length > 0 || hfLoras.length > 0) && (
          <section className={styles.outputsBox}>
            <div className={styles.sectionHead}>
              <span>产物</span>
              <span>{samples.length} 张样例 · {hfLoras.length || artifacts.length} 个 LoRA 文件</span>
            </div>
            {samples.length > 0 && (
              <div className={styles.promptSampleGroups}>
                {sampleGroups.map((group, groupIndex) => (
                  <section className={styles.promptSampleGroup} key={group.key}>
                    <div className={styles.promptSampleHead}>
                      <span>PROMPT {String(group.index == null ? groupIndex + 1 : group.index + 1).padStart(2, '0')}</span>
                      <p title={group.prompt}>{group.prompt}</p>
                      <small>{group.samples.length}</small>
                    </div>
                    <div className={styles.sampleStrip}>
                      {group.samples.slice(0, 8).map((sample) => (
                        <figure
                          key={`${sample.path}:${sample.local ?? ''}`}
                          role="button"
                          tabIndex={0}
                          aria-label={`查看 ${sample.name} 图片详情`}
                          onClick={() => onSample?.(sample)}
                          onKeyDown={(event) => {
                            if (event.key === 'Enter' || event.key === ' ') {
                              event.preventDefault();
                              onSample?.(sample);
                            }
                          }}
                        >
                          <img src={sampleUrl(sample.path)} alt={sample.name} loading="lazy" />
                          <figcaption>epoch {sample.epoch ?? '—'}</figcaption>
                        </figure>
                      ))}
                      {group.samples.length > 8 && <span>+{group.samples.length - 8}</span>}
                    </div>
                  </section>
                ))}
              </div>
            )}
            {hfLoras.length > 0 && job.backup?.repo ? (
              <div className={styles.artifacts}>
                <a
                  href={'https://huggingface.co/' + job.backup.repo}
                  target="_blank"
                  rel="noreferrer"
                >
                  <Icon name="download" size={13} />
                  <span>Hugging Face 归档 · {hfLoras.length} 个 LoRA</span>
                </a>
              </div>
            ) : artifacts.length > 0 ? (
              <div className={styles.artifacts}>
                {artifacts.map((artifact) => (
                  <a key={artifact.path} href={artifact.url} download={artifact.name}>
                    <Icon name="download" size={13} />
                    <span>{artifact.name}</span>
                    <small>{artifact.size ? `${(artifact.size / (1 << 20)).toFixed(0)} MB` : ''}</small>
                  </a>
                ))}
              </div>
            ) : null}
          </section>
        )}

        {(job.error || job.warnings?.length || job.problems?.length || job.samples_error) && (
          <section className={styles.messagesBox}>
            <div className={styles.sectionHead}><span>诊断</span><span>错误与警告</span></div>
            {job.error && <p className={styles.error}>{job.error}</p>}
            {job.warnings?.map((warning) => <p key={warning} className={styles.warning}>⚠ {warning}</p>)}
            {job.problems?.map((problem) => <p key={problem} className={styles.error}>✕ {problem}</p>)}
            {job.samples_error && <p className={styles.warning}>⚠ {job.samples_error}</p>}
          </section>
        )}
      </div>
    </Modal>
  );
}

function Fact({ label, value, wide = false }: { label: string; value: string; wide?: boolean }) {
  return <div className={wide ? styles.factWide : styles.fact}><span>{label}</span><strong>{value}</strong></div>;
}

function TimelineItem({ label, value }: { label: string; value: string }) {
  return <div className={styles.timelineItem}><span>{label}</span><strong>{value}</strong></div>;
}
