import { useEffect, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useDataset, useJobStream, useJobs, usePresets } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { Badge, Button, Checkbox, Field, IconButton, Input, Page, PageHeader, Progress, Select } from '@xmsthc/studio-ui';
import { InspectorSection } from '@xmsthc/studio-ui';
import { Icon } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import { useToast } from '@xmsthc/studio-ui';
import { LightboxImage } from '../../components/LightboxImage';
import type { ComfyEndpoint, ComfyUIConfig } from '../../api/types';
import styles from './UpscalePage.module.css';

interface UpscaleResult {
  file: string;
  url: string;
  status: 'ok' | 'cached' | 'failed';
  size?: [number, number] | null;
  seconds?: number;
  v?: number;
}

const AURORA_ORBS = [
  { color: 'rgba(66, 232, 180, 1)', fx: 0.43, fy: 0.31, px: 1.1, py: 2.4, ampX: 0.82, ampY: 0.7, radius: 0.46, pulseF: 0.61 },
  { color: 'rgba(108, 240, 196, .96)', fx: 0.27, fy: 0.39, px: 3.4, py: 0.7, ampX: 0.95, ampY: 0.62, radius: 0.54, pulseF: 0.47 },
  { color: 'rgba(32, 208, 154, .94)', fx: 0.34, fy: 0.52, px: 5.2, py: 3.1, ampX: 0.7, ampY: 0.92, radius: 0.42, pulseF: 0.72 },
  { color: 'rgba(142, 255, 218, .9)', fx: 0.51, fy: 0.23, px: 2.8, py: 4.6, ampX: 0.88, ampY: 0.76, radius: 0.48, pulseF: 0.56 },
  { color: 'rgba(24, 178, 136, .86)', fx: 0.21, fy: 0.47, px: 4.4, py: 1.8, ampX: 0.73, ampY: 0.84, radius: 0.36, pulseF: 0.83 },
  { color: 'rgba(86, 250, 205, .92)', fx: 0.38, fy: 0.29, px: 0.4, py: 5.5, ampX: 0.9, ampY: 0.58, radius: 0.4, pulseF: 0.68 },
] as const;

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
  const [comfyUrl, setComfyUrl] = useState('');
  const [workflow, setWorkflow] = useState('');
  const [proxyToken, setProxyToken] = useState('');
  const [maxShortEdge, setMaxShortEdge] = useState(1280);
  const [force, setForce] = useState(false);
  const [reachable, setReachable] = useState<boolean | null>(null);
  const [comfyDetail, setComfyDetail] = useState('');
  const [checking, setChecking] = useState(false);
  const [endpointName, setEndpointName] = useState('');
  const [endpointBusy, setEndpointBusy] = useState('');
  const [editingEndpoint, setEditingEndpoint] = useState('');
  const [editName, setEditName] = useState('');
  const [editUrl, setEditUrl] = useState('');
  const [editToken, setEditToken] = useState('');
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
  const endpoints = configQuery.data?.endpoints ?? [];

  useEffect(() => {
    if (configQuery.data) {
      setComfyUrl((current) => current || configQuery.data.url || '');
      setWorkflow((current) => current || configQuery.data.workflow || '');
      setMaxShortEdge(configQuery.data.max_short_edge || 1280);
    }
  }, [configQuery.data]);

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

  const saveNetworkSettings = async (nextUrl = comfyUrl, nextWorkflow = workflow, nextMax = maxShortEdge) => {
    try {
      await source.saveComfyConfig({
        url: nextUrl,
        workflow: nextWorkflow,
        max_short_edge: nextMax,
        ...(proxyToken ? { proxy_token: proxyToken } : {}),
      });
      await client.invalidateQueries({ queryKey: queryKeys.comfyConfig });
    } catch {
      /* a dropped settings save must not block the upscale action */
    }
  };

  const applyEndpointConfig = (config: ComfyUIConfig) => {
    client.setQueryData(queryKeys.comfyConfig, config);
    setComfyUrl(config.url);
    setProxyToken('');
    setReachable(null);
    setComfyDetail('');
  };

  const saveEndpoint = async () => {
    if (!comfyUrl.trim() || endpointBusy) return;
    setEndpointBusy('new');
    try {
      const config = await source.createComfyEndpoint({
        name: endpointName,
        url: comfyUrl,
        ...(proxyToken ? { proxy_token: proxyToken } : {}),
      });
      applyEndpointConfig(config);
      setEndpointName('');
      const endpoint = config.endpoints.find((item) => item.url === config.url);
      pushToast({ message: `已保存并切换到「${endpoint?.name || config.url}」`, tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '保存 ComfyUI 连接失败', tone: 'danger' });
    } finally {
      setEndpointBusy('');
    }
  };

  const selectEndpoint = async (endpointId: string) => {
    if (endpointBusy) return;
    setEndpointBusy(endpointId);
    try {
      const config = await source.selectComfyEndpoint(endpointId);
      applyEndpointConfig(config);
      const endpoint = config.endpoints.find((item) => item.id === endpointId);
      pushToast({ message: `已切换到「${endpoint?.name || config.url}」`, tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '切换 ComfyUI 连接失败', tone: 'danger' });
    } finally {
      setEndpointBusy('');
    }
  };

  const beginEditEndpoint = (endpoint: ComfyEndpoint) => {
    setEditingEndpoint(endpoint.id);
    setEditName(endpoint.name);
    setEditUrl(endpoint.url);
    setEditToken('');
  };

  const saveEndpointEdit = async (endpointId: string) => {
    if (!editUrl.trim() || endpointBusy) return;
    setEndpointBusy(endpointId);
    try {
      const config = await source.updateComfyEndpoint(endpointId, {
        name: editName,
        url: editUrl,
        ...(editToken ? { proxy_token: editToken } : {}),
      });
      applyEndpointConfig(config);
      setEditingEndpoint('');
      pushToast({ message: 'ComfyUI 连接已更新', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '更新 ComfyUI 连接失败', tone: 'danger' });
    } finally {
      setEndpointBusy('');
    }
  };

  const deleteEndpoint = async (endpointId: string) => {
    if (endpointBusy) return;
    setEndpointBusy(endpointId);
    try {
      const config = await source.deleteComfyEndpoint(endpointId);
      client.setQueryData(queryKeys.comfyConfig, config);
      if (editingEndpoint === endpointId) setEditingEndpoint('');
      pushToast({ message: '已从列表删除，当前连接保持不变', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '删除 ComfyUI 连接失败', tone: 'danger' });
    } finally {
      setEndpointBusy('');
    }
  };

  const checkConnection = async () => {
    setChecking(true);
    try {
      const result = await source.testComfyConfig({ url: comfyUrl, proxy_token: proxyToken || null });
      setReachable(result.reachable);
      setComfyDetail(result.detail);
      await saveNetworkSettings();
    } catch (error) {
      setReachable(false);
      setComfyDetail(error instanceof Error ? error.message : '检测失败');
    } finally {
      setChecking(false);
    }
  };

  const start = async () => {
    setStarting(true);
    try {
      const result = await source.startUpscale(name, {
        preset: preset || undefined,
        base_url: comfyUrl || undefined,
        workflow: workflow || undefined,
        force,
      });
      setRunId(result.job_id);
      setProgress(0);
      setResults([]);
      setLogs(['已提交等比放大批次…']);
      await saveNetworkSettings();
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
      inspectorTitle="放大连接器"
      inspectorEyebrow="COMFYUI"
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
            <span className={styles.inspectorLabel}>ComfyUI 地址</span>
            <Field label="HTTP endpoint">
              <Input value={comfyUrl} onChange={(event) => setComfyUrl(event.target.value)} onBlur={() => void saveNetworkSettings()} placeholder="http://127.0.0.1:8188" />
            </Field>
            <Field label="Modal 代理令牌" hint={configQuery.data?.has_proxy_token ? '已保存；留空保持不变' : 'Modal App 使用 requires_proxy_auth 时填写'}>
              <Input type="password" value={proxyToken} onChange={(event) => setProxyToken(event.target.value)} onBlur={() => void saveNetworkSettings()} placeholder={configQuery.data?.has_proxy_token ? 'wk-…ws-… 已保存' : 'wk-…ws-…'} />
            </Field>
            <div className={styles.endpointSave}>
              <Field label="保存名称" hint="留空自动使用主机名">
                <Input value={endpointName} onChange={(event) => setEndpointName(event.target.value)} placeholder="例如 Modal T4" />
              </Field>
              <Button size="sm" icon="plus" onClick={() => void saveEndpoint()} disabled={!comfyUrl.trim() || Boolean(endpointBusy)}>
                {endpointBusy === 'new' ? '保存中…' : '保存到列表'}
              </Button>
            </div>
            <div className={styles.endpointList}>
              <div className={styles.endpointListHead}>
                <span>已保存连接</span>
                <span>{endpoints.length}</span>
              </div>
              {endpoints.length === 0 && <p className={styles.endpointEmpty}>还没有保存的 ComfyUI 连接。</p>}
              {endpoints.map((endpoint) => {
                const active = endpoint.url.replace(/\/+$/, '') === comfyUrl.replace(/\/+$/, '');
                if (editingEndpoint === endpoint.id) {
                  return (
                    <div className={styles.endpointEdit} key={endpoint.id}>
                      <Input aria-label="连接名称" value={editName} onChange={(event) => setEditName(event.target.value)} placeholder="连接名称" />
                      <Input aria-label="ComfyUI 地址" value={editUrl} onChange={(event) => setEditUrl(event.target.value)} placeholder="https://…" />
                      <Input aria-label="新代理令牌" type="password" value={editToken} onChange={(event) => setEditToken(event.target.value)} placeholder={endpoint.has_proxy_token ? '令牌已保存；留空保持不变' : '代理令牌（可选）'} />
                      <div className={styles.endpointEditActions}>
                        <Button size="sm" variant="primary" onClick={() => void saveEndpointEdit(endpoint.id)} disabled={Boolean(endpointBusy)}>保存</Button>
                        <Button size="sm" variant="quiet" onClick={() => setEditingEndpoint('')} disabled={Boolean(endpointBusy)}>取消</Button>
                      </div>
                    </div>
                  );
                }
                return (
                  <div className={`${styles.endpointRow} ${active ? styles.endpointActive : ''}`} key={endpoint.id}>
                    <button type="button" className={styles.endpointPick} onClick={() => void selectEndpoint(endpoint.id)} disabled={Boolean(endpointBusy)} title={`使用 ${endpoint.url}`}>
                      <strong>{endpoint.name}</strong>
                      <span>{endpoint.url}</span>
                    </button>
                    <Badge tone={endpoint.has_proxy_token ? 'accent' : 'default'}>{endpoint.has_proxy_token ? '令牌' : '无令牌'}</Badge>
                    <IconButton icon="settings" label={`编辑 ${endpoint.name}`} onClick={() => beginEditEndpoint(endpoint)} disabled={Boolean(endpointBusy)} />
                    <IconButton icon="trash" label={`删除 ${endpoint.name}`} onClick={() => void deleteEndpoint(endpoint.id)} disabled={Boolean(endpointBusy)} />
                  </div>
                );
              })}
            </div>
            <Field label="T4 短边上限" hint="1280 默认；1536 可能 OOM">
              <Select value={String(maxShortEdge)} onChange={(event) => { const value = Number(event.target.value); setMaxShortEdge(value); void saveNetworkSettings(comfyUrl, workflow, value); }}>
                <option value="1024">1024 · 最稳</option>
                <option value="1280">1280 · 推荐</option>
                <option value="1536">1536 · 高风险</option>
              </Select>
            </Field>
            <Button size="sm" icon="server" onClick={checkConnection} disabled={checking}>{checking ? '检测中…' : '检测连接'}</Button>
            <p>首次检测/放大会唤醒 T4，冷启动约 1–3 分钟并产生 GPU 费用。</p>
            {reachable !== null && (
              <div className={`${styles.connection} ${reachable ? styles.connected : styles.disconnected}`}>
                <span />
                <div><strong>{reachable ? 'ComfyUI 可达' : 'ComfyUI 不可达'}</strong><small>{comfyDetail || '没有更多细节'}</small></div>
              </div>
            )}
          </InspectorSection>
          <InspectorSection>
            <span className={styles.inspectorLabel}>自定义工作流</span>
            <Field label="API 格式 .json" hint="留空使用内置 SeedVR2">
              <Input value={workflow} onChange={(event) => setWorkflow(event.target.value)} onBlur={() => void saveNetworkSettings()} placeholder="/path/to/workflow.json" />
            </Field>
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
                    {active && <span className={styles.processingBackdrop} aria-hidden="true" />}
                    {(active || reveal) && <AuroraField fadeOutAt={reveal ? revealing?.startedAt : undefined} />}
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
                        <img src={source.thumbUrl(result.url, result.v, 480)} alt={result.file} loading="lazy" />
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

function AuroraField({ fadeOutAt }: { fadeOutAt?: number }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const fadeOutRef = useRef(fadeOutAt);
  fadeOutRef.current = fadeOutAt;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const size = 240;
    canvas.width = size;
    canvas.height = size;
    const buffer = document.createElement('canvas');
    buffer.width = size;
    buffer.height = size;
    const auroraCtx = buffer.getContext('2d');
    if (!auroraCtx) return;

    const grain = document.createElement('canvas');
    grain.width = 64;
    grain.height = 64;
    const grainCtx = grain.getContext('2d');
    let grainPattern: CanvasPattern | null = null;
    if (grainCtx) {
      const pixels = grainCtx.createImageData(64, 64);
      for (let index = 0; index < pixels.data.length; index += 4) {
        const value = 100 + Math.random() * 155;
        pixels.data[index] = value;
        pixels.data[index + 1] = value;
        pixels.data[index + 2] = value;
        pixels.data[index + 3] = Math.random() * 255;
      }
      grainCtx.putImageData(pixels, 0, 0);
      grainPattern = ctx.createPattern(grain, 'repeat');
    }

    let frame = 0;
    let raf = 0;
    const started = performance.now();
    const draw = (now: number) => {
      const fadeStart = fadeOutRef.current;
      const fadeProgress = fadeStart == null ? 0 : Math.min(1, Math.max(0, (now - fadeStart) / 900));
      canvas.style.opacity = String((1 - fadeProgress) * 0.9);
      const flowTime = (now - started) / 1000;
      auroraCtx.clearRect(0, 0, size, size);
      auroraCtx.globalCompositeOperation = 'screen';
      for (const orb of AURORA_ORBS) {
        const cx = 120 + Math.sin(flowTime * orb.fx + orb.px) * 120 * orb.ampX;
        const cy = 120 + Math.cos(flowTime * orb.fy + orb.py) * 120 * orb.ampY;
        const radius = 240 * orb.radius * (0.9 + 0.14 * Math.sin(flowTime * orb.pulseF));
        const gradient = auroraCtx.createRadialGradient(cx, cy, 0, cx, cy, radius);
        gradient.addColorStop(0, orb.color);
        gradient.addColorStop(0.38, orb.color);
        gradient.addColorStop(1, 'rgba(11, 12, 14, 0)');
        auroraCtx.fillStyle = gradient;
        auroraCtx.fillRect(0, 0, size, size);
      }

      ctx.clearRect(0, 0, size, size);
      ctx.globalCompositeOperation = 'screen';
      ctx.filter = 'blur(11px) saturate(145%)';
      ctx.globalAlpha = 0.96;
      ctx.drawImage(buffer, -size * 0.12, -size * 0.12, size * 1.24, size * 1.24);
      ctx.filter = 'none';

      const reveal = 0.86 + 0.14 * Math.sin(flowTime * 0.72);
      ctx.globalAlpha = 0.035 * (1 - reveal * 0.25);
      if (grainPattern) {
        ctx.fillStyle = grainPattern;
        ctx.fillRect(0, 0, size, size);
      }
      ctx.globalAlpha = 1;
      frame += 1;
      if (frame % 90 === 0) grainPattern = grainPattern && ctx.createPattern(grain, 'repeat');
      raf = window.requestAnimationFrame(draw);
    };
    raf = window.requestAnimationFrame(draw);
    return () => window.cancelAnimationFrame(raf);
  }, []);

  return <canvas ref={canvasRef} className={styles.auroraField} aria-hidden="true" />;
}
