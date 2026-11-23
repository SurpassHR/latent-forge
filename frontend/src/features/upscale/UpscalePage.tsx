import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useDataset, useJobStream, useJobs, usePresets } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { Badge, Button, Field, Progress, Select } from '../../components/ui';
import { Icon } from '../../components/Icon';
import { CommandBar } from '../../components/CommandBar';
import { useStudioStore } from '../../store/studio';
import styles from './UpscalePage.module.css';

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
  const pushToast = useStudioStore((state) => state.pushToast);
  const [preset, setPreset] = useState('');
  const [comfyUrl, setComfyUrl] = useState('');
  const [workflow, setWorkflow] = useState('');
  const [proxyToken, setProxyToken] = useState('');
  const [maxShortEdge, setMaxShortEdge] = useState(1280);
  const [force, setForce] = useState(false);
  const [reachable, setReachable] = useState<boolean | null>(null);
  const [comfyDetail, setComfyDetail] = useState('');
  const [checking, setChecking] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const [progress, setProgress] = useState(0);
  const [logs, setLogs] = useState<string[]>([]);
  const [starting, setStarting] = useState(false);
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

  return (
    <ProjectWorkspace
      name={name}
      stage="upscale"
      inspectorTitle="放大连接器"
      inspectorEyebrow="COMFYUI"
      inspector={
        <div className={styles.inspector}>
          <section className={styles.inspectorSection}>
            <span className={styles.inspectorLabel}>训练底座</span>
            <Select value={preset} onChange={(event) => setPreset(event.target.value)}>
              <option value="">沿用数据集记录</option>
              {presetsQuery.data?.presets.map((entry) => <option key={entry.id} value={entry.id}>{entry.label}</option>)}
            </Select>
            <p>门控只在短边低于目标时提交，不放大已经足够大的图。</p>
          </section>
          <section className={styles.inspectorSection}>
            <span className={styles.inspectorLabel}>ComfyUI 地址</span>
            <Field label="HTTP endpoint">
              <input className={styles.input} value={comfyUrl} onChange={(event) => setComfyUrl(event.target.value)} onBlur={() => void saveNetworkSettings()} placeholder="http://127.0.0.1:8188" />
            </Field>
            <Field label="Modal 代理令牌" hint={configQuery.data?.has_proxy_token ? '已保存；留空保持不变' : 'Modal App 使用 requires_proxy_auth 时填写'}>
              <input className={styles.input} type="password" value={proxyToken} onChange={(event) => setProxyToken(event.target.value)} onBlur={() => void saveNetworkSettings()} placeholder={configQuery.data?.has_proxy_token ? 'wk-…ws-… 已保存' : 'wk-…ws-…'} />
            </Field>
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
          </section>
          <section className={styles.inspectorSection}>
            <span className={styles.inspectorLabel}>自定义工作流</span>
            <Field label="API 格式 .json" hint="留空使用内置 SeedVR2">
              <input className={styles.input} value={workflow} onChange={(event) => setWorkflow(event.target.value)} onBlur={() => void saveNetworkSettings()} placeholder="/path/to/workflow.json" />
            </Field>
            <label className={styles.checkRow}>
              <input type="checkbox" checked={force} onChange={(event) => setForce(event.target.checked)} />
              <span>强制处理已放大的图</span>
            </label>
          </section>
          <section className={styles.inspectorSection}>
            <span className={styles.inspectorLabel}>注意</span>
            <p>产物写入 `_hr/`，不会覆盖原图。完成后回到“组装与导出”重建，训练集才会使用新像素。</p>
          </section>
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
      <div className={styles.page}>
        <div className={styles.pageHeader}>
          <div>
            <span className={styles.kicker}>UPSCALE / SEEDVR2</span>
            <h1>等比放大</h1>
            <p>只处理短边不足训练底座的图片。Studio 把图片交给 Modal T4 上的 headless SeedVR2，输出写入 _hr_src，等待裁剪。</p>
          </div>
          <Badge tone={needed ? 'warn' : 'accent'} dot>{needed ? `${needed} 张待处理` : '无需放大'}</Badge>
        </div>

        <div className={styles.summaryGrid}>
          <SummaryCard label="图片总数" value={total} />
          <SummaryCard label="已达门控" value={needed} tone="warn" />
          <SummaryCard label="高清产物" value={done} tone="accent" />
          <SummaryCard label="失败项" value={status?.failures.length ?? 0} tone="danger" />
        </div>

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
            </div>
          ) : (
            <div className={styles.emptyState}>
              <Icon name={needed ? 'upscale' : 'check'} size={20} />
              <span>{needed ? '设置好 ComfyUI 后提交；任务会在后台运行，页面无需保持打开。' : '当前门控下没有图片需要放大，直接去组装即可。'}</span>
            </div>
          )}
        </div>

        {logs.length > 0 && (
          <div className={styles.logPanel}>
            <div className={styles.logHead}><span>运行日志</span><span>{logs.length} 条</span></div>
            <div className={styles.logLines}>{logs.map((line, index) => <div key={`${index}-${line}`}>{line}</div>)}</div>
          </div>
        )}
      </div>
    </ProjectWorkspace>
  );
}

function SummaryCard({ label, value, tone = 'default' }: { label: string; value: number; tone?: 'default' | 'warn' | 'accent' | 'danger' }) {
  return <div className={styles.summaryCard}><span className={styles.summaryValue} data-tone={tone}>{value}</span><span>{label}</span></div>;
}
