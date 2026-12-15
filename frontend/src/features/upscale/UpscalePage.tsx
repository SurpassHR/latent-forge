import { useEffect, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useDataset, useJobStream, useJobs, usePresets } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { Badge, Button, Checkbox, Page, PageHeader, Progress, Select } from '@xmsthc/studio-ui';
import { InspectorSection } from '@xmsthc/studio-ui';
import { Icon } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import { useToast } from '@xmsthc/studio-ui';
import { LightboxImage } from '../../components/LightboxImage';
import { Thumbnail } from '../../components/Thumbnail';
import { ProcessingOverlay } from '../../components/AuroraField';
import { openWorkspaceSettings } from '../../app/workspaceSettings';
import styles from './UpscalePage.module.css';

interface UpscaleResult {
  file: string;
  url: string;
  status: 'ok' | 'cached' | 'failed';
  size?: [number, number] | null;
  seconds?: number;
  v?: number;
}

export function UpscalePage() {
  const { name = '' } = useParams();
  const navigate = useWorkspaceNavigate();
  const source = useStudioSource();
  const client = useQueryClient();
  const datasetQuery = useDataset(name);
  const presetsQuery = usePresets();
  const configQuery = useQuery({
    queryKey: queryKeys.comfyConfig,
    queryFn: () => source.getComfyConfig(),
    retry: 0,
  });
  const jobsQuery = useJobs();
  const { pushToast } = useToast();
  const [preset, setPreset] = useState('');
  const [force, setForce] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const [progress, setProgress] = useState(0);
  const [logs, setLogs] = useState<string[]>([]);
  const [results, setResults] = useState<UpscaleResult[]>([]);
  const [starting, setStarting] = useState(false);
  const [revealing, setRevealing] = useState<{ file: string; startedAt: number } | null>(null);
  const dataset = datasetQuery.data;
  const statusQuery = useQuery({
    queryKey: queryKeys.upscale(name),
    queryFn: () => source.getUpscaleStatus(name),
    enabled: Boolean(name),
    retry: 0,
  });
  const activeJob = jobsQuery.data?.find((job) => job.name === name && job.kind === 'upscale' && ['queued', 'running'].includes(job.status));
  const currentRunId = runId || activeJob?.id || null;
  const status = statusQuery.data;

  useEffect(() => {
    const datasetPreset = dataset?.preset || (dataset?.cfg?.preset as string | undefined) || '';
    if (datasetPreset) setPreset((current) => current || datasetPreset);
  }, [dataset?.preset, dataset?.cfg?.preset]);

  useEffect(() => {
    if (!activeJob) return;
    setRunId(activeJob.id);
    setProgress(activeJob.progress);
  }, [activeJob?.id, activeJob?.progress]);

  useJobStream(currentRunId, (event) => {
    if (event.type === 'upscale_start') setResults([]);
    if (event.type === 'upscale_image' && event.file) {
      const size = Array.isArray(event.size) && event.size.length === 2
        ? [Number(event.size[0]), Number(event.size[1])] as [number, number]
        : null;
      const result: UpscaleResult = {
        file: String(event.file),
        url: String(event.url || ''),
        status: event.status === 'failed' ? 'failed' : event.status === 'cached' ? 'cached' : 'ok',
        size,
        seconds: typeof event.seconds === 'number' ? event.seconds : undefined,
        v: typeof event.v === 'number' ? event.v : undefined,
      };
      setResults((current) => [...current.filter((item) => item.file !== result.file), result]);
    }
    if (event.type === 'log' && event.message) setLogs((current) => [...current.slice(-80), event.message as string]);
    if (event.type === 'progress') setProgress(Number(event.progress ?? event.value ?? 0));
    if (event.type === 'done' || event.type === 'upscale_done') {
      setProgress(1);
      setRunId(null);
      void client.invalidateQueries({ queryKey: queryKeys.upscale(name) });
      void client.invalidateQueries({ queryKey: queryKeys.jobs });
    }
    if (event.type === 'error' && event.message) {
      setRunId(null);
      setLogs((current) => [...current, `错误：${event.message}`]);
      pushToast({ message: event.message as string, tone: 'danger' });
    }
  });

  const start = async () => {
    setStarting(true);
    try {
      const result = await source.startUpscale(name, {
        preset: preset || undefined,
        base_url: configQuery.data?.url || undefined,
        workflow: configQuery.data?.workflow || undefined,
        force,
      });
      setRunId(result.job_id);
      setProgress(0);
      setResults([]);
      setLogs(['已提交等比放大批次…']);
      await client.invalidateQueries({ queryKey: queryKeys.jobs });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法启动放大', tone: 'danger' });
    } finally {
      setStarting(false);
    }
  };

  const total = status?.total ?? dataset?.items.length ?? 0;
  const done = status?.hr_src_files ?? status?.hr_files ?? 0;
  const needed = status?.needed ?? 0;
  const pending = status?.pending ?? 0;
  const coverage = total ? done / total : 0;
  const displayResults: UpscaleResult[] = results.length
    ? results
    : (status?.files ?? []).map((file) => ({
      file,
      url: `/data/raw/${encodeURIComponent(name)}/${status?.hr_variant === 'hr' ? '_hr' : '_hr_src'}/${encodeURIComponent(file)}`,
      status: 'cached' as const,
    }));
  const visualItems = dataset?.items ?? [];
  const completedFiles = new Set([
    ...displayResults.filter((result) => result.status !== 'failed').map((result) => result.file),
    ...(status?.files ?? []),
  ]);
  const actualProcessing = currentRunId
    ? visualItems.find((item) => !completedFiles.has(item.file)) ?? null
    : null;
  const processingItem = actualProcessing;
  const lastProcessing = useRef<string | null>(null);

  useEffect(() => {
    const current = processingItem?.file ?? null;
    const previous = lastProcessing.current;
    if (previous && previous !== current) {
      setRevealing({ file: previous, startedAt: performance.now() });
      const timer = window.setTimeout(() => {
        setRevealing((value) => value?.file === previous ? null : value);
      }, 1000);
      lastProcessing.current = current;
      return () => window.clearTimeout(timer);
    }
    lastProcessing.current = current;
  }, [processingItem?.file]);
  return (
    <ProjectWorkspace
      name={name}
      stage="upscale"
      inspectorTitle="放大设置"
      inspectorEyebrow="UPSCALE"
      inspector={
        <div className={styles.inspector}>
          <InspectorSection>
            <span className={styles.inspectorLabel}>训练底座</span>
            <Select value={preset} onChange={(event) => setPreset(event.target.value)}>
              <option value="">沿用数据集记录</option>
              {presetsQuery.data?.presets.map((entry) => <option key={entry.id} value={entry.id}>{entry.label}</option>)}
            </Select>
            <p>门控只在短边低于目标时提交，不放大已经足够大的图。</p>
          </InspectorSection>
          <InspectorSection>
            <span className={styles.inspectorLabel}>放大后端</span>
            <p>{configQuery.data?.url || '尚未配置 ComfyUI'}</p>
            <p>
              {configQuery.data?.workflow ? `自定义工作流：${configQuery.data.workflow}` : '内置 SeedVR2 工作流'}
              {' · '}短边上限 {configQuery.data?.max_short_edge || 1280}px
            </p>
            <Button size="sm" icon="server" onClick={() => openWorkspaceSettings('upscale')}>打开放大后端设置</Button>
          </InspectorSection>
          <InspectorSection>
            <span className={styles.inspectorLabel}>运行选项</span>
            <Checkbox label="强制处理已放大的图" checked={force} onChange={(event) => setForce(event.target.checked)} />
          </InspectorSection>
          <InspectorSection>
            <span className={styles.inspectorLabel}>注意</span>
            <p>产物写入 `_hr/`，不会覆盖原图。完成后回到“组装与导出”重建，训练集才会使用新像素。</p>
          </InspectorSection>
        </div>
      }
      commandBar={
        <CommandBar
          left={<span className={styles.barMeta}>{total} 张 · {done} 已有高清版</span>}
          center={<span>{needed ? `${needed} 张达到放大门控 · ${pending} 待处理` : '没有需要放大的图片'}</span>}
          progress={currentRunId ? progress : coverage}
          actions={
            <>
              <Button icon="refresh" onClick={() => statusQuery.refetch()}>刷新状态</Button>
              {currentRunId ? (
                <Button variant="primary" disabled>{Math.round(progress * 100)}% · 放大中</Button>
              ) : (
                <Button variant="primary" icon="upscale" onClick={start} disabled={starting || pending === 0}>{starting ? '正在提交…' : '开始等比放大'}</Button>
              )}
              <Button variant="accent" icon="crop" onClick={() => navigate(`/project/${encodeURIComponent(name)}/crop`)}>去裁剪</Button>
            </>
          }
        />
      }
    >
      <Page>
        <PageHeader
          kicker="UPSCALE / SEEDVR2"
          title="等比放大"
          description="只处理短边不足训练底座的图片。Studio 把图片交给 Modal T4 上的 headless SeedVR2，输出写入 _hr_src，等待裁剪。"
          actions={<Badge tone={needed ? 'warn' : 'accent'} dot>{needed ? `${needed} 张待处理` : '无需放大'}</Badge>}
        />

        <div className={styles.summaryGrid}>
          <SummaryCard label="图片总数" value={total} />
          <SummaryCard label="已达门控" value={needed} tone="warn" />
          <SummaryCard label="高清产物" value={done} tone="accent" />
          <SummaryCard label="失败项" value={status?.failures.length ?? 0} tone="danger" />
        </div>

        <section className={styles.previewPanel}>
          <div className={styles.previewHead}>
            <div><span className={styles.inspectorLabel}>UPSCALE QUEUE</span><strong>待放大图像</strong></div>
            <span>{visualItems.length} 张 · {completedFiles.size} 已完成</span>
          </div>
          <div className={styles.queueGrid}>
            {visualItems.map((item, index) => {
              const result = displayResults.find((entry) => entry.file === item.file);
              const active = processingItem?.file === item.file;
              const reveal = revealing?.file === item.file;
              const complete = completedFiles.has(item.file);
              return (
                <figure key={item.file} className={`${styles.queueCard} ${active ? styles.queueActive : ''} ${complete ? styles.queueDone : ''} ${reveal ? styles.queueReveal : ''}`}>
                  <LightboxImage
                    className={styles.queueImage}
                    src={item.url}
                    thumb={source.thumbUrl(item.url, dataset?.mtime, 360)}
                    alt={item.file}
                  >
                    {(active || reveal) && (
                      <ProcessingOverlay veil={active} fadeOutAt={reveal ? revealing?.startedAt : undefined} />
                    )}
                  </LightboxImage>
                  <figcaption>
                    <span>{String(index + 1).padStart(3, '0')}</span>
                    <strong>{result?.status === 'failed' ? '失败' : active ? '处理中' : complete ? '已完成' : '待处理'}</strong>
                  </figcaption>
                </figure>
              );
            })}
            {!visualItems.length && <div className={styles.queueEmpty}>没有可展示的图片。</div>}
          </div>
        </section>

        <div className={styles.statusPanel}>
          <div className={styles.statusHead}>
            <div><span className={styles.inspectorLabel}>放大覆盖</span><strong>{Math.round(coverage * 100)}%</strong></div>
            <Progress value={coverage} />
            {currentRunId && <span className={styles.runningDot}>运行中 · {Math.round(progress * 100)}%</span>}
          </div>
          {statusQuery.isError ? (
            <div className={styles.emptyState}>
              <Icon name="warning" size={18} />
              <span>{statusQuery.error instanceof Error ? statusQuery.error.message : '无法读取放大状态'}</span>
            </div>
          ) : status?.failures.length ? (
            <div className={styles.failureList}>
              <span className={styles.inspectorLabel}>失败项</span>
              {status.failures.map((failure) => (
                <div key={failure.file}><strong>{failure.file}</strong><span>{failure.error}</span></div>
              ))}
              {status.failures.some((failure) => failure.error.includes('missing_node_type')) && (
                <p>这些失败来自旧的自定义工作流。清空「自定义工作流」后重跑；内置 SeedVR2 不需要 TTP/rgthree 节点。</p>
              )}
            </div>
          ) : (
            <div className={styles.emptyState}>
              <Icon name={needed ? 'upscale' : 'check'} size={20} />
              <span>{needed ? '设置好 ComfyUI 后提交；任务会在后台运行，页面无需保持打开。' : '当前门控下没有图片需要放大，直接去组装即可。'}</span>
            </div>
          )}
        </div>

        {(currentRunId || displayResults.length > 0) && (
          <section className={styles.resultsPanel}>
            <div className={styles.resultsHead}>
              <div>
                <span className={styles.inspectorLabel}>实时结果</span>
                <strong>{displayResults.length} 张已产出</strong>
              </div>
              {currentRunId && <span className={styles.runningDot}>持续接收中</span>}
            </div>
            {displayResults.length ? (
              <div className={styles.resultGrid}>
                {displayResults.map((result) => (
                  <figure key={result.file} className={styles.resultCard}>
                    {result.status === 'failed' || !result.url ? (
                      <div className={styles.resultFailed}><Icon name="warning" size={16} /><span>放大失败</span></div>
                    ) : (
                      <a href={result.url} target="_blank" rel="noreferrer">
                        <Thumbnail
                          src={result.url}
                          thumb={source.thumbUrl(result.url, result.v, 480)}
                          copySrc={result.url}
                          alt={result.file}
                          fit="cover"
                        />
                      </a>
                    )}
                    <figcaption>
                      <strong>{result.file}</strong>
                      <span>
                        {result.size ? `${result.size[0]} × ${result.size[1]}` : result.status === 'cached' ? '已有结果' : '等待尺寸'}
                        {result.seconds != null ? ` · ${result.seconds.toFixed(1)}s` : ''}
                      </span>
                    </figcaption>
                  </figure>
                ))}
              </div>
            ) : (
              <div className={styles.emptyState}><span>等待第一张放大结果…</span></div>
            )}
          </section>
        )}

        {logs.length > 0 && (
          <div className={styles.logPanel}>
            <div className={styles.logHead}><span>运行日志</span><span>{logs.length} 条</span></div>
            <div className={styles.logLines}>{logs.map((line, index) => <div key={`${index}-${line}`}>{line}</div>)}</div>
          </div>
        )}
      </Page>
    </ProjectWorkspace>
  );
}

function SummaryCard({ label, value, tone = 'default' }: { label: string; value: number; tone?: 'default' | 'warn' | 'accent' | 'danger' }) {
  return <div className={styles.summaryCard}><span className={styles.summaryValue} data-tone={tone}>{value}</span><span>{label}</span></div>;
}

