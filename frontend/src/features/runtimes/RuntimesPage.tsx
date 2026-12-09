import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Badge, Button, ConfirmDialog, Page, PageHeader, useToast } from '@xmsthc/studio-ui';
import { AppShell } from '../../components/AppShell';
import { ModalRuntimeCard } from '../../components/ModalRuntimeCard';
import { useAgentStatus, useCaptionBackend, useDatasets, useFizgig, useFizgigProcess, useModalRuntime, useModelSettings, useServerStatus, useTrainingQueue } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { workspaceStagePath } from '../../app/workspaceRoutes';
import { openWorkspaceSettings } from '../../app/workspaceSettings';
import { queryKeys } from '../../app/query';
import { fizgigProcessLabel, modalPhaseLabel, providerAvailability } from '../../lib/runtimeLabels';
import { InstanceStatusList } from './InstanceStatusList';
import styles from './RuntimesPage.module.css';

function phaseTone(phase?: string) {
  if (phase === 'ready') return 'accent' as const;
  if (phase === 'error') return 'danger' as const;
  if (phase && ['starting', 'stopping', 'preparing', 'deploying', 'starting_fizgig'].includes(phase)) return 'warn' as const;
  return 'default' as const;
}

export function RuntimesPage() {
  const source = useStudioSource();
  const client = useQueryClient();
  const navigate = useWorkspaceNavigate();
  const { pushToast } = useToast();
  const datasets = useDatasets().data ?? [];
  const server = useServerStatus().data;
  const fizgig = useFizgig().data;
  const process = useFizgigProcess().data;
  const runtime = useModalRuntime().data;
  const queue = useTrainingQueue().data;
  const caption = useCaptionBackend().data;

  const agentStatus = useAgentStatus().data;
  const modelSettingsQuery = useModelSettings('', true, 30_000);
  const providerError = modelSettingsQuery.isError
    ? (modelSettingsQuery.error instanceof Error ? modelSettingsQuery.error.message : '无法读取辅助模型设置')
    : '';
  const providerSettings = modelSettingsQuery.data;
  const provider = providerAvailability(providerSettings, providerError);
  const providerId = providerSettings?.provider?.id || providerSettings?.selection.provider_id || '';
  const providerModel = providerSettings?.selection.model_id || '';
  const comfyConfig = useQuery({
    queryKey: queryKeys.comfyConfig,
    queryFn: () => source.getComfyConfig(),
    retry: 0,
  }).data;
  const comfyStatus = useQuery({
    queryKey: queryKeys.comfy(comfyConfig?.url || ''),
    queryFn: () => source.getComfyStatus(comfyConfig?.url || ''),
    enabled: Boolean(comfyConfig?.url),
    refetchInterval: 15_000,
    retry: 0,
  }).data;
  const fizgigInstance = fizgig?.instances?.find((item) => item.id === fizgig.active_id) ?? null;
  const comfyInstance = comfyConfig?.instances.find((item) => item.id === comfyConfig.active_id) ?? null;
  const [busy, setBusy] = useState('');
  const [stopFizgigOpen, setStopFizgigOpen] = useState(false);
  const [stopModalOpen, setStopModalOpen] = useState(false);
  const [stopCaptionOpen, setStopCaptionOpen] = useState(false);
  const modalInstances = useQuery({
    queryKey: ['modal-instances'],
    queryFn: () => source.getModalInstances(),
    retry: 0,
  }).data;
  const captionInstances = useQuery({
    queryKey: ['caption-instances'],
    queryFn: () => source.getCaptionInstances(),
    retry: 0,
  }).data;
  const modalInstance = modalInstances?.instances.find((item) => item.id === modalInstances.active_id) ?? null;
  const captionInstance = captionInstances?.instances.find((item) => item.id === captionInstances.active_id) ?? null;
  const fizgigItems = (fizgig?.instances ?? []).map((item) => ({
    id: item.id, name: item.name, url: item.url, href: item.url,
    configured: Boolean(item.url),
  }));
  const modalItems = (modalInstances?.instances ?? []).map((item) => ({
    id: item.id, name: item.name, url: item.project_dir, configured: true,
  }));
  const comfyItems = (comfyConfig?.instances ?? []).map((item) => ({
    id: item.id, name: item.name, url: item.url, configured: Boolean(item.url),
  }));
  const captionItems = (captionInstances?.instances ?? []).map((item) => {
    const url = item.backend === 'openai'
      ? item.openai.base_url
      : item.local.port ? `http://127.0.0.1:${item.local.port}/v1` : '';
    const configured = item.backend === 'openai'
      ? Boolean(item.openai.base_url || item.openai.provider_id)
      : Boolean(item.local.port);
    return { id: item.id, name: item.name, url, configured };
  });
  const activeJob = queue?.active ?? null;
  const modalManaged = Boolean(fizgig?.url && /\.modal\.run(?:[:/]|$)/i.test(fizgig.url));
  const processActive = process?.phase === 'starting' || process?.phase === 'stopping';

  useEffect(() => {
    if (process?.phase === 'ready' || process?.phase === 'stopped') {
      void client.invalidateQueries({ queryKey: queryKeys.fizgig });
    }
  }, [client, process?.phase]);

  const refreshFizgig = async () => {
    await Promise.all([
      client.invalidateQueries({ queryKey: queryKeys.fizgig }),
      client.invalidateQueries({ queryKey: queryKeys.fizgigProcess }),
    ]);
  };

  const startFizgig = async () => {
    setBusy('fizgig-start');
    try {
      const state = await source.startFizgigProcess();
      client.setQueryData(queryKeys.fizgigProcess, state);
      pushToast({ message: '已开始启动 Fizgig 进程', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法启动 Fizgig 进程', tone: 'danger' });
    } finally {
      setBusy('');
    }
  };

  const stopFizgig = async () => {
    setStopFizgigOpen(false);
    setBusy('fizgig-stop');
    try {
      const state = await source.stopFizgigProcess();
      client.setQueryData(queryKeys.fizgigProcess, state);
      pushToast({ message: '已开始停止 Fizgig 进程', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法停止 Fizgig 进程', tone: 'danger' });
    } finally {
      setBusy('');
    }
  };

  const startModal = async () => {
    setBusy('modal-start');
    try {
      const state = await source.startModalRuntime();
      client.setQueryData(queryKeys.modalRuntime, state);
      pushToast({ message: 'Modal 部署已开始；Fizgig 就绪后即可训练', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法启动 Modal', tone: 'danger' });
    } finally {
      setBusy('');
    }
  };

  const stopModal = async () => {
    setStopModalOpen(false);
    setBusy('modal-stop');
    try {
      const state = await source.stopModalRuntime();
      client.setQueryData(queryKeys.modalRuntime, state);
      pushToast({ message: '已停止 Modal，GPU 资源正在释放', tone: 'success' });
      await refreshFizgig();
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '停止 Modal 失败', tone: 'danger' });
    } finally {
      setBusy('');
    }
  };

  const startCaption = async () => {
    setBusy('caption-start');
    try {
      const state = await source.startCaptionBackend();
      client.setQueryData(queryKeys.captionBackend, state);
      pushToast({ message: '本地打标服务已启动', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法启动本地打标服务', tone: 'danger' });
    } finally {
      setBusy('');
    }
  };

  const stopCaption = async () => {
    setStopCaptionOpen(false);
    setBusy('caption-stop');
    try {
      await source.stopCaptionBackend();
      await client.invalidateQueries({ queryKey: queryKeys.captionBackend });
      pushToast({ message: '本地打标服务已停止', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法停止本地打标服务', tone: 'danger' });
    } finally {
      setBusy('');
    }
  };

  const checkCaption = async () => {
    setBusy('caption-test');
    try {
      const result = await source.testCaptionBackend();
      pushToast({
        message: result.reachable ? `打标后端可达 · ${result.model || result.url}` : `打标后端不可达：${result.detail}`,
        tone: result.reachable ? 'success' : 'danger',
      });
      await client.invalidateQueries({ queryKey: queryKeys.captionBackend });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '检测打标后端失败', tone: 'danger' });
    } finally {
      setBusy('');
    }
  };

  const testProvider = async () => {
    if (!providerId) return;
    setBusy('provider-test');
    try {
      const result = await source.testModelProvider(providerId);
      if (!result.ok) throw new Error(String(result.detail || 'Provider 连接失败'));
      await client.invalidateQueries({ queryKey: ['model-settings'] });
      pushToast({ message: `Provider 可用 · ${providerId}`, tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '检测 Provider 失败', tone: 'danger' });
    } finally {
      setBusy('');
    }
  };

  return (
    <AppShell
      activeStage="runtimes"
      serverOnline={Boolean(server?.running)}
      statusText="Fizgig / Modal / 放大 / 打标 / Provider"
      datasets={datasets}
      onNavigate={(stage) => navigate(workspaceStagePath(stage))}
      inspectorTitle="后端控制"
      inspectorEyebrow="RUNTIME"
      inspector={<p className={styles.detail}>启动、停止和连通性检测集中在这里（含 Agent/生成用的 Provider）；配置在「工作台设置」里。</p>}
    >
      <Page>
        <PageHeader
          kicker="RUNTIME / BACKENDS"
          title="后端控制"
          description="Fizgig 训练、Modal 唤醒、ComfyUI 放大、JoyCaption/LLM 打标和 Agent/生成 Provider 的状态与启停。"
          actions={<Badge tone="accent" dot>全局</Badge>}
        />

        <div className={styles.grid}>
          <section className={styles.card}>
            <div className={styles.head}>
              <div><span className={styles.kicker}>FIZGIG</span><strong>训练后端</strong></div>
              <Badge tone={fizgig?.connected ? 'accent' : 'warn'} dot>{fizgig?.connected ? '已连接' : '未连接'}</Badge>
            </div>
            <p className={styles.detail}>{fizgig?.detail || '尚未连接 Fizgig'}</p>
            <div className={styles.meta}>
              {fizgig?.url && <code>{fizgig.url}</code>}
              {fizgigInstance && <span>实例 · {fizgigInstance.name}</span>}
              {fizgig?.instances && fizgig.instances.length > 1 && <span>{fizgig.instances.length} 个实例</span>}
              {fizgig?.stats?.device_name && <span>{fizgig.stats.device_name}</span>}
              {modalManaged && <Badge tone="accent">Modal 托管</Badge>}
            </div>
            {fizgigItems.length > 0 && (
              <InstanceStatusList
                items={fizgigItems}
                activeId={fizgig?.active_id}
                linkLabel="打开 Fizgig"
                probe={(instanceId) => source.testFizgigInstance(instanceId, 15)}
              />
            )}
            <div className={styles.statusLine}>
              <span>进程</span>
              <Badge tone={phaseTone(process?.phase)} dot>{fizgigProcessLabel(process?.phase)}</Badge>
              {process?.host && <code>{process.host}</code>}
              {process?.pid && <code>pid {process.pid}</code>}
            </div>
            <p className={styles.detail}>{process?.detail || '填写「Fizgig 训练」里的启动器后，可在这里启动本机/SSH 进程。'}</p>
            {process?.error && <p className={styles.error}>{process.error}</p>}
            <div className={styles.actions}>
              <Button size="sm" icon="refresh" onClick={() => void refreshFizgig()}>刷新</Button>
              <Button size="sm" variant="accent" icon="play" onClick={() => void startFizgig()} disabled={Boolean(busy) || processActive || process?.phase === 'ready' || !process?.start_command || modalManaged}>启动进程</Button>
              <Button size="sm" variant="danger" icon="close" onClick={() => setStopFizgigOpen(true)} disabled={Boolean(busy) || processActive || process?.phase === 'stopped' || (!process?.stop_command && !process?.pid) || modalManaged}>停止进程</Button>
              <Button size="sm" icon="settings" onClick={() => openWorkspaceSettings('fizgig')}>配置</Button>
            </div>
            {process?.logs?.length ? (
              <details className={styles.logs}><summary>{process.logs.length} 行进程日志</summary><pre>{process.logs.slice(-80).join('\n')}</pre></details>
            ) : null}
          </section>

          <section className={styles.card}>
            <div className={styles.head}>
              <div>
                <span className={styles.kicker}>MODAL</span><strong>Agent 唤醒运行时</strong>
                {modalInstance && <span className={styles.detail}>实例 · {modalInstance.name} · {modalInstance.gpu}</span>}
              </div>
              <Badge tone={phaseTone(runtime?.phase)} dot>{modalPhaseLabel(runtime?.phase)}</Badge>
            </div>
            <ModalRuntimeCard
              status={runtime}
              busy={Boolean(busy)}
              onConfigure={() => openWorkspaceSettings('modal')}
              onStart={() => void startModal()}
              onStop={() => setStopModalOpen(true)}
            />
            {modalItems.length > 1 && (
              <InstanceStatusList
                items={modalItems}
                activeId={modalInstances?.active_id}
                label="实例配置状态"
                onlineLabel="配置正常"
                offlineLabel="配置异常"
                probe={async (instanceId) => {
                  const result = await source.checkModalInstance(instanceId);
                  return {
                    reachable: result.configured,
                    detail: result.configured
                      ? '项目目录、app.py 与 Modal CLI 正常'
                      : '项目目录、app.py 或 Modal CLI 未就绪',
                    url: result.project_dir,
                  };
                }}
              />
            )}
          </section>

          <section className={styles.card}>
            <div className={styles.head}>
              <div><span className={styles.kicker}>UPSCALE / COMFYUI</span><strong>放大后端</strong></div>
              <Badge tone={comfyStatus?.reachable ? 'accent' : comfyConfig?.url ? 'danger' : 'default'} dot>
                {comfyStatus?.reachable ? '可达' : comfyConfig?.url ? '不可达' : '未配置'}
              </Badge>
            </div>
            <p className={styles.detail}>{comfyStatus?.detail || '在「放大后端」设置 ComfyUI 地址和工作流。'}</p>
            <div className={styles.meta}>
              {comfyConfig?.url && <code>{comfyConfig.url}</code>}
              {comfyInstance && <span>实例 · {comfyInstance.name}</span>}
              {(comfyConfig?.instances.length ?? 0) > 1 && <span>{comfyConfig?.instances.length} 个实例</span>}
              <span>短边上限 {comfyConfig?.max_short_edge || 1280}px</span>
              <span>{comfyConfig?.workflow ? '自定义工作流' : '内置 SeedVR2'}</span>
            </div>
            {comfyItems.length > 1 && (
              <InstanceStatusList
                items={comfyItems}
                activeId={comfyConfig?.active_id}
                probe={(instanceId) => source.testComfyInstance(instanceId, 5)}
              />
            )}
            <div className={styles.actions}>
              <Button size="sm" icon="refresh" onClick={() => void client.invalidateQueries({ queryKey: queryKeys.comfy(comfyConfig?.url || '') })} disabled={!comfyConfig?.url}>检测连接</Button>
              <Button size="sm" icon="settings" onClick={() => openWorkspaceSettings('upscale')}>配置</Button>
            </div>
          </section>

          <section className={styles.card}>
            <div className={styles.head}>
              <div>
                <span className={styles.kicker}>CAPTION / VLM</span><strong>打标后端</strong>
                {captionInstance && <span className={styles.detail}>实例 · {captionInstance.name}</span>}
              </div>
              <Badge tone={caption?.status.reachable ? 'accent' : 'warn'} dot>{caption?.status.reachable ? '可达' : '未连接'}</Badge>
            </div>
            <p className={styles.detail}>{caption?.status.detail || '在「打标后端」选择 JoyCaption 或 OpenAI 兼容 LLM。'}</p>
            <div className={styles.meta}>
              <Badge>{caption?.backend === 'openai' ? 'OpenAI 兼容 LLM' : '内置 JoyCaption'}</Badge>
              {caption?.status.url && <code>{caption.status.url}</code>}
              {caption?.backend === 'openai' && caption.openai.model && <span>{caption.openai.model}</span>}
            </div>
            {captionItems.length > 1 && (
              <InstanceStatusList
                items={captionItems}
                activeId={captionInstances?.active_id}
                probe={(instanceId) => source.testCaptionInstance(instanceId)}
              />
            )}
            <div className={styles.actions}>
              <Button size="sm" variant="accent" icon="play" onClick={() => void startCaption()} disabled={Boolean(busy) || caption?.backend === 'openai' || caption?.status.running}>启动服务</Button>
              <Button size="sm" variant="danger" icon="close" onClick={() => setStopCaptionOpen(true)} disabled={Boolean(busy) || caption?.backend === 'openai' || !caption?.status.running || (caption?.status.refcount ?? 0) > 0}>停止服务</Button>
              <Button size="sm" icon="server" onClick={() => void checkCaption()} disabled={Boolean(busy)}>检测</Button>
              <Button size="sm" icon="settings" onClick={() => openWorkspaceSettings('caption')}>配置</Button>
            </div>
          </section>

          <section className={styles.card}>
            <div className={styles.head}>
              <div><span className={styles.kicker}>PI AGENT / RUNTIME</span><strong>Pi Agent</strong></div>
              <Badge tone={agentStatus ? (agentStatus.available ? 'accent' : 'danger') : 'default'} dot>
                {agentStatus ? (agentStatus.available ? '可用' : '不可用') : '读取中'}
              </Badge>
            </div>
            <p className={styles.detail}>
              {agentStatus?.available
                ? `${agentStatus.runtime_version || 'Pi Agent'} · ${agentStatus.model_name || '默认模型'}`
                : agentStatus?.error || '正在读取 Pi Agent 运行时…'}
            </p>
            <div className={styles.meta}>
              {agentStatus?.model && <code>{agentStatus.model.provider_id}/{agentStatus.model.model_id}</code>}
              {agentStatus?.agent_dir && <span>{agentStatus.agent_dir}</span>}
              <span>{agentStatus?.shell_available ? 'shell 沙箱可用' : 'shell 不可用'}</span>
            </div>
            <div className={styles.statusLine}>
              <span>运行中</span><span>{agentStatus?.running ?? 0}</span>
              <span>Node</span><span>{agentStatus?.node_version || '—'}</span>
              {agentStatus?.warnings?.length ? <span>{agentStatus.warnings.length} 条配置警告</span> : null}
            </div>
            <div className={styles.actions}>
              <Button size="sm" icon="settings" onClick={() => openWorkspaceSettings('agent')}>查看运行时</Button>
            </div>
          </section>

          <section className={styles.card}>
            <div className={styles.head}>
              <div><span className={styles.kicker}>AUXILIARY / MODELS</span><strong>辅助模型</strong></div>
              <Badge tone={provider.tone} dot>{provider.label}</Badge>
            </div>
            <p className={styles.detail}>{provider.detail}</p>
            <div className={styles.meta}>
              {providerSettings?.provider && (
                <>
                  <Badge tone="accent">Studio</Badge>
                  <span>{providerSettings.provider.name}</span>
                </>
              )}
              {providerSettings?.provider?.base_url && <code>{providerSettings.provider.base_url}</code>}
              {providerModel && <code>{providerModel}</code>}
            </div>
            <div className={styles.statusLine}>
              <span>鉴权</span>
              <span>{providerSettings?.provider?.has_token ? '已配置' : '无密钥'}</span>
              <span>{providerSettings?.models.length ?? 0} 个模型</span>
              <span>{providerSettings?.providers.length ?? 0} 个 Provider</span>
              {providerSettings?.models_cached && <span>模型列表来自缓存</span>}
            </div>
            <div className={styles.actions}>
              <Button size="sm" icon="refresh" onClick={() => void testProvider()} disabled={Boolean(busy) || !providerId}>检测</Button>
              <Button size="sm" icon="settings" onClick={() => openWorkspaceSettings('providers')}>配置</Button>
            </div>
          </section>
        </div>
      </Page>

      <ConfirmDialog
        open={stopFizgigOpen}
        title="停止 Fizgig 进程？"
        message={activeJob
          ? `队列中的「${activeJob.name}」还在训练。停止 Fizgig 会关闭进程并中断当前训练；已保存的 epoch 保留。`
          : '会执行停止命令并关闭 Fizgig 进程；数据集和已保存的 LoRA 不受影响。'}
        confirmLabel="停止进程"
        dangerous
        onClose={() => setStopFizgigOpen(false)}
        onConfirm={() => void stopFizgig()}
      />
      <ConfirmDialog
        open={stopModalOpen}
        title="停止 Modal 并释放 GPU？"
        message={activeJob
          ? `队列中的「${activeJob.name}」还在训练。停止 Modal 会中断当前训练；已提交到 Volume 的 epoch 会保留。`
          : '停止后 Fizgig 和 Modal GPU 容器会退出，模型、数据集和训练产物仍保留在 Volume。'}
        confirmLabel="停止并释放"
        dangerous
        onClose={() => setStopModalOpen(false)}
        onConfirm={() => void stopModal()}
      />
      <ConfirmDialog
        open={stopCaptionOpen}
        title="停止本地打标服务？"
        message="只停止 Studio 启动的 JoyCaption 服务；正在运行的打标任务会失败。外部 LLM 不受影响。"
        confirmLabel="停止服务"
        dangerous
        onClose={() => setStopCaptionOpen(false)}
        onConfirm={() => void stopCaption()}
      />
    </AppShell>
  );
}
