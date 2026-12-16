import { useEffect, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import type { DatasetItem, JobEvent } from '../../api/types';
import { useCaptionBackend, useDataset, useJobs, useJobStream } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { LightboxImage } from '../../components/LightboxImage';
import { ProcessingOverlay } from '../../components/AuroraField';
import { Badge, Button, Checkbox, EmptyState, Field, InspectorSection, Page, PageHeader, Progress, Select, Textarea } from '@xmsthc/studio-ui';
import { Icon } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import { useToast } from '@xmsthc/studio-ui';
import { canReopenReview } from '../../lib/project';
import { openWorkspaceSettings } from '../../app/workspaceSettings';
import { I2iCaptionPanel } from '../i2i/I2iCaptionPanel';
import styles from './CaptionPage.module.css';

type CaptionMode = 'long' | 'casual' | 'booru' | 'sd';

export function CaptionPage() {
  const { name = '' } = useParams();
  const navigate = useWorkspaceNavigate();
  const source = useStudioSource();
  const client = useQueryClient();
  const datasetQuery = useDataset(name);
  const jobsQuery = useJobs();
  const { pushToast } = useToast();
  const [activeFile, setActiveFile] = useState<string | null>(null);
  const [caption, setCaption] = useState('');
  const [saveState, setSaveState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [mode, setMode] = useState<CaptionMode>('long');
  const [force, setForce] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const [progress, setProgress] = useState(0);
  const [logs, setLogs] = useState<string[]>([]);
  const [showLogs, setShowLogs] = useState(false);
  const [recaptioning, setRecaptioning] = useState(false);
  const [reopening, setReopening] = useState(false);
  const [processing, setProcessing] = useState<string | null>(null);
  const [revealing, setRevealing] = useState<{ file: string; startedAt: number } | null>(null);
  const revealTimer = useRef<number | undefined>(undefined);
  const saveTimer = useRef<number | undefined>(undefined);
  const lastSavedRef = useRef('');
  const dataset = datasetQuery.data;
  const captionBackend = useCaptionBackend().data;
  const items = dataset?.items ?? [];
  const activeItem = items.find((item) => item.file === activeFile) ?? items[0] ?? null;
  const activeIndex = items.findIndex((item) => item.file === activeItem?.file);
  const liveRef = useRef({ file: null as string | null, dirty: false });
  liveRef.current = { file: activeItem?.file ?? null, dirty: caption !== lastSavedRef.current };
  const missing = items.filter((item) => !item.captioned).length;
  const activeJob = jobsQuery.data?.find((job) => job.name === name && job.kind === 'caption' && ['queued', 'running'].includes(job.status));
  const reviewJob = jobsQuery.data?.find((job) => job.name === name
    && job.status === 'review' && job.stage !== 'crop');
  const liveJob = jobsQuery.data?.find((job) => job.name === name && ['queued', 'running', 'review'].includes(job.status));
  const canStartReview = canReopenReview(dataset, jobsQuery.data ?? []);
  const needsReview = Boolean(reviewJob)
    || Boolean(dataset && dataset.built === false && dataset.has_raw && dataset.reviewed === false);
  const cropPending = Boolean(dataset && dataset.crop_done === false
    && (dataset.hr_src || (dataset.built === false && dataset.reviewed)));
  const upscalePending = Boolean(dataset && dataset.built === false
    && dataset.reviewed && !dataset.hr_src && !dataset.upscale_done);
  const currentRunId = runId || activeJob?.id || null;

  useEffect(() => {
    const configured = dataset?.cfg?.mode as CaptionMode | undefined;
    if (configured) setMode(configured);
  }, [dataset?.cfg?.mode]);

  useEffect(() => {
    if (!activeItem) return;
    setActiveFile(activeItem.file);
    setCaption(activeItem.caption || '');
    lastSavedRef.current = activeItem.caption || '';
    setSaveState('idle');
  }, [activeItem?.file]);

  useEffect(() => {
    if (!dataset || !activeItem) return;
    if (caption === lastSavedRef.current) return;
    setSaveState('idle');
    if (saveTimer.current) window.clearTimeout(saveTimer.current);
    saveTimer.current = window.setTimeout(async () => {
      setSaveState('saving');
      try {
        await source.updateCaption(name, activeItem.file, caption);
        lastSavedRef.current = caption;
        setSaveState('saved');
        client.setQueryData(queryKeys.dataset(name), (current: typeof dataset | undefined) => current ? {
          ...current,
          items: current.items.map((item) => item.file === activeItem.file ? { ...item, caption, captioned: caption.trim().length > 0 } : item),
        } : current);
        window.setTimeout(() => setSaveState((state) => state === 'saved' ? 'idle' : state), 1600);
      } catch (error) {
        setSaveState('error');
        pushToast({ message: error instanceof Error ? error.message : '标注保存失败', tone: 'danger' });
      }
    }, 650);
    return () => {
      if (saveTimer.current) window.clearTimeout(saveTimer.current);
    };
  }, [activeItem, caption, client, dataset, name, pushToast, source]);

  useJobStream(currentRunId, (event: JobEvent) => {
    if (event.type === 'log' && event.message) setLogs((current) => [...current.slice(-80), event.message as string]);
    if (event.type === 'progress') setProgress(Number(event.progress ?? event.value ?? 0));
    if (event.type === 'caption_begin' && event.file) {
      setProcessing(String(event.file));
      setRevealing(null);
    }
    if (event.type === 'caption_retry' && event.file) {
      setProcessing(String(event.file));
      setLogs((current) => [...current, `重试打标：${event.file}`]);
    }
    if (event.type === 'caption_image' && event.file) {
      const file = String(event.file);
      setProcessing((current) => (current === file ? null : current));
      setRevealing({ file, startedAt: performance.now() });
      if (revealTimer.current) window.clearTimeout(revealTimer.current);
      revealTimer.current = window.setTimeout(() => {
        setRevealing((value) => (value?.file === file ? null : value));
      }, 900);
      const text = typeof event.caption === 'string' ? event.caption : '';
      if (text) {
        client.setQueryData(queryKeys.dataset(name), (current: typeof dataset | undefined) => current ? {
          ...current,
          items: current.items.map((item) => item.file === file
            ? { ...item, caption: text, captioned: true }
            : item),
        } : current);
        if (liveRef.current.file === file && !liveRef.current.dirty) {
          setCaption(text);
          lastSavedRef.current = text;
        }
      }
    }
    if (event.type === 'done' || event.type === 'review_done') {
      setProgress(1);
      setRunId(null);
      setProcessing(null);
      setLogs((current) => [...current, String(event.message || '打标完成')]);
      void client.invalidateQueries({ queryKey: queryKeys.dataset(name) });
      void client.invalidateQueries({ queryKey: queryKeys.jobs });
    }
    if (event.type === 'caption_done') setProcessing(null);
    if (event.type === 'caption_error' && event.file) {
      setProcessing((current) => current === String(event.file) ? null : current);
      setLogs((current) => [...current, `打标失败：${event.file} · ${String(event.error || '未知错误')}`]);
    }
    if (event.type === 'error' && event.message) {
      setRunId(null);
      setLogs((current) => [...current, `错误：${event.message}`]);
      pushToast({ message: event.message as string, tone: 'danger' });
    }
  });

  useEffect(() => {
    if (!activeJob) return;
    setRunId(activeJob.id);
    setProgress(activeJob.progress);
  }, [activeJob?.id, activeJob?.progress]);

  const startCaption = async () => {
    if (needsReview || upscalePending || cropPending || dataset?.needs_rebuild) {
      pushToast({
        message: '上游图像尚未处理完或已变更：仍会继续打标；完成后请重新裁剪/组装或重新打标以同步下游',
        duration: 8000,
      });
    }
    try {
      const result = await source.startCaption(name, mode, force);
      setRunId(result.job_id);
      setProgress(0);
      setLogs([
        ...(result.warnings ?? []),
        captionBackend?.backend === 'openai'
        ? `已启动 LLM 打标（${captionBackend.openai.model || captionBackend.openai.base_url}）…`
        : '已启动本地 JoyCaption 打标…',
      ]);
      setShowLogs(true);
      await client.invalidateQueries({ queryKey: queryKeys.jobs });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法启动打标', tone: 'danger' });
    }
  };

  const enterReview = async () => {
    if (!dataset || reopening) return;
    if (!canStartReview) {
      navigate(`/project/${encodeURIComponent(name)}/${dataset.has_raw ? 'curate' : 'package'}`);
      return;
    }
    setReopening(true);
    try {
      await source.recoverDataset(name, dataset.trigger || '');
      await Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.jobs }),
        client.invalidateQueries({ queryKey: queryKeys.datasets }),
        client.invalidateQueries({ queryKey: queryKeys.dataset(name) }),
      ]);
      pushToast({ message: '已提交人工审核，请确认这一批保留项', tone: 'success' });
      navigate(`/project/${encodeURIComponent(name)}/curate`);
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法回到人工审核', tone: 'danger' });
    } finally {
      setReopening(false);
    }
  };

  const recaptionOne = async () => {
    if (!activeItem) return;
    setRecaptioning(true);
    try {
      const result = await source.recaptionItem(name, activeItem.file);
      setCaption(result.caption);
      lastSavedRef.current = result.caption;
      setSaveState('saved');
      await client.invalidateQueries({ queryKey: queryKeys.dataset(name) });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '重新打标失败', tone: 'danger' });
    } finally {
      setRecaptioning(false);
    }
  };

  /** Switch the inspected image, flushing an unsaved edit first. */
  const selectItem = (file: string) => {
    if (activeItem && file !== activeItem.file && caption !== lastSavedRef.current) {
      void source.updateCaption(name, activeItem.file, caption).catch(() => undefined);
      lastSavedRef.current = caption;
    }
    setActiveFile(file);
  };

  const captionCoverage = items.length ? items.filter((item) => item.captioned).length / items.length : 0;

  if (dataset?.type === 'i2i') {
    return <I2iCaptionPanel name={name} dataset={dataset} />;
  }

  return (
    <ProjectWorkspace
      name={name}
      stage="caption"
      inspectorTitle="标注检查器"
      inspectorEyebrow="CAPTION"
      inspector={
        <div className={styles.inspector}>
          {activeItem ? (
            <>
              <InspectorSection>
                <div className={styles.itemHead}>
                  <div>
                    <strong>{String(activeIndex + 1).padStart(3, '0')} · {activeItem.file}</strong>
                    <span>{activeItem.tags.length} 个来源标签 · 描述自动保存</span>
                  </div>
                  <Badge tone={activeItem.captioned ? 'accent' : 'warn'}>{activeItem.captioned ? '已打标' : '未打标'}</Badge>
                </div>
                {activeItem.tags.length > 0 && <div className={styles.tags}>{activeItem.tags.map((tag) => <span key={tag}>{tag}</span>)}</div>}
              </InspectorSection>
              <InspectorSection>
                <div className={styles.captionHead}>
                  <span>自然语言标注</span>
                  <span className={`${styles.saveState} ${styles[saveState]}`}>
                    {saveState === 'saving' ? '保存中…' : saveState === 'saved' ? '已保存' : saveState === 'error' ? '保存失败' : '自动保存'}
                  </span>
                </div>
                <Textarea
                  className={styles.captionEditor}
                  value={caption}
                  onChange={(event) => setCaption(event.target.value)}
                  placeholder="描述这张图…"
                  rows={8}
                />
                <div className={styles.characterCount}>{caption.length} 字符</div>
                <div className={styles.inspectorActions}>
                  <Button size="sm" icon="refresh" onClick={recaptionOne} disabled={recaptioning}>{recaptioning ? '重新打标中…' : '重新打标这一张'}</Button>
                  <Button size="sm" variant="primary" onClick={async () => {
                    if (caption === lastSavedRef.current) return;
                    setSaveState('saving');
                    try {
                      await source.updateCaption(name, activeItem.file, caption);
                      lastSavedRef.current = caption;
                      setSaveState('saved');
                      await client.invalidateQueries({ queryKey: queryKeys.dataset(name) });
                    } catch (error) {
                      setSaveState('error');
                      pushToast({ message: error instanceof Error ? error.message : '标注保存失败', tone: 'danger' });
                    }
                  }}>立即保存</Button>
                </div>
              </InspectorSection>
            </>
          ) : (
            <EmptyState icon="caption" title="选择一张图片">在联系表里点选卡片，编辑它的描述。</EmptyState>
          )}
          <InspectorSection>
            <span className={styles.inspectorLabel}>打标后端</span>
            <p>{captionBackend?.backend === 'openai'
              ? `${captionBackend.openai.model || 'OpenAI 兼容 LLM'} · ${captionBackend.openai.base_url || '未配置地址'}`
              : `内置 JoyCaption · ${captionBackend?.status.url || 'http://127.0.0.1:8765/v1'}`}</p>
            <Button size="sm" icon="server" onClick={() => openWorkspaceSettings('caption')}>打开打标后端设置</Button>
          </InspectorSection>
          <InspectorSection>
            <span className={styles.inspectorLabel}>批量运行</span>
            <Field label="打标模式">
              <Select value={mode} onChange={(event) => setMode(event.target.value as CaptionMode)}>
                <option value="long">长描述 · 自然语言</option>
                <option value="casual">口语描述</option>
                <option value="booru">Booru 标签</option>
                <option value="sd">短 SD Prompt</option>
              </Select>
            </Field>
            <Checkbox label="全部重跑，覆盖已有描述" checked={force} onChange={(event) => setForce(event.target.checked)} />
            <div className={styles.batchAction}>
              <Button variant="accent" icon="sparkles" onClick={startCaption} disabled={Boolean(currentRunId) || (!force && missing === 0)}>
                {currentRunId ? '打标运行中' : force ? '重跑全部打标' : `补打 ${missing} 张`}
              </Button>
            </div>
          </InspectorSection>
        </div>
      }
      commandBar={
        <CommandBar
          left={<span className={styles.barMeta}>{items.length} 张 · {items.length - missing} 已打标</span>}
          center={<span>{needsReview ? (liveJob ? '等待人工审核' : '尚未组装') : currentRunId ? `运行中 · ${Math.round(progress * 100)}%` : missing ? `${missing} 张需要标注` : '全部已打标'}</span>}
          progress={needsReview ? 0 : currentRunId ? progress : captionCoverage}
          actions={
            <>
              <Button icon="list" onClick={() => setShowLogs((value) => !value)}>日志</Button>
              {needsReview ? (
                <Button variant="primary" icon="restore" onClick={enterReview} disabled={reopening}>
                  {reopening ? '正在提交…' : canStartReview ? '重新提交人工审核' : '去审核'}
                </Button>
              ) : null}
              {upscalePending && (
                <Button variant="accent" icon="upscale" onClick={() => navigate(`/project/${encodeURIComponent(name)}/upscale`)}>去放大</Button>
              )}
              {cropPending && (
                <Button variant="accent" icon="crop" onClick={() => navigate(`/project/${encodeURIComponent(name)}/crop`)}>去裁剪</Button>
              )}
              {missing > 0 && !currentRunId ? (
                <Button variant="primary" icon="sparkles" onClick={startCaption}>开始打标</Button>
              ) : currentRunId ? (
                <Button variant="primary" disabled>本地模型运行中</Button>
              ) : (
                <Button variant="accent" icon="package" onClick={() => navigate(`/project/${encodeURIComponent(name)}/package`)}>进入组装</Button>
              )}
            </>
          }
        />
      }
    >
      <Page>
        <PageHeader
          kicker="LOCAL CAPTIONING"
          title="打标"
          description="打标读取裁剪后的 _hr 像素；每张图约 10 秒。点选图片后可直接修改描述。"
          actions={
            <div className={styles.coverage}>
            <span className={styles.coverageValue}>{Math.round(captionCoverage * 100)}<small>%</small></span>
            <span>{items.length - missing} / {items.length} 已打标</span>
            </div>
          }
        />

        {needsReview && (
          <div className={styles.reviewNotice}>
            <Icon name="warning" size={16} />
            <div>
              <strong>{reviewJob
                ? '这批素材正在等待人工审核'
                : canStartReview ? '这批素材还没有经过人工审核' : '这批素材还没有组装完成'}</strong>
              <span>{reviewJob
                ? '现在可以先打标；审核、放大与裁剪完成后建议重新处理并同步。'
                : canStartReview
                  ? '采集结果现在只在原图目录里；可先打标，之后再回审核确认保留项。'
                  : '可先打标，之后再完成审核、放大与裁剪。'}</span>
            </div>
            <Button size="sm" variant="accent" icon="restore" onClick={enterReview} disabled={reopening}>
              {reopening ? '正在提交…' : canStartReview ? '去审核' : '去审核'}
            </Button>
          </div>
        )}

        {!needsReview && (upscalePending || cropPending) && (
          <div className={styles.reviewNotice}>
            <Icon name={upscalePending ? 'upscale' : 'crop'} size={16} />
            <div>
              <strong>{upscalePending ? '还没有 SeedVR2 放大' : '放大图还没有裁剪'}</strong>
              <span>{upscalePending ? '放大尚未完成；可先打标当前像素，完成后重新裁剪/打标。' : '裁剪遍尚未完成；可先打标，之后重新裁剪/打标以描述最终像素。'}</span>
            </div>
            <Button size="sm" variant="accent" icon={upscalePending ? 'upscale' : 'crop'} onClick={() => navigate(`/project/${encodeURIComponent(name)}/${upscalePending ? 'upscale' : 'crop'}`)}>{upscalePending ? '去放大' : '去裁剪'}</Button>
          </div>
        )}

        <div className={styles.batchBar}>
          <div className={styles.batchCopy}>
            <Icon name="sparkles" size={15} />
            <div>
              <strong>{captionBackend?.backend === 'openai' ? 'OpenAI 兼容 LLM' : 'JoyCaption 本地推理'}</strong>
              <span>{captionBackend?.backend === 'openai'
                ? `${captionBackend.openai.model || '视觉模型'} · ${captionBackend.openai.base_url || '未配置地址'}`
                : '不会上传图片或描述到云端'}</span>
            </div>
          </div>
          <div className={styles.batchActions}>
            <Badge tone={missing ? 'warn' : 'accent'} dot>{missing ? `${missing} 张待打标` : '全部已打标'}</Badge>
            {currentRunId && <Badge tone="accent">{Math.round(progress * 100)}%</Badge>}
          </div>
        </div>

        {datasetQuery.isLoading ? (
          <div className={styles.loading}>正在读取数据集…</div>
        ) : items.length === 0 ? (
          <EmptyState icon="caption" title="这个数据集还没有图片" />
        ) : (
          <div className={styles.gallery}>
            {items.map((item, index) => (
              <CaptionTile
                key={item.file}
                item={item}
                index={index}
                active={item.file === activeItem?.file}
                processing={processing === item.file}
                revealing={revealing?.file === item.file ? revealing : undefined}
                thumb={source.thumbUrl(item.url, dataset?.mtime)}
                onClick={() => selectItem(item.file)}
              />
            ))}
          </div>
        )}

        {showLogs && (
          <div className={styles.logPanel}>
            <div className={styles.logHead}><span>打标运行日志</span><Progress value={progress} /></div>
            <div className={styles.logLines}>
              {logs.length ? logs.map((line, index) => <div key={`${index}-${line}`}>{line}</div>) : <span>等待开始…</span>}
            </div>
          </div>
        )}
      </Page>
    </ProjectWorkspace>
  );
}

function CaptionTile({ item, index, active, processing, revealing, thumb, onClick }: {
  item: DatasetItem;
  index: number;
  active: boolean;
  processing: boolean;
  revealing?: { file: string; startedAt: number };
  thumb: string;
  onClick: () => void;
}) {
  return (
    <div className={`${styles.tile} ${active ? styles.tileActive : ''} ${processing ? styles.tileProcessing : ''}`}>
      <LightboxImage
        className={styles.thumb}
        src={item.url}
        thumb={thumb}
        alt={item.file}
        caption={item.caption}
        onClick={onClick}
        openOnClick={false}
      >
        {(processing || revealing) && (
          <ProcessingOverlay veil={processing} fadeOutAt={revealing?.startedAt} />
        )}
        <span className={styles.tileIndex}>{String(index + 1).padStart(3, '0')}</span>
        {!item.captioned && !processing && <span className={styles.missingBadge}>未打标</span>}
      </LightboxImage>
      <button type="button" className={styles.tileCaption} onClick={onClick}>
        {processing ? '本地打标中…' : item.caption || '（空描述）'}
      </button>
    </div>
  );
}
