import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Badge, Button, ConfirmDialog, EmptyState, Field, Input, Modal, Select, useToast } from '@xmsthc/studio-ui';
import { useCaptionBackend, useModelSettings } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import type { CaptionInstance, CaptionInstanceInput, CaptionInstances, CaptionLocalConfig, CaptionOpenAIConfig, ModelProvider } from '../../api/types';
import styles from './SettingsPage.module.css';
import backend from './BackendSettings.module.css';

const INSTANCES_KEY = ['caption-instances'] as const;

type Kind = 'local' | 'openai';

type Draft = { id: string; name: string; backend: Kind; local: CaptionLocalConfig; openai: CaptionOpenAIConfig; apiKey: string };

const EMPTY_LOCAL: CaptionLocalConfig = { models_dir: '', model_file: '', mmproj_file: '', port: 8765, llama_server: '' };
const EMPTY_OPENAI: CaptionOpenAIConfig = { base_url: '', model: '', has_api_key: false, provider_id: '', max_tokens: 512, timeout: 180, temperature: 0.6, top_p: 0.9 };
const EMPTY_DRAFT: Draft = { id: '', name: '', backend: 'local', local: EMPTY_LOCAL, openai: EMPTY_OPENAI, apiKey: '' };

function toDraft(instance: CaptionInstance): Draft {
  return { id: instance.id, name: instance.name, backend: instance.backend, local: { ...instance.local }, openai: { ...instance.openai }, apiKey: '' };
}

function kindLabel(kind: Kind): string {
  return kind === 'local' ? '内置 JoyCaption' : 'OpenAI 兼容 LLM';
}

function endpointOf(instance: CaptionInstance, providers: ModelProvider[] = []): string {
  if (instance.backend === 'openai') {
    const providerId = instance.openai.provider_id;
    if (providerId) {
      const provider = providers.find((item) => item.id === providerId);
      return `Provider · ${provider?.name || providerId}`;
    }
    return instance.openai.base_url || '未填写 Base URL';
  }
  return instance.local.models_dir || '自动查找模型目录';
}

function diffLocal(next: CaptionLocalConfig, current: CaptionLocalConfig): Partial<CaptionLocalConfig> | undefined {
  const patch: Record<string, string | number> = {};
  for (const key of Object.keys(next) as (keyof CaptionLocalConfig)[]) {
    if (next[key] !== current[key]) patch[key] = next[key];
  }
  return Object.keys(patch).length ? (patch as Partial<CaptionLocalConfig>) : undefined;
}

function diffOpenAI(next: CaptionOpenAIConfig, current: CaptionOpenAIConfig): Partial<Omit<CaptionOpenAIConfig, 'has_api_key'>> | undefined {
  const patch: Record<string, string | number> = {};
  for (const key of ['base_url', 'model', 'provider_id', 'max_tokens', 'timeout', 'temperature', 'top_p'] as const) {
    if (next[key] !== current[key]) patch[key] = next[key];
  }
  return Object.keys(patch).length ? (patch as Partial<Omit<CaptionOpenAIConfig, 'has_api_key'>>) : undefined;
}

export function CaptionBackendPanel() {
  const source = useStudioSource();
  const client = useQueryClient();
  const navigate = useWorkspaceNavigate();
  const { pushToast } = useToast();
  const service = useCaptionBackend().data;
  const providers = useModelSettings().data?.providers ?? [];
  const instancesQuery = useQuery({ queryKey: INSTANCES_KEY, queryFn: () => source.getCaptionInstances(), retry: 0 });
  const data = instancesQuery.data;
  const instances = data?.instances ?? [];
  const [selectedId, setSelectedId] = useState('');
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [detail, setDetail] = useState('');
  const [createOpen, setCreateOpen] = useState(false);
  const [createDraft, setCreateDraft] = useState<Draft>(EMPTY_DRAFT);
  const [deleteTarget, setDeleteTarget] = useState<CaptionInstance | null>(null);
  const [modelRefresh, setModelRefresh] = useState(0);
  const [modelBaseUrl, setModelBaseUrl] = useState('');

  useEffect(() => {
    if (!data) return;
    setSelectedId((current) => (current && data.instances.some((item) => item.id === current) ? current : data.active_id || data.instances[0]?.id || ''));
  }, [data]);

  const selected = instances.find((item) => item.id === selectedId) ?? null;
  const current = instances.find((item) => item.id === data?.active_id) ?? null;
  const isCurrent = Boolean(selected && selected.id === data?.active_id);
  const serviceLocal = current?.backend !== 'openai';

  useEffect(() => {
    const target = data?.instances.find((item) => item.id === selectedId);
    if (!target) return;
    // 同一实例刷新时保留刚刚输入的 API Key；换实例时清空。
    setDraft((previous) => ({ ...toDraft(target), apiKey: previous.id === target.id ? previous.apiKey : '' }));
  }, [data, selectedId]);

  useEffect(() => {
    setModelBaseUrl('');
    setModelRefresh(0);
  }, [selectedId, draft.backend, draft.openai.provider_id]);

  useEffect(() => {
    if (draft.backend !== 'openai' || draft.openai.provider_id) return;
    const value = draft.openai.base_url.trim();
    const timer = window.setTimeout(() => setModelBaseUrl(value), 450);
    return () => window.clearTimeout(timer);
  }, [draft.backend, draft.openai.base_url, draft.openai.provider_id]);

  const modelBaseReady = !draft.openai.provider_id
    && modelBaseUrl === draft.openai.base_url.trim() ? modelBaseUrl : '';
  const captionModelsQuery = useQuery({
    queryKey: ['caption-models', selected?.id || '', draft.openai.provider_id, modelBaseReady, modelRefresh],
    queryFn: () => source.discoverCaptionModels({
      instance_id: selected?.id || '',
      provider_id: draft.openai.provider_id,
      base_url: draft.openai.provider_id ? '' : modelBaseReady,
      api_key: draft.apiKey,
      refresh: modelRefresh > 0,
    }),
    enabled: Boolean(selected && draft.backend === 'openai'
      && (draft.openai.provider_id || modelBaseReady)),
    staleTime: 30_000,
    retry: 0,
  });
  const captionModels = (captionModelsQuery.data?.models ?? []).filter((model) =>
    model.supports_images !== false
    && !/(^|[/_-])(embed|embedding|rerank)/i.test(model.id));
  const captionModelDetail = captionModelsQuery.data?.detail
    || (captionModelsQuery.error instanceof Error ? captionModelsQuery.error.message : '');

  const fail = (reason: unknown, fallback: string) => {
    const message = reason instanceof Error ? reason.message : fallback;
    setError(message);
    pushToast({ message, tone: 'danger' });
  };

  const refresh = async (next: CaptionInstances) => {
    client.setQueryData(INSTANCES_KEY, next);
    await client.invalidateQueries({ queryKey: queryKeys.captionBackend });
  };

  const patchLocal = (patch: Partial<CaptionLocalConfig>) => setDraft({ ...draft, local: { ...draft.local, ...patch } });
  const patchOpenAi = (patch: Partial<CaptionOpenAIConfig>) => setDraft({ ...draft, openai: { ...draft.openai, ...patch } });

  const refreshModels = () => {
    if (!draft.openai.provider_id) setModelBaseUrl(draft.openai.base_url.trim());
    setModelRefresh((value) => value + 1);
  };

  const pendingPatch = (): CaptionInstanceInput => {
    const input: CaptionInstanceInput = {};
    if (!selected) return input;
    if (draft.name.trim() && draft.name.trim() !== selected.name) input.name = draft.name.trim();
    if (draft.backend !== selected.backend) input.backend = draft.backend;
    const localPatch = diffLocal(draft.local, selected.local);
    if (localPatch) input.local = localPatch;
    const openaiPatch = diffOpenAI(draft.openai, selected.openai);
    if (openaiPatch || draft.apiKey.trim()) {
      input.openai = { ...(openaiPatch ?? {}), ...(draft.apiKey.trim() ? { api_key: draft.apiKey.trim() } : {}) };
    }
    return input;
  };

  const save = async () => {
    if (!selected) return;
    if (draft.backend === 'openai' && !draft.openai.model.trim()) {
      setError('请选择 OpenAI 兼容模型');
      pushToast({ message: '请选择 OpenAI 兼容模型', tone: 'danger' });
      return;
    }
    const input = pendingPatch();
    if (!input.name && !input.backend && !input.local && !input.openai) {
      pushToast({ message: '没有需要保存的改动', tone: 'default' });
      return;
    }
    setBusy('save'); setError(''); setDetail('');
    try {
      await refresh(await source.updateCaptionInstance(selected.id, input));
      setDraft((previous) => ({ ...previous, apiKey: '' }));
      pushToast({ message: `实例「${draft.name.trim() || selected.name}」已保存`, tone: 'success' });
    } catch (reason) {
      fail(reason, '保存打标实例失败');
    } finally { setBusy(''); }
  };

  const test = async (instance: CaptionInstance | null) => {
    if (!instance) { pushToast({ message: '还没有打标实例可以检测', tone: 'danger' }); return; }
    setBusy('test'); setError('');
    try {
      // 检测屏幕上看到的东西：刚选的 Provider 等未保存改动先落盘，再探测。
      if (selected && instance.id === selected.id) {
        const input = pendingPatch();
        if (Object.keys(input).length) {
          await refresh(await source.updateCaptionInstance(selected.id, input));
          setDraft((previous) => ({ ...previous, apiKey: '' }));
        }
      }
      const result = await source.testCaptionInstance(instance.id);
      setDetail(`${result.reachable ? '可达' : '不可达'} · ${result.url || '未填地址'} · ${result.detail}`);
      if (!result.reachable) setError(result.detail || `${result.url} 未响应`);
      pushToast({ message: `「${instance.name}」${result.reachable ? '可达' : '不可达'}：${result.detail || result.url}`, tone: result.reachable ? 'success' : 'danger' });
    } catch (reason) {
      fail(reason, '检测打标实例失败');
    } finally { setBusy(''); }
  };

  const setCurrent = async () => {
    if (!selected) return;
    setBusy('select'); setError('');
    try {
      await refresh(await source.selectCaptionInstance(selected.id));
      pushToast({ message: `已将「${selected.name}」设为当前实例`, tone: 'success' });
    } catch (reason) {
      fail(reason, '切换当前实例失败');
    } finally { setBusy(''); }
  };

  const startService = async () => {
    setBusy('start'); setError('');
    try {
      await source.startCaptionBackend();
      await client.invalidateQueries({ queryKey: queryKeys.captionBackend });
      pushToast({ message: '内置 JoyCaption 服务已启动', tone: 'success' });
    } catch (reason) {
      fail(reason, '启动打标服务失败');
    } finally { setBusy(''); }
  };

  const stopService = async () => {
    setBusy('stop'); setError('');
    try {
      await source.stopCaptionBackend();
      await client.invalidateQueries({ queryKey: queryKeys.captionBackend });
      pushToast({ message: '内置 JoyCaption 服务已停止', tone: 'success' });
    } catch (reason) {
      fail(reason, '停止打标服务失败');
    } finally { setBusy(''); }
  };

  const create = async () => {
    if (createDraft.backend === 'openai' && !createDraft.openai.model.trim()) {
      setError('请选择 OpenAI 兼容模型');
      pushToast({ message: '请选择 OpenAI 兼容模型', tone: 'danger' });
      return;
    }
    setBusy('create'); setError('');
    try {
      const input: CaptionInstanceInput = { name: createDraft.name.trim(), backend: createDraft.backend };
      if (createDraft.backend === 'local') {
        input.local = { models_dir: createDraft.local.models_dir.trim(), port: createDraft.local.port };
      } else {
        input.openai = { base_url: createDraft.openai.base_url.trim(), model: createDraft.openai.model.trim() };
        if (createDraft.apiKey.trim()) input.openai.api_key = createDraft.apiKey.trim();
      }
      const next = await source.createCaptionInstance(input);
      await refresh(next);
      const created = next.instances.find((item) => !instances.some((old) => old.id === item.id));
      if (created) setSelectedId(created.id);
      setCreateOpen(false); setCreateDraft(EMPTY_DRAFT);
      pushToast({ message: '打标实例已新增', tone: 'success' });
    } catch (reason) {
      fail(reason, '新增打标实例失败');
    } finally { setBusy(''); }
  };

  const remove = async () => {
    const target = deleteTarget;
    if (!target) return;
    setDeleteTarget(null); setBusy('delete'); setError('');
    try {
      await refresh(await source.deleteCaptionInstance(target.id));
      pushToast({ message: `已删除「${target.name}」`, tone: 'success' });
    } catch (reason) {
      fail(reason, '删除打标实例失败');
    } finally { setBusy(''); }
  };

  const onlyOne = instances.length <= 1;

  return (
    <div className={styles.panel}>
      <div className={styles.panelHead}>
        <div>
          <span className={styles.label}>CAPTION / VLM</span>
          <h2>打标后端实例</h2>
          <p>每个实例是一套打标配置：内置 JoyCaption 走本地 llama-server，或任意 OpenAI 兼容的视觉 LLM；打标只使用「当前」实例。</p>
        </div>
        <div className={styles.panelActions}>
          <Button icon="refresh" onClick={() => void instancesQuery.refetch()} disabled={instancesQuery.isFetching}>刷新实例</Button>
          <Button variant="primary" icon="plus" onClick={() => { setCreateDraft(EMPTY_DRAFT); setCreateOpen(true); }}>新增实例</Button>
        </div>
      </div>

      <section className={backend.section}>
        <div className={backend.sectionHead}>
          <div><span className={backend.kicker}>SERVICE</span><strong>内置 JoyCaption 服务</strong><span>当前实例：{current?.name || '尚未读取到实例'} · {current ? kindLabel(current.backend) : '读取中'}</span></div>
          <Badge tone={service?.status.reachable ? 'accent' : 'warn'} dot>{service?.status.reachable ? '可达' : '未连接'}</Badge>
        </div>
        <div className={backend.statusLine}>
          <span>{service?.status.detail || '正在读取打标服务状态…'}</span>
          <code>{service?.status.url || '未启动'}</code>
          <code>{current?.backend === 'openai' ? current.openai.model || '未填写模型' : current?.local.model_file || '自动选择 Q4_K'}</code>
        </div>
        <div className={backend.statusLine}>
          <span>占用 {service?.status.refcount ?? 0} 个会话 · {service?.status.manual ? '手动启动' : '按需启动'}</span>
          {!serviceLocal && <span>当前实例走 OpenAI 兼容接口，本地服务不参与</span>}
        </div>
        <div className={backend.actions}>
          <Button icon="play" onClick={() => void startService()} loading={busy === 'start'} disabled={!serviceLocal || Boolean(busy)}>启动服务</Button>
          <Button icon="stop" onClick={() => void stopService()} loading={busy === 'stop'} disabled={!serviceLocal || Boolean(busy)}>停止服务</Button>
          <Button icon="refresh" onClick={() => void test(current)} loading={busy === 'test'} disabled={Boolean(busy)}>检测当前实例</Button>
          <Button icon="server" onClick={() => navigate('/runtimes')}>去后端控制</Button>
        </div>
        <p className={backend.hint}>服务只在「当前」实例是内置 JoyCaption 时才有意义；启动/停止也随时可以在「后端控制」页操作。</p>
      </section>

      {error && <p className={styles.error}>{error}</p>}
      {instancesQuery.isLoading ? <div className={styles.loading}>正在读取打标实例…</div> : instancesQuery.isError ? (
        <EmptyState icon="warning" title="无法读取打标实例" action={<Button onClick={() => instancesQuery.refetch()}>重试</Button>}>
          {instancesQuery.error instanceof Error ? instancesQuery.error.message : '服务端没有返回实例列表。'}
        </EmptyState>
      ) : (
        <div className={styles.layout}>
          <section className={styles.providerColumn}>
            <div className={styles.sectionHead}><span className={styles.label}>INSTANCES</span><Button size="sm" icon="plus" onClick={() => { setCreateDraft(EMPTY_DRAFT); setCreateOpen(true); }}>新增</Button></div>
            <div className={styles.providers}>
              {instances.map((item) => (
                <button type="button" key={item.id} className={`${styles.providerCard} ${item.id === selectedId ? styles.providerActive : ''}`} onClick={() => setSelectedId(item.id)}>
                  <div><strong>{item.name}</strong>{item.id === data?.active_id && <Badge tone="accent">当前</Badge>}</div>
                  <code>{endpointOf(item, providers)}</code>
                  <div>
                    <Badge tone={item.backend === 'openai' ? 'warn' : 'default'}>{kindLabel(item.backend)}</Badge>
                    {item.backend === 'openai' && item.openai.has_api_key && <Badge tone="accent">令牌</Badge>}
                  </div>
                </button>
              ))}
              {!instances.length && <p className={styles.empty}>还没有打标实例，先新增一个。</p>}
            </div>
          </section>

          <section className={styles.modelColumn}>
            <div className={styles.sectionHead}>
              <div><span className={styles.label}>INSTANCE</span><h2>{selected?.name || '选择实例'}</h2></div>
              <Badge tone={isCurrent ? 'accent' : 'default'} dot>{isCurrent ? '当前实例' : '非当前'}</Badge>
            </div>
            {selected ? (
              <div className={styles.form}>
                <div className={backend.fields}>
                  <Field label="名称"><Input value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} placeholder="内置 JoyCaption" /></Field>
                  <Field label="打标方式" hint="切换后只显示对应后端的字段"><Select value={draft.backend} onChange={(event) => setDraft({ ...draft, backend: event.target.value === 'openai' ? 'openai' : 'local' })}><option value="local">内置 JoyCaption</option><option value="openai">OpenAI 兼容 LLM</option></Select></Field>
                </div>

                {draft.backend === 'local' ? (
                  <>
                    <div className={backend.fields}>
                      <Field label="模型目录" hint="留空使用 ./models 或同级 lora-dataset-pipeline/models"><Input value={draft.local.models_dir} onChange={(event) => patchLocal({ models_dir: event.target.value })} placeholder="自动查找" /></Field>
                      <Field label="llama-server 路径" hint="留空从 PATH 查找"><Input value={draft.local.llama_server} onChange={(event) => patchLocal({ llama_server: event.target.value })} placeholder="/opt/homebrew/bin/llama-server" /></Field>
                    </div>
                    <div className={backend.fields3}>
                      <Field label="模型文件" hint="留空自动选 Q4_K"><Input value={draft.local.model_file} onChange={(event) => patchLocal({ model_file: event.target.value })} placeholder="joycaption-q4.gguf" /></Field>
                      <Field label="mmproj 文件" hint="留空自动查找"><Input value={draft.local.mmproj_file} onChange={(event) => patchLocal({ mmproj_file: event.target.value })} placeholder="mmproj.gguf" /></Field>
                      <Field label="端口"><Input type="number" min={1024} max={65535} value={draft.local.port} onChange={(event) => patchLocal({ port: Math.max(1024, Number(event.target.value) || 8765) })} /></Field>
                    </div>
                    <p className={backend.hint}>内置服务按需启动并在同一进程内复用；换端口后需要重启服务。</p>
                  </>
                ) : (
                  <>
                    <Field label="Provider" hint="选「辅助模型」里的 Provider 就直接借用它的地址与密钥，不必再填 Base URL / API Key">
                      <Select value={draft.openai.provider_id} onChange={(event) => patchOpenAi({ provider_id: event.target.value })}>
                        <option value="">手动填写</option>
                        {providers.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
                      </Select>
                    </Field>
                    <div className={backend.fields}>
                      {!draft.openai.provider_id && (
                        <Field label="Base URL" hint="例如 https://api.openai.com/v1"><Input value={draft.openai.base_url} onChange={(event) => patchOpenAi({ base_url: event.target.value })} placeholder="https://…/v1" /></Field>
                      )}
                      <Field
                        label="模型"
                        hint={draft.openai.provider_id
                          ? '从 Provider 的 /models 自动获取；地址与密钥由 Provider 提供'
                          : '填写 Base URL 后自动获取；也可以手动输入'}
                      >
                        {captionModelsQuery.isLoading && !captionModels.length ? (
                          <Select disabled><option>正在获取模型…</option></Select>
                        ) : captionModels.length ? (
                          <Select value={draft.openai.model} onChange={(event) => patchOpenAi({ model: event.target.value })}>
                            <option value="">选择模型…</option>
                            {draft.openai.model && !captionModels.some((model) => model.id === draft.openai.model) && (
                              <option value={draft.openai.model}>{draft.openai.model}（当前值）</option>
                            )}
                            {captionModels.map((model) => (
                              <option key={model.id} value={model.id}>
                                {model.id}{model.display_name && model.display_name !== model.id ? ` · ${model.display_name}` : ''}
                              </option>
                            ))}
                          </Select>
                        ) : (
                          <Input value={draft.openai.model} onChange={(event) => patchOpenAi({ model: event.target.value })} placeholder="gpt-4o-mini / qwen-vl …" />
                        )}
                      </Field>
                    </div>
                    <div className={backend.actions}>
                      <Button
                        size="sm"
                        icon="refresh"
                        onClick={refreshModels}
                        loading={captionModelsQuery.isFetching}
                        disabled={!draft.openai.provider_id && !draft.openai.base_url.trim()}
                      >获取模型列表</Button>
                      {captionModelDetail && (
                        <span className={captionModelsQuery.data?.status === 'error' ? styles.error : backend.hint}>
                          {captionModelDetail}
                        </span>
                      )}
                    </div>
                    <div className={backend.fields3}>
                      {!draft.openai.provider_id && (
                        <Field label="API Key" hint="只保存在本机，不会返回浏览器"><Input type="password" value={draft.apiKey} onChange={(event) => setDraft({ ...draft, apiKey: event.target.value })} placeholder={draft.openai.has_api_key ? '已保存；留空保持不变' : 'sk-…'} /></Field>
                      )}
                      <Field label="max tokens"><Input type="number" min={16} max={8192} value={draft.openai.max_tokens} onChange={(event) => patchOpenAi({ max_tokens: Math.max(16, Number(event.target.value) || 512) })} /></Field>
                      <Field label="timeout（秒）"><Input type="number" min={10} max={1800} value={draft.openai.timeout} onChange={(event) => patchOpenAi({ timeout: Math.max(10, Number(event.target.value) || 180) })} /></Field>
                    </div>
                    <div className={backend.fields3}>
                      <Field label="temperature"><Input type="number" step="0.1" min={0} max={2} value={draft.openai.temperature} onChange={(event) => patchOpenAi({ temperature: Math.max(0, Math.min(2, Number(event.target.value) || 0)) })} /></Field>
                      <Field label="top_p"><Input type="number" step="0.05" min={0} max={1} value={draft.openai.top_p} onChange={(event) => patchOpenAi({ top_p: Math.max(0, Math.min(1, Number(event.target.value) || 0)) })} /></Field>
                    </div>
                    <p className={backend.hint}>
                      请求按模型原生协议发送到 <code>chat/completions</code> 或 <code>responses</code>，图片以 image 输入传入；
                      {draft.openai.provider_id
                        ? ' 地址与密钥在运行时从 Provider 解析，不会写进 caption.json。'
                        : ' 留空 API Key 表示沿用已保存的令牌。'}
                    </p>
                  </>
                )}

                {detail && <p className={backend.hint}>{detail}</p>}
                <div className={backend.actions}>
                  <Button variant="primary" icon="check" onClick={() => void save()} loading={busy === 'save'}>{busy === 'save' ? '保存中…' : '保存修改'}</Button>
                  <Button icon="refresh" onClick={() => void test(selected)} loading={busy === 'test'} disabled={Boolean(busy)}>{busy === 'test' ? '检测中…' : '检测'}</Button>
                </div>
              </div>
            ) : <p className={styles.empty}>选择左侧实例进行编辑。</p>}
          </section>
        </div>
      )}

      <div className={styles.defaultBar}>
        <div>
          <span className={styles.label}>CURRENT INSTANCE</span>
          <strong>{current?.name || '未选择实例'}</strong>
          <code>{current ? endpointOf(current, providers) : '没有当前实例'}</code>
        </div>
        <div className={styles.defaultActions}>
          <Button variant="quiet" icon="trash" onClick={() => selected && setDeleteTarget(selected)} disabled={Boolean(busy) || onlyOne || !selected} title={onlyOne ? '至少保留一个实例' : '删除所选实例'}>删除</Button>
          <Button variant="accent" icon="check" onClick={() => void setCurrent()} disabled={Boolean(busy) || isCurrent || !selected}>设为当前</Button>
        </div>
      </div>

      <Modal open={createOpen} title="新增打标实例" wide onClose={() => setCreateOpen(false)} footer={<><Button onClick={() => setCreateOpen(false)} disabled={Boolean(busy)}>取消</Button><Button variant="primary" icon="plus" onClick={() => void create()} disabled={Boolean(busy) || !createDraft.name.trim()}>{busy === 'create' ? '保存中…' : '新增实例'}</Button></>}>
        <div className={styles.form}>
          <div className={backend.fields}>
            <Field label="名称"><Input value={createDraft.name} onChange={(event) => setCreateDraft({ ...createDraft, name: event.target.value })} placeholder="内置 JoyCaption" /></Field>
            <Field label="打标方式"><Select value={createDraft.backend} onChange={(event) => setCreateDraft({ ...createDraft, backend: event.target.value === 'openai' ? 'openai' : 'local' })}><option value="local">内置 JoyCaption</option><option value="openai">OpenAI 兼容 LLM</option></Select></Field>
          </div>
          {createDraft.backend === 'local' ? (
            <div className={backend.fields}>
              <Field label="模型目录" hint="可留空自动查找"><Input value={createDraft.local.models_dir} onChange={(event) => setCreateDraft({ ...createDraft, local: { ...createDraft.local, models_dir: event.target.value } })} placeholder="自动查找" /></Field>
              <Field label="端口"><Input type="number" min={1024} max={65535} value={createDraft.local.port} onChange={(event) => setCreateDraft({ ...createDraft, local: { ...createDraft.local, port: Math.max(1024, Number(event.target.value) || 8765) } })} /></Field>
            </div>
          ) : (
            <>
              <Field label="Provider" hint="借用「辅助模型」的地址与密钥；选「手动填写」则自己填">
                <Select value={createDraft.openai.provider_id} onChange={(event) => setCreateDraft({ ...createDraft, openai: { ...createDraft.openai, provider_id: event.target.value } })}>
                  <option value="">手动填写</option>
                  {providers.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
                </Select>
              </Field>
              <div className={backend.fields}>
                {!createDraft.openai.provider_id && (
                  <Field label="Base URL"><Input value={createDraft.openai.base_url} onChange={(event) => setCreateDraft({ ...createDraft, openai: { ...createDraft.openai, base_url: event.target.value } })} placeholder="https://…/v1" /></Field>
                )}
                <Field label="模型"><Input value={createDraft.openai.model} onChange={(event) => setCreateDraft({ ...createDraft, openai: { ...createDraft.openai, model: event.target.value } })} placeholder="gpt-4o-mini / qwen-vl …" /></Field>
              </div>
              {!createDraft.openai.provider_id && (
                <Field label="API Key" hint="可留空，稍后在实例详情里填写"><Input type="password" value={createDraft.apiKey} onChange={(event) => setCreateDraft({ ...createDraft, apiKey: event.target.value })} placeholder="sk-…" /></Field>
              )}
            </>
          )}
          <p className={styles.hint}>新增后可以继续在这个面板里补充模型文件、mmproj 与生成参数。</p>
          {error && <p className={styles.error}>{error}</p>}
        </div>
      </Modal>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title={`删除实例「${deleteTarget?.name || ''}」？`}
        message="只删除这个打标实例的配置；如果删除的是当前实例，服务端会切换到其它实例。"
        confirmLabel="删除"
        dangerous
        onClose={() => setDeleteTarget(null)}
        onConfirm={() => void remove()}
      />
    </div>
  );
}
