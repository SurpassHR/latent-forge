import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Badge, Button, Field, IconButton, Input, Select, useToast } from '@xmsthc/studio-ui';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import type { ComfyEndpoint, ComfyUIConfig } from '../../api/types';
import styles from './BackendSettings.module.css';

export function UpscaleBackendPanel() {
  const source = useStudioSource();
  const client = useQueryClient();
  const navigate = useWorkspaceNavigate();
  const { pushToast } = useToast();
  const configQuery = useQuery({
    queryKey: queryKeys.comfyConfig,
    queryFn: () => source.getComfyConfig(),
    retry: 0,
  });
  const [comfyUrl, setComfyUrl] = useState('');
  const [workflow, setWorkflow] = useState('');
  const [maxShortEdge, setMaxShortEdge] = useState(1280);
  const [proxyToken, setProxyToken] = useState('');
  const [reachable, setReachable] = useState<boolean | null>(null);
  const [detail, setDetail] = useState('');
  const [checking, setChecking] = useState(false);
  const [endpointName, setEndpointName] = useState('');
  const [endpointBusy, setEndpointBusy] = useState('');
  const [editingEndpoint, setEditingEndpoint] = useState('');
  const [editName, setEditName] = useState('');
  const [editUrl, setEditUrl] = useState('');
  const [editToken, setEditToken] = useState('');
  const endpoints = configQuery.data?.endpoints ?? [];

  useEffect(() => {
    if (!configQuery.data) return;
    setComfyUrl((current) => current || configQuery.data.url || '');
    setWorkflow((current) => current || configQuery.data.workflow || '');
    setMaxShortEdge(configQuery.data.max_short_edge || 1280);
  }, [configQuery.data]);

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
      /* keep the panel usable even if a background save fails */
    }
  };

  const applyEndpointConfig = (config: ComfyUIConfig) => {
    client.setQueryData(queryKeys.comfyConfig, config);
    setComfyUrl(config.url);
    setProxyToken('');
    setReachable(null);
    setDetail('');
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
      setDetail(result.detail);
      await saveNetworkSettings();
    } catch (error) {
      setReachable(false);
      setDetail(error instanceof Error ? error.message : '检测失败');
    } finally {
      setChecking(false);
    }
  };

  return (
    <div className={styles.body}>
      <header className={styles.hero}>
        <span>UPSCALE / COMFYUI</span>
        <h3>放大后端</h3>
        <p>SeedVR2 通过 ComfyUI 执行。这里保存连接、工作流和 T4 门控；放大页只负责提交任务。</p>
      </header>

      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <div><span className={styles.kicker}>01 · COMFYUI</span><strong>连接与已保存端点</strong></div>
          <Badge tone={reachable === true ? 'accent' : reachable === false ? 'danger' : 'default'} dot>
            {reachable === true ? '可达' : reachable === false ? '不可达' : '未检测'}
          </Badge>
        </div>
        <div className={styles.fields}>
          <Field label="ComfyUI 地址">
            <Input value={comfyUrl} onChange={(event) => setComfyUrl(event.target.value)} onBlur={() => void saveNetworkSettings()} placeholder="http://127.0.0.1:8188" />
          </Field>
          <Field label="Modal 代理令牌" hint={configQuery.data?.has_proxy_token ? '已保存；留空保持不变' : 'Modal App 使用 requires_proxy_auth 时填写'}>
            <Input type="password" value={proxyToken} onChange={(event) => setProxyToken(event.target.value)} onBlur={() => void saveNetworkSettings()} placeholder={configQuery.data?.has_proxy_token ? '已保存' : 'wk-…ws-…'} />
          </Field>
        </div>
        <div className={styles.fields}>
          <Field label="保存名称" hint="留空自动使用主机名">
            <Input value={endpointName} onChange={(event) => setEndpointName(event.target.value)} placeholder="例如 Modal T4" />
          </Field>
          <div className={styles.actions}>
            <Button size="sm" icon="plus" onClick={() => void saveEndpoint()} disabled={!comfyUrl.trim() || Boolean(endpointBusy)}>
              {endpointBusy === 'new' ? '保存中…' : '保存到列表'}
            </Button>
          </div>
        </div>
        <div className={styles.endpointList}>
          <div className={styles.endpointListHead}><span>已保存连接</span><span>{endpoints.length}</span></div>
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
              <div className={`${styles.endpointRow} ${active ? styles.endpointRowActive : ''}`} key={endpoint.id}>
                <button type="button" className={styles.endpointPick} onClick={() => void selectEndpoint(endpoint.id)} disabled={Boolean(endpointBusy)} title={`使用 ${endpoint.url}`}>
                  <strong>{endpoint.name}</strong><span>{endpoint.url}</span>
                </button>
                <Badge tone={endpoint.has_proxy_token ? 'accent' : 'default'}>{endpoint.has_proxy_token ? '令牌' : '无令牌'}</Badge>
                <IconButton icon="settings" label={`编辑 ${endpoint.name}`} onClick={() => beginEditEndpoint(endpoint)} disabled={Boolean(endpointBusy)} />
                <IconButton icon="trash" label={`删除 ${endpoint.name}`} onClick={() => void deleteEndpoint(endpoint.id)} disabled={Boolean(endpointBusy)} />
              </div>
            );
          })}
        </div>
      </section>

      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <div><span className={styles.kicker}>02 · GATE & WORKFLOW</span><strong>门控与自定义工作流</strong></div>
        </div>
        <Field label="T4 短边上限" hint="1280 默认；1536 可能 OOM">
          <Select value={String(maxShortEdge)} onChange={(event) => { const value = Number(event.target.value); setMaxShortEdge(value); void saveNetworkSettings(comfyUrl, workflow, value); }}>
            <option value="1024">1024 · 最稳</option>
            <option value="1280">1280 · 推荐</option>
            <option value="1536">1536 · 高风险</option>
          </Select>
        </Field>
        <Field label="API 格式 .json" hint="留空使用内置 SeedVR2">
          <Input value={workflow} onChange={(event) => setWorkflow(event.target.value)} onBlur={() => void saveNetworkSettings()} placeholder="/path/to/workflow.json" />
        </Field>
        <div className={styles.actions}>
          <Button icon="server" onClick={() => void checkConnection()} disabled={checking}>{checking ? '检测中…' : '检测连接'}</Button>
          <Button icon="play" onClick={() => navigate('/runtimes')}>去后端控制</Button>
        </div>
        <p className={styles.hint}>首次检测/放大会唤醒 T4，冷启动约 1–3 分钟并产生 GPU 费用。</p>
        {reachable !== null && (
          <div className={`${styles.connection} ${reachable ? styles.connected : styles.disconnected}`}>
            <span />
            <div><strong>{reachable ? 'ComfyUI 可达' : 'ComfyUI 不可达'}</strong><small>{detail || '没有更多细节'}</small></div>
          </div>
        )}
      </section>
    </div>
  );
}
