import { useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import type { JobEvent, JobStatus, JobStage } from '../../api/types';
import { SOURCE_DEFINITIONS } from '../../api/sources';
import { useJobs, useSchemes, useServerStatus, useSettings, useJobStream } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { workspaceStagePath } from '../../app/workspaceRoutes';
import { queryKeys } from '../../app/query';
import { AppShell } from '../../components/AppShell';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import { Badge, Button, Field, Input, InspectorSection, Page, PageHeader, Progress, Select } from '@xmsthc/studio-ui';
import { Icon } from '@xmsthc/studio-ui';
import { useToast } from '@xmsthc/studio-ui';
import { stageLabel } from '../../lib/project';
import styles from './CollectPage.module.css';

type CollectMode = 'long' | 'casual' | 'booru' | 'sd';

interface LiveRun {
  id: string;
  name: string;
  status: JobStatus;
  stage: JobStage;
  progress: number;
  logs: Array<{ id: number; message: string; tone?: 'error' | 'success' }>;
  reviewCount?: number;
  round?: number;
}

export function CollectPage() {
  const [searchParams] = useSearchParams();
  const presetName = searchParams.get('name') || '';
  const presetTrigger = searchParams.get('trigger') || '';
  const presetMode = (searchParams.get('mode') || '') as CollectMode | '';
  const presetScheme = searchParams.get('scheme') || '';
  const navigate = useWorkspaceNavigate();
  const source = useStudioSource();
  const client = useQueryClient();
  const settingsQuery = useSettings();
  const schemesQuery = useSchemes();
  const jobsQuery = useJobs();
  const serverQuery = useServerStatus();
  const { pushToast } = useToast();
  const [selectedSources, setSelectedSources] = useState<string[]>(['danbooru']);
  const [sourceTags, setSourceTags] = useState<Record<string, string>>({});
  const [limit, setLimit] = useState(20);
  const [ratings, setRatings] = useState('g');
  const [mode, setMode] = useState<CollectMode>('long');
  const [scheme, setScheme] = useState('anime_character');
  const [trigger, setTrigger] = useState('');
  const [name, setName] = useState('');
  const [upscale, setUpscale] = useState(false);
  const [starting, setStarting] = useState(false);
  const [live, setLive] = useState<LiveRun | null>(null);
  const [showLogs, setShowLogs] = useState(false);
  const logCounter = useRef(0);
  const settingsHydrated = useRef(false);

  useEffect(() => {
    if (settingsQuery.data && !settingsHydrated.current) {
      settingsHydrated.current = true;
      const saved = settingsQuery.data;
      if (saved.sources?.length) setSelectedSources(saved.sources);
      if (saved.sourceTags) setSourceTags(saved.sourceTags);
      if (saved.limit) setLimit(saved.limit);
      if (saved.ratings !== undefined) setRatings(saved.ratings);
      if (saved.mode && !presetMode) setMode(saved.mode);
      if (saved.scheme && !presetScheme) setScheme(saved.scheme);
      if (saved.trigger !== undefined && !presetTrigger) setTrigger(saved.trigger);
      if (saved.name !== undefined && !presetName) setName(saved.name);
      if (typeof saved.upscale === 'boolean') setUpscale(saved.upscale);
    }
  }, [settingsQuery.data, presetName, presetTrigger, presetMode, presetScheme]);

  useEffect(() => {
    if (presetName) setName(presetName);
  }, [presetName]);

  useEffect(() => {
    if (presetTrigger) setTrigger(presetTrigger);
    if (presetMode) setMode(presetMode);
    if (presetScheme) setScheme(presetScheme);
  }, [presetTrigger, presetMode, presetScheme]);

  useEffect(() => {
    if (!live) return;
    if (live.status === 'review') return;
    const timer = window.setInterval(async () => {
      try {
        const snapshot = await source.getJob(live.id);
        setLive((current) => current ? {
          ...current,
          status: snapshot.status,
          stage: snapshot.stage,
          progress: snapshot.progress,
        } : current);
      } catch {
        /* WebSocket is the primary channel; polling is only a quiet fallback. */
      }
    }, 4000);
    return () => window.clearInterval(timer);
  }, [live?.id, live?.status, source]);

  useJobStream(live?.id, handleEvent);

  function addLog(message: string, tone?: 'error' | 'success') {
    setLive((current) => current ? {
      ...current,
      logs: [...current.logs.slice(-120), { id: ++logCounter.current, message, tone }],
    } : current);
  }

  function handleEvent(event: JobEvent) {
    if (event.type === 'log' && event.message) {
      addLog(event.message, event.message.includes('失败') || event.message.includes('错误') ? 'error' : undefined);
      return;
    }
    if (event.type === 'progress') {
      const value = Number(event.progress ?? event.value ?? 0);
      setLive((current) => current ? {
        ...current,
        stage: (event.stage as JobStage) || current.stage,
        progress: Number.isFinite(value) ? value : current.progress,
      } : current);
      return;
    }
    if (event.type === 'review_needed') {
      setLive((current) => current ? {
        ...current,
        status: 'review',
        stage: 'fetch',
        progress: Math.max(current.progress, 0.3),
        reviewCount: Number(event.count || 0),
        round: Number(event.round || 0),
      } : current);
      addLog(String(event.message || `抓取完成，${event.count} 张待审核`), 'success');
      return;
    }
    if (event.type === 'stage') {
      setLive((current) => current ? {
        ...current,
        stage: (event.stage as JobStage) || current.stage,
        status: event.status ? String(event.status) as JobStatus : current.status,
      } : current);
      return;
    }
    if (event.type === 'done' || event.type === 'review_done') {
      setLive((current) => current ? { ...current, progress: 1, status: event.type === 'done' ? 'done' : current.status } : current);
      addLog(String(event.message || '任务完成'), 'success');
      void client.invalidateQueries({ queryKey: queryKeys.datasets });
    }
    if (event.type === 'error' && event.message) {
      setLive((current) => current ? { ...current, status: 'error' } : current);
      addLog(event.message, 'error');
    }
  }

  const activeJob = jobsQuery.data?.find((job) => ['queued', 'running', 'review'].includes(job.status));
  const sourceRows = SOURCE_DEFINITIONS.filter((sourceDef) => selectedSources.includes(sourceDef.id));
  const validation = useMemo(() => {
    if (!selectedSources.length) return '至少选择一个数据源';
    const empty = sourceRows.find((entry) => !(sourceTags[entry.id] ?? entry.defaultTags).trim());
    if (empty) return `为 ${empty.label} 填写关键词`;
    if (limit < 1 || limit > 500) return '目标数量需在 1–500 之间';
    return null;
  }, [limit, selectedSources.length, sourceRows, sourceTags]);

  const saveSettings = async () => {
    await source.saveSettings({
      sources: selectedSources,
      sourceTags: Object.fromEntries(sourceRows.map((entry) => [entry.id, sourceTags[entry.id] ?? entry.defaultTags])),
      limit,
      ratings,
      mode,
      scheme,
      trigger,
      name,
      upscale,
    });
  };

  useEffect(() => {
    if (!settingsHydrated.current) return;
    const timer = window.setTimeout(() => {
      void saveSettings().catch(() => undefined);
    }, 500);
    return () => window.clearTimeout(timer);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedSources, sourceTags, limit, ratings, mode, scheme, trigger, name, upscale]);

  const start = async () => {
    if (validation) {
      pushToast({ message: validation, tone: 'danger' });
      return;
    }
    setStarting(true);
    try {
      const runName = name.trim() || `run_${Date.now().toString(36)}`;
      const payload = {
        name: runName,
        sources: sourceRows.map((entry) => ({ name: entry.id, tags: (sourceTags[entry.id] ?? entry.defaultTags).trim() })),
        limit,
        ratings,
        mode,
        scheme,
        trigger: trigger.trim(),
        upscale,
      };
      const created = await source.createJob(payload);
      void saveSettings().catch(() => undefined);
      setLive({
        id: created.id,
        name: runName,
        status: 'queued',
        stage: 'fetch',
        progress: 0,
        logs: [{ id: ++logCounter.current, message: `任务已创建 · ${runName}` }],
      });
      setName(runName);
      void client.invalidateQueries({ queryKey: queryKeys.jobs });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法创建任务', tone: 'danger' });
    } finally {
      setStarting(false);
    }
  };

  const toggleSource = (id: string) => {
    setSelectedSources((current) => current.includes(id) ? current.filter((entry) => entry !== id) : [...current, id]);
  };
  const selectedScheme = schemesQuery.data?.schemes.find((item) => item.id === scheme);

  return (
    <AppShell
      activeStage="collect"
      projectName={live?.name}
      projectSubtitle={live ? stageLabel(live.stage) : undefined}
      serverOnline={Boolean(serverQuery.data?.running)}
      statusText="打标服务会在任务需要时自动启动"
      navState={{
        library: { badge: 0 },
        collect: { status: 'active' },
        curate: live?.status === 'review' ? { status: 'attention', badge: live.reviewCount } : undefined,
        caption: live && live.status === 'running' && live.stage === 'caption' ? { status: 'active' } : undefined,
        package: live?.status === 'done' ? { status: 'done' } : undefined,
      }}
      datasets={[]}
      onNavigate={(stage) => {
        if (stage !== 'collect') navigate(workspaceStagePath(stage));
      }}
      inspectorTitle="采集公式"
      inspectorEyebrow="COLLECT"
      inspector={
        <div className={styles.inspector}>
          <div className={styles.formula}>
            <span className={styles.inspectorLabel}>当前配置</span>
            <strong>{selectedSources.length} 个源</strong>
            <span>→</span>
            <strong>{limit} 张目标</strong>
            <span>→</span>
            <strong>{mode === 'long' ? '自然语言' : mode === 'casual' ? '口语' : mode === 'booru' ? 'Booru 标签' : 'SD Prompt'}</strong>
          </div>
          <InspectorSection title="工作方式">
            <p>多源会并行抓取并跨源去重。抓取完成后停在审核阶段；确认前必须先看一遍裁剪步骤。</p>
          </InspectorSection>
          <InspectorSection title="自动化的边界">
            <div className={styles.rule}>
              <span className={styles.ruleIndex}>01</span>
              <p><b>采集</b>自动进行，可实时查看日志。</p>
            </div>
            <div className={styles.rule}>
              <span className={styles.ruleIndex}>02</span>
              <p><b>人工审核</b>始终暂停，等你决定保留项；随后再放大、裁剪。</p>
            </div>
            <div className={styles.rule}>
              <span className={styles.ruleIndex}>03</span>
              <p><b>打标 / 放大 / 组装</b>可在同一项目里继续。</p>
            </div>
          </InspectorSection>
          <InspectorSection title="触发词提示">
            <p>触发词会放在每条 caption 开头；它不会被当作采集关键词写进描述。</p>
          </InspectorSection>
        </div>
      }
      commandBar={
        <CommandBar
          left={<span className={styles.barMeta}>{live ? `${live.name} · ${live.status === 'review' ? '等待审核' : stageLabel(live.stage)}` : '尚未开始'}</span>}
          center={live ? <span>{Math.round(live.progress * 100)}% · {stageLabel(live.stage)}</span> : <span>填写关键词后开始采集</span>}
          progress={live?.progress}
          actions={
            live ? (
              live.status === 'review' ? (
                <Button variant="accent" icon="curate" onClick={() => navigate(`/project/${encodeURIComponent(live.name)}/curate`)}>审核 {live.reviewCount ?? ''} 张</Button>
              ) : live.status === 'done' ? (
                <Button variant="accent" icon="package" onClick={() => navigate(`/project/${encodeURIComponent(live.name)}/package`)}>打开产物</Button>
              ) : (
                <Button icon="refresh" onClick={() => navigate(`/project/${encodeURIComponent(live.name)}/caption`)} disabled={live.status === 'queued'}>查看项目</Button>
              )
            ) : (
              <Button variant="primary" icon="collect" onClick={start} disabled={starting || Boolean(validation)}>{starting ? '正在创建…' : '开始采集'}</Button>
            )
          }
        />
      }
    >
      <Page>
        <PageHeader
          kicker="NEW COLLECTION"
          title="建立一个新的图像批次"
          description="把想训练的视觉语义拆成来源、数量和标注方式。抓取开始后，这一页会变成实时工作台。"
          actions={activeJob && !live ? (
            <button type="button" className={styles.resumeBanner} onClick={() => {
              setLive({ id: activeJob.id, name: activeJob.name, status: activeJob.status, stage: activeJob.stage, progress: activeJob.progress, logs: [] });
            }}>
              <Icon name="play" size={14} />
              接回进行中的「{activeJob.name}」
              <span>{Math.round(activeJob.progress * 100)}%</span>
            </button>
          ) : undefined}
        />

        {live ? (
          <LiveRunPanel
            live={live}
            showLogs={showLogs}
            onToggleLogs={() => setShowLogs((value) => !value)}
            onReview={() => navigate(`/project/${encodeURIComponent(live.name)}/curate`)}
            onPackage={() => navigate(`/project/${encodeURIComponent(live.name)}/package`)}
            onReset={() => setLive(null)}
          />
        ) : (
          <div className={styles.builder}>
            <section className={styles.section}>
              <SectionHead index="01" title="采集什么" subtitle="选择来源与关键词" />
              <div className={styles.sources}>
                {SOURCE_DEFINITIONS.map((entry) => {
                  const selected = selectedSources.includes(entry.id);
                  return (
                    <button
                      key={entry.id}
                      type="button"
                      className={`${styles.sourceChip} ${selected ? styles.sourceSelected : ''}`}
                      onClick={() => toggleSource(entry.id)}
                      aria-pressed={selected}
                    >
                      <span className={styles.sourceDot} />
                      {entry.label}
                      {entry.id === 'google' && <span className={styles.sourceHint}>Chrome</span>}
                    </button>
                  );
                })}
              </div>
              <div className={styles.tagRows}>
                {sourceRows.length === 0 && <p className={styles.inlineMuted}>选择一个来源后填写它的查询词。</p>}
                {sourceRows.map((entry) => (
                  <label className={styles.tagRow} key={entry.id}>
                    <span>{entry.label}</span>
                    <Input
                      value={sourceTags[entry.id] ?? entry.defaultTags}
                      onChange={(event) => setSourceTags((current) => ({ ...current, [entry.id]: event.target.value }))}
                      placeholder={entry.defaultTags}
                      spellCheck={false}
                    />
                  </label>
                ))}
              </div>
            </section>

            <section className={styles.section}>
              <SectionHead index="02" title="质量与数量" subtitle="采样范围和训练目标" />
              <div className={styles.formGrid}>
                <Field label="目标数量" hint="合计">
                  <Input type="number" min={1} max={500} value={limit} onChange={(event) => setLimit(Number(event.target.value) || 1)} />
                </Field>
                <Field label="内容分级">
                  <Select value={ratings} onChange={(event) => setRatings(event.target.value)}>
                    <option value="g">SFW · 仅全年龄</option>
                    <option value="g,s">SFW+ · 含敏感</option>
                    <option value="">不过滤</option>
                  </Select>
                </Field>
                <Field label="打标模式">
                  <Select value={mode} onChange={(event) => setMode(event.target.value as CollectMode)}>
                    <option value="long">长描述 · 自然语言</option>
                    <option value="casual">口语描述</option>
                    <option value="booru">Booru 标签</option>
                    <option value="sd">短 SD Prompt</option>
                  </Select>
                </Field>
                <Field label="训练 scheme" hint={selectedScheme?.trigger_hint || '决定 caption 与步数策略'}>
                  <Select value={scheme} onChange={(event) => setScheme(event.target.value)}>
                    {(schemesQuery.data?.schemes ?? []).map((item) => (
                      <option key={item.id} value={item.id}>{item.label}</option>
                    ))}
                  </Select>
                </Field>
                <Field label="训练底座" hint="之后选择" asGroup>
                  <div className={styles.fixedValue}><Icon name="package" size={14} /> 审核阶段再决定</div>
                </Field>
              </div>
            </section>

            <section className={styles.section}>
              <SectionHead index="03" title="产出方式" subtitle="命名、触发词与后处理" />
              <div className={styles.formGrid}>
                <Field label="任务 / 数据集名" hint="本地目录名">
                  <Input value={name} onChange={(event) => setName(event.target.value)} placeholder={`run_${new Date().toISOString().slice(5, 10).replace('-', '')}`} />
                </Field>
                <Field label="触发词" hint="可选">
                  <Input value={trigger} onChange={(event) => setTrigger(event.target.value)} placeholder="例如 miku" />
                </Field>
              </div>
              <label className={styles.toggleRow}>
                <span className={styles.toggleCopy}>
                  <strong>审核通过后自动放大</strong>
                  <small>交给 ComfyUI / SeedVR2；不可达时记录原因并继续组装。</small>
                </span>
                <input type="checkbox" checked={upscale} onChange={(event) => setUpscale(event.target.checked)} />
              </label>
            </section>

            {validation && <div className={styles.validation}><Icon name="warning" size={14} /> {validation}</div>}
          </div>
        )}
      </Page>
    </AppShell>
  );
}

function SectionHead({ index, title, subtitle }: { index: string; title: string; subtitle: string }) {
  return (
    <div className={styles.sectionHead}>
      <span className={styles.sectionIndex}>{index}</span>
      <div><h2>{title}</h2><p>{subtitle}</p></div>
    </div>
  );
}

function LiveRunPanel({
  live,
  showLogs,
  onToggleLogs,
  onReview,
  onPackage,
  onReset,
}: {
  live: LiveRun;
  showLogs: boolean;
  onToggleLogs: () => void;
  onReview: () => void;
  onPackage: () => void;
  onReset: () => void;
}) {
  const stages: Array<{ stage: JobStage; label: string }> = [
    { stage: 'fetch', label: '抓取 / 审核' },
    { stage: 'caption', label: '本地打标' },
    { stage: 'upscale', label: '等比放大' },
    { stage: 'build', label: '组装' },
  ];
  const activeIndex = stages.findIndex((item) => item.stage === live.stage);
  return (
    <div className={styles.livePanel}>
      <div className={styles.liveTop}>
        <div>
          <span className={styles.kicker}>LIVE RUN</span>
          <h2>{live.name}</h2>
          <p>{live.status === 'review' ? '采集已暂停，等待你审核这一批图片。' : live.status === 'done' ? '数据集已组装完成。' : '后台正在处理，页面不会自动跳走。'}</p>
        </div>
        <Badge tone={live.status === 'error' ? 'danger' : live.status === 'review' ? 'warn' : 'accent'} dot>
          {live.status === 'review' ? `待审核 ${live.reviewCount ?? ''}` : live.status === 'done' ? '已完成' : live.status === 'error' ? '出错' : '运行中'}
        </Badge>
      </div>

      <div className={styles.stageTrack}>
        {stages.map((item, index) => {
          const done = live.status === 'done' || index < activeIndex;
          const active = item.stage === live.stage && live.status !== 'done';
          return (
            <div key={item.stage} className={`${styles.stageNode} ${done ? styles.stageDone : ''} ${active ? styles.stageActive : ''}`}>
              <span>{done ? <Icon name="check" size={12} /> : String(index + 1).padStart(2, '0')}</span>
              <strong>{item.label}</strong>
            </div>
          );
        })}
      </div>

      <div className={styles.progressBlock}>
        <div className={styles.progressTop}><span>{stageLabel(live.stage)}</span><strong>{Math.round(live.progress * 100)}%</strong></div>
        <Progress value={live.progress} label="任务进度" />
      </div>

      {live.status === 'review' ? (
        <div className={styles.reviewCallout}>
          <div className={styles.reviewCount}>{live.reviewCount ?? '—'}<span>张待审核</span></div>
          <div>
            <strong>轮到你了</strong>
            <p>逐张排除不合适的内容，再把主体裁到训练桶比例。</p>
          </div>
          <Button variant="accent" icon="curate" onClick={onReview}>进入审核</Button>
        </div>
      ) : live.status === 'done' ? (
        <div className={styles.reviewCallout}>
          <div className={styles.reviewCount}>✓<span>可训练</span></div>
          <div><strong>产物已就绪</strong><p>检查训练包、导出 zip，或者继续补抓。</p></div>
          <Button variant="accent" icon="package" onClick={onPackage}>打开产物</Button>
        </div>
      ) : (
        <div className={styles.liveSkeleton}>
          <span className={styles.sonar} />
          <div><strong>正在处理图像</strong><p>缩略图和逐张日志会在任务推进时出现在这里。</p></div>
        </div>
      )}

      <div className={styles.logDock}>
        <button type="button" className={styles.logToggle} onClick={onToggleLogs}>
          <span><Icon name="list" size={13} /> 运行日志</span>
          <span>{showLogs ? '收起' : `${live.logs.length} 条`} <Icon name={showLogs ? 'chevron-down' : 'chevron-right'} size={12} /></span>
        </button>
        {showLogs && (
          <div className={styles.logs}>
            {live.logs.length === 0 && <p>等待任务事件…</p>}
            {live.logs.map((line) => <div key={line.id} className={line.tone ? styles[line.tone] : ''}>{line.message}</div>)}
          </div>
        )}
      </div>
      <Button size="sm" variant="quiet" onClick={onReset}>再开一个新批次</Button>
    </div>
  );
}
