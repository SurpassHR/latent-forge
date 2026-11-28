import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useJobs, useJobStream } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { queryKeys } from '../../app/query';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { Button, Checkbox, Field, InspectorSection, Page, PageHeader, Progress, Select, useToast } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import type { DatasetDetail, JobEvent } from '../../api/types';
import styles from './I2iStages.module.css';

type SideChoice = 'both' | 'start' | 'end';

export function I2iCaptionPanel({ name, dataset }: { name: string; dataset: DatasetDetail }) {
  const source = useStudioSource();
  const client = useQueryClient();
  const jobsQuery = useJobs();
  const { pushToast } = useToast();
  const state = dataset.i2i;
  const [side, setSide] = useState<SideChoice>('both');
  const [mode, setMode] = useState(state?.caption_mode || 'long');
  const [force, setForce] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const [progress, setProgress] = useState(0);
  const [logs, setLogs] = useState<string[]>([]);
  const [starting, setStarting] = useState(false);
  const logRef = useRef<HTMLPreElement>(null);
  const activeJob = jobsQuery.data?.find((job) => job.name === name
    && job.kind === 'i2i_caption' && ['queued', 'running'].includes(job.status));
  const currentRunId = runId || activeJob?.id || null;
  const pairs = state?.pairs.length ?? 0;

  useEffect(() => {
    if (activeJob) {
      setRunId(activeJob.id);
      setProgress(activeJob.progress);
    }
  }, [activeJob?.id, activeJob?.progress]);

  useJobStream(currentRunId, (event: JobEvent) => {
    if (event.type === 'log' && event.message) setLogs((current) => [...current.slice(-120), event.message as string]);
    if (event.type === 'progress') setProgress(Number(event.progress ?? event.value ?? 0));
    if (event.type === 'caption_start' || event.type === 'caption_image' || event.type === 'caption_done') {
      const label = event.side === 'start' ? 'start' : event.side === 'end' ? 'end' : '';
      if (event.type === 'caption_image') setLogs((current) => [...current.slice(-120), `${label} ${event.done}/${event.total} ${String(event.file || '')}`]);
    }
    if (event.type === 'done') {
      setProgress(1);
      setRunId(null);
      setLogs((current) => [...current, String(event.message || 'i2i 打标完成')]);
      void client.invalidateQueries({ queryKey: queryKeys.dataset(name) });
      void client.invalidateQueries({ queryKey: queryKeys.datasets });
      void client.invalidateQueries({ queryKey: queryKeys.jobs });
    }
    if (event.type === 'error' && event.message) {
      setRunId(null);
      setLogs((current) => [...current, `错误：${event.message}`]);
      pushToast({ message: event.message as string, tone: 'danger' });
    }
  });

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [logs]);

  const start = async () => {
    if (!state?.finalized) {
      pushToast({ message: '先完成配对并写出 start/end', tone: 'danger' });
      return;
    }
    setStarting(true);
    try {
      const result = await source.startI2iCaption(name, { side, mode, force });
      setRunId(result.job_id);
      setProgress(0);
      setLogs([`已启动 i2i 打标（${side}，${mode}）…`]);
      await client.invalidateQueries({ queryKey: queryKeys.jobs });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法启动打标', tone: 'danger' });
    } finally {
      setStarting(false);
    }
  };

  const inspector = (
    <div className={styles.inspector}>
      <InspectorSection title="打标范围">
        <Field label="Side">
          <Select value={side} onChange={(event) => setSide(event.target.value as SideChoice)}>
            <option value="both">两侧都打标</option>
            <option value="start">仅 START</option>
            <option value="end">仅 END</option>
          </Select>
        </Field>
        <Field label="Caption 模式">
          <Select value={mode} onChange={(event) => setMode(event.target.value)}>
            <option value="long">自然语言 · long</option>
            <option value="casual">口语 · casual</option>
            <option value="booru">Booru 标签</option>
            <option value="sd">SD Prompt</option>
          </Select>
        </Field>
        <Checkbox label="覆盖已有 caption" checked={force} onChange={(event) => setForce(event.target.checked)} />
        <Button variant="primary" icon="caption" onClick={() => void start()} disabled={starting || !state?.finalized}>
          {starting ? '启动中…' : '开始打标'}
        </Button>
      </InspectorSection>
      <InspectorSection title="规则">
        <p className={styles.text}>start/end 都写内容描述；Fizgig Edit LoRA 只把 end caption 写进训练集，start caption 保留在 raw/导出中。</p>
      </InspectorSection>
    </div>
  );

  return (
    <ProjectWorkspace
      name={name}
      stage="caption"
      inspectorTitle="i2i 打标"
      inspectorEyebrow="I2I CAPTION"
      inspector={inspector}
      commandBar={
        <CommandBar
          left={<span className={styles.barMeta}>{pairs} 对 · start {state?.sides.start.captioned ?? 0}/{pairs} · end {state?.sides.end.captioned ?? 0}/{pairs}</span>}
          center={currentRunId ? '打标进行中…' : '两侧内容描述；start caption 只存档'}
          progress={progress}
          actions={<Button size="sm" variant="primary" onClick={() => void start()} disabled={starting || Boolean(currentRunId) || !state?.finalized}>开始打标</Button>}
        />
      }
    >
      <Page>
        <PageHeader
          kicker="I2I · CAPTION"
          title={name}
          description="start 与 end 都跑 JoyCaption 内容描述；Edit 指令不写入 caption。"
        />
        <div className={styles.stats}>
          <div className={styles.stat}><b>{pairs}</b><span>配对</span></div>
          <div className={styles.stat}><b>{state?.sides.start.captioned ?? 0}/{pairs}</b><span>START 已打标</span></div>
          <div className={styles.stat}><b>{state?.sides.end.captioned ?? 0}/{pairs}</b><span>END 已打标</span></div>
          <div className={styles.stat}><b>{Math.round(progress * 100)}%</b><span>当前进度</span></div>
        </div>
        <div className={styles.sideGrid}>
          {(['start', 'end'] as const).map((sideName) => {
            const sideState = state?.sides[sideName];
            const done = sideState?.captioned ?? 0;
            const total = Math.max(1, sideState?.finalized ?? 0);
            return (
              <section className={styles.sideCard} key={sideName}>
                <div className={styles.sideHead}>
                  <strong>{sideName.toUpperCase()}</strong>
                  <span>{done}/{sideState?.finalized ?? 0} 已打标</span>
                </div>
                <Progress value={done / total} />
                <p className={styles.text}>{sideName === 'start' ? '原图侧：内容描述只存档，不进入 Fizgig 训练 caption。' : '编辑侧：内容描述会写进 data/dataset 的 .txt，是 Fizgig 的训练 caption。'}</p>
              </section>
            );
          })}
        </div>
        <pre className={styles.log} ref={logRef}>{logs.length ? logs.join('\n') : '等待打标…'}</pre>
      </Page>
    </ProjectWorkspace>
  );
}
