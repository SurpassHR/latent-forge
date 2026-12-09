import { useEffect, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  Badge, Button, EmptyState, Field, Icon, Input, Select, useToast,
} from '@xmsthc/studio-ui';
import { useAgentAuth, useAgentModels, useAgentStatus } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { queryKeys } from '../../app/query';
import type { AgentModelInfo } from '../../api/types';
import styles from './SettingsPage.module.css';

const CUSTOM_PROVIDER = '__custom_provider__';
const PROVIDER_ID_RE = /^[A-Za-z0-9._-]{1,80}$/;

function baseUrlError(value: string): string {
  if (!value.trim()) return '请输入 Base URL';
  if (/\s/.test(value)) return 'Base URL 不合法';
  try {
    const parsed = new URL(value.trim());
    if (!['http:', 'https:'].includes(parsed.protocol) || !parsed.hostname) {
      return 'Base URL 必须是合法的 http:// 或 https:// 地址';
    }
    if (parsed.username || parsed.password) return 'Base URL 不能包含用户名或密码';
    if (parsed.search || parsed.hash) return 'Base URL 不能包含查询参数或片段';
  } catch {
    return 'Base URL 必须是合法的 http:// 或 https:// 地址';
  }
  return '';
}

function modelKey(model: Pick<AgentModelInfo, 'provider_id' | 'model_id'>): string {
  return `${encodeURIComponent(model.provider_id)}|${encodeURIComponent(model.model_id)}`;
}

function modelRef(key: string): { provider_id: string; model_id: string } | null {
  const [provider, id] = key.split('|');
  if (!provider || !id) return null;
  return { provider_id: decodeURIComponent(provider), model_id: decodeURIComponent(id) };
}

export function AgentRuntimePanel() {
  const client = useQueryClient();
  const status = useAgentStatus();
  const modelsQuery = useAgentModels();
  const authQuery = useAgentAuth();
  const source = useStudioSource();
  const { pushToast } = useToast();
  const data = status.data;
  const catalog = modelsQuery.data;
  const [draftKey, setDraftKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [authBusy, setAuthBusy] = useState(false);
  const [error, setError] = useState('');
  const [authError, setAuthError] = useState('');
  const [authProvider, setAuthProvider] = useState('');
  const [authProviderTouched, setAuthProviderTouched] = useState(false);
  const [authMethod, setAuthMethod] = useState<'api_key' | 'oauth'>('api_key');
  const [apiKey, setApiKey] = useState('');
  const [customProviderId, setCustomProviderId] = useState('');
  const [customBaseUrl, setCustomBaseUrl] = useState('');
  const [authWarnings, setAuthWarnings] = useState<string[]>([]);
  const selectedKey = catalog?.selected ? modelKey(catalog.selected) : '';
  const effective = catalog?.effective || data?.model || null;
  const selectedInModels = Boolean(catalog?.selected && catalog.models.some((model) => (
    model.provider_id === catalog.selected?.provider_id
    && model.model_id === catalog.selected?.model_id
  )));
  const auth = authQuery.data;
  const authProviders = auth?.providers ?? [];
  const selectedAuth = authProviders.find((provider) => provider.provider_id === authProvider);
  const isCustomProvider = authProvider === CUSTOM_PROVIDER || Boolean(selectedAuth?.custom);

  useEffect(() => {
    setDraftKey(selectedKey);
  }, [selectedKey]);

  useEffect(() => {
    if (!authProviders.length) return;
    if (authProvider === CUSTOM_PROVIDER) return;
    const preferred = effective?.provider_id || auth?.default_provider || '';
    if (!authProviderTouched) {
      setAuthProvider(authProviders.some((provider) => provider.provider_id === preferred)
        ? preferred : authProviders[0].provider_id);
    } else if (!authProviders.some((provider) => provider.provider_id === authProvider)) {
      setAuthProvider(authProviders[0].provider_id);
    }
  }, [auth?.default_provider, authProvider, authProviderTouched, authProviders, effective?.provider_id]);

  useEffect(() => {
    setAuthMethod(selectedAuth?.auth_type === 'oauth' ? 'oauth' : 'api_key');
    setApiKey('');
  }, [authProvider, selectedAuth?.auth_type]);

  useEffect(() => {
    if (authProvider === CUSTOM_PROVIDER) {
      setCustomProviderId('');
      setCustomBaseUrl('');
    } else if (selectedAuth?.custom) {
      setCustomProviderId(selectedAuth.provider_id);
      setCustomBaseUrl(selectedAuth.base_url || '');
    }
  }, [authProvider, selectedAuth?.custom, selectedAuth?.base_url, selectedAuth?.provider_id]);

  useEffect(() => {
    setAuthWarnings([]);
    setAuthError('');
  }, [authProvider]);

  const refresh = async () => {
    await Promise.all([status.refetch(), modelsQuery.refetch()]);
    await Promise.all([
      client.invalidateQueries({ queryKey: queryKeys.agentStatus }),
      client.invalidateQueries({ queryKey: queryKeys.agentModels }),
    ]);
  };

  const saveModel = async () => {
    setBusy(true);
    setError('');
    try {
      if (!draftKey) {
        await source.clearAgentModel();
        pushToast({ message: '已跟随 Pi 默认模型', tone: 'success' });
      } else {
        const target = modelRef(draftKey);
        if (!target) throw new Error('模型选择无效');
        await source.saveAgentModel(target);
        pushToast({ message: 'Studio Agent 模型已保存', tone: 'success' });
      }
      await Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.agentModels }),
        client.invalidateQueries({ queryKey: queryKeys.agentStatus }),
      ]);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '保存 Agent 模型失败');
    } finally {
      setBusy(false);
    }
  };

  const saveAuth = async () => {
    setAuthError('');
    setAuthWarnings([]);
    if (isCustomProvider) {
      const providerId = customProviderId.trim();
      const baseUrl = customBaseUrl.trim();
      if (!providerId) {
        setAuthError('请输入 Provider ID');
        return;
      }
      if (!PROVIDER_ID_RE.test(providerId)) {
        setAuthError('Provider ID 只能包含字母、数字、点、下划线和短横线（1–80 字符）');
        return;
      }
      const invalidUrl = baseUrlError(baseUrl);
      if (invalidUrl) {
        setAuthError(invalidUrl);
        return;
      }
      setAuthBusy(true);
      try {
        const result = await source.saveAgentAuth({
          provider_id: providerId,
          method: 'api_key',
          api_key: apiKey.trim(),
          base_url: baseUrl,
        });
        setApiKey('');
        setAuthWarnings(result.warnings ?? []);
        await Promise.all([authQuery.refetch(), modelsQuery.refetch(), status.refetch()]);
        pushToast({
          message: `${providerId} 已写入 Studio 独立 Pi 配置`,
          tone: 'success',
        });
      } catch (reason) {
        setAuthError(reason instanceof Error ? reason.message : '保存 Custom Provider 失败');
      } finally {
        setAuthBusy(false);
      }
      return;
    }
    if (!authProvider) return;
    if (authMethod === 'api_key' && !apiKey.trim()) {
      setAuthError('请输入 API Key');
      return;
    }
    setAuthBusy(true);
    try {
      const result = await source.saveAgentAuth({
        provider_id: authProvider,
        method: authMethod,
        api_key: authMethod === 'api_key' ? apiKey.trim() : '',
      });
      setApiKey('');
      setAuthWarnings(result.warnings ?? []);
      await Promise.all([
        authQuery.refetch(),
        modelsQuery.refetch(),
        status.refetch(),
      ]);
      pushToast({
        message: authMethod === 'api_key'
          ? `${authProvider} API Key 已写入 Studio 独立配置`
          : `${authProvider} 的全局 Pi 凭据已导入运行时`,
        tone: 'success',
      });
    } catch (reason) {
      setAuthError(reason instanceof Error ? reason.message : '保存 Pi Agent 认证失败');
    } finally {
      setAuthBusy(false);
    }
  };

  const clearAuth = async () => {
    if (!authProvider || authProvider === CUSTOM_PROVIDER) return;
    setAuthBusy(true);
    setAuthError('');
    setAuthWarnings([]);
    try {
      await source.clearAgentAuth(authProvider);
      setApiKey('');
      await Promise.all([authQuery.refetch(), modelsQuery.refetch(), status.refetch()]);
      pushToast({ message: `已清除 ${authProvider} 的运行时凭据`, tone: 'success' });
    } catch (reason) {
      setAuthError(reason instanceof Error ? reason.message : '清除认证失败');
    } finally {
      setAuthBusy(false);
    }
  };

  if (status.isLoading) {
    return <div className={styles.loading}>正在读取 Pi Agent 运行时…</div>;
  }
  if (status.isError || !data) {
    return (
      <EmptyState
        icon="warning"
        title="无法读取 Pi Agent 运行时"
        action={<Button onClick={() => void refresh()}>重试</Button>}
      >
        {status.error instanceof Error ? status.error.message : '服务端没有返回运行时状态。'}
      </EmptyState>
    );
  }

  const warnings = [...new Set([
    ...(catalog?.warnings || []),
    ...data.warnings,
  ])];
  return (
    <div className={styles.panel}>
      <div className={styles.panelHead}>
        <div>
          <span className={styles.label}>PI AGENT / RUNTIME</span>
          <h2>Pi Agent 运行时</h2>
          <p>Studio 使用独立的 Pi Agent 配置目录；模型目录、认证和 API Key 不读写 ~/.pi/agent。</p>
        </div>
        <div className={styles.panelActions}>
          <Button icon="refresh" onClick={() => void refresh()}>刷新状态</Button>
        </div>
      </div>

      {!data.available && (
        <div className={styles.warning}>
          <Icon name="warning" size={15} />
          <div><strong>运行时不可用</strong><span>{data.error || '请检查 Pi Agent 安装和全局配置。'}</span></div>
        </div>
      )}

      <div className={styles.layout}>
        <section className={styles.providerColumn}>
          <div className={styles.sectionHead}><span className={styles.label}>RUNTIME</span><Badge tone={data.available ? 'accent' : 'danger'} dot>{data.available ? '可用' : '不可用'}</Badge></div>
          <div className={`${styles.providerCard} ${styles.providerActive}`}>
            <div><strong>Pi Agent</strong><Badge tone="accent">{data.runtime_version || 'runtime'}</Badge></div>
            <code title={data.agent_dir || ''}>{data.agent_dir || 'data/agent/runtime'}</code>
            <code>{data.runtime_path || 'pi_runtime/src/main.mjs'}</code>
            <span>Node {data.node_version || '—'} · 运行中 {data.running}</span>
          </div>
          <div className={`${styles.providerCard} ${styles.providerActive}`}>
            <div><strong>Shell</strong><Badge tone={data.shell_available ? 'accent' : 'warn'}>{data.shell_available ? '可用' : '禁用'}</Badge></div>
            <span>workspace 可写 · 项目其余只读 · 默认禁网</span>
          </div>
        </section>

        <section className={styles.modelColumn}>
          <div className={styles.sectionHead}>
            <div>
              <span className={styles.label}>STUDIO AGENT MODEL</span>
              <h2>{effective?.model_name || data.model_name || '未选择模型'}</h2>
            </div>
            <Badge tone={catalog?.selected && catalog.selection_valid !== false ? 'accent' : 'default'}>
              {catalog?.selected
                ? catalog.selection_valid === false ? '选择不可用' : 'Studio 覆盖'
                : 'Pi 默认'}
            </Badge>
          </div>
          {effective ? (
            <div className={`${styles.modelRow} ${styles.modelSelected}`}>
              <span className={styles.radio}><Icon name="check" size={11} /></span>
              <span className={styles.modelIdentity}>
                <strong>{effective.model_name || effective.model_id}</strong>
                <code>{effective.provider_id}/{effective.model_id}</code>
              </span>
              <Badge tone="accent">当前生效</Badge>
            </div>
          ) : (
            <p className={styles.empty}>Pi 没有返回可用模型。</p>
          )}
          <div className={styles.defaultBar}>
            <div>
              <span className={styles.label}>PI DEFAULT</span>
              <strong>{catalog?.pi_default?.model_name || data.pi_default_model?.model_name || '—'}</strong>
              <code>{catalog?.pi_default
                ? `${catalog.pi_default.provider_id}/${catalog.pi_default.model_id}`
                : data.pi_default_model
                  ? `${data.pi_default_model.provider_id}/${data.pi_default_model.model_id}`
                  : data.agent_dir || 'data/agent/runtime'}</code>
              <Badge tone="default">Pi 全局</Badge>
            </div>
          </div>
          <div className={styles.form}>
            {modelsQuery.isLoading ? (
              <div className={styles.loading}>正在读取 Pi 可用模型…</div>
            ) : modelsQuery.isError || !catalog ? (
              <div className={styles.warning}>
                <Icon name="warning" size={15} />
                <div>
                  <strong>无法读取模型列表</strong>
                  <span>{modelsQuery.error instanceof Error ? modelsQuery.error.message : '服务端没有返回 Pi 模型。'}</span>
                </div>
              </div>
            ) : (
              <>
                <Field
                  label="Studio Agent 模型"
                  hint="只影响新建对话；已有对话保持创建时模型。凭据由下方运行时认证独立管理。"
                >
                  <Select
                    aria-label="Studio Agent 模型"
                    value={draftKey}
                    onChange={(event) => setDraftKey(event.target.value)}
                    disabled={busy}
                  >
                    <option value="">跟随 Pi 默认（{catalog.pi_default?.model_name || '当前 Pi 模型'}）</option>
                    {catalog.selected && !selectedInModels && (
                      <option value={selectedKey} disabled>
                        {catalog.selected.provider_id} / {catalog.selected.model_name || catalog.selected.model_id}
                        {' '}— {catalog.selected.model_id}（当前不可用）
                      </option>
                    )}
                    {catalog.models.map((model) => (
                      <option key={modelKey(model)} value={modelKey(model)}>
                        {model.provider_id} / {model.model_name || model.model_id} — {model.model_id}
                        {model.input?.includes('image') ? ' · 图像输入' : ''}
                      </option>
                    ))}
                  </Select>
                </Field>
                <div className={styles.defaultActions}>
                  <Button
                    variant="accent"
                    icon="check"
                    onClick={() => void saveModel()}
                    disabled={busy || draftKey === selectedKey || !catalog.ok}
                  >
                    {busy ? '保存中…' : '保存模型'}
                  </Button>
                </div>
                {catalog.selection_valid === false && (
                  <p className={styles.warningLine}>
                    已保存的 Studio 模型不在当前 Pi 可用列表中；新建对话会回退到 Pi 默认模型。
                  </p>
                )}
                {!catalog.ok && (
                  <p className={styles.warningLine}>{catalog.error || '无法读取 Pi 可用模型。'}</p>
                )}
                {error && <p className={styles.error}>{error}</p>}
                <p className={styles.hint}>
                  当前生效：{effective ? `${effective.provider_id}/${effective.model_id}` : '—'}；
                  Pi 默认：{catalog.pi_default ? `${catalog.pi_default.provider_id}/${catalog.pi_default.model_id}` : '—'}。
                </p>
              </>
            )}
            {warnings.length > 0 && (
              <div className={styles.warning}>
                <Icon name="warning" size={15} />
                <div>
                  <strong>Pi 配置警告</strong>
                  {warnings.map((warning) => <span key={warning}>{warning}</span>)}
                </div>
              </div>
            )}
          </div>
        </section>
      </div>

      <section className={styles.authCard}>
        <div className={styles.sectionHead}>
          <div>
            <span className={styles.label}>PI AUTH</span>
            <h2>运行时认证</h2>
          </div>
          <Badge tone="accent">Studio 独立配置</Badge>
        </div>
        {authQuery.isLoading ? (
          <div className={styles.loading}>正在读取 Pi Agent 认证配置…</div>
        ) : authQuery.isError || !auth ? (
          <div className={styles.warning}>
            <Icon name="warning" size={15} />
            <div>
              <strong>无法读取 Pi Agent 认证配置</strong>
              <span>{authQuery.error instanceof Error ? authQuery.error.message : '服务端没有返回认证配置。'}</span>
            </div>
          </div>
        ) : (
          <div className={styles.authBody}>
            <div className={styles.authGrid}>
              <Field label="Provider" hint="内置 Provider 只写认证；Custom Provider 会写入独立的 Base URL 与模型目录。">
                <Select
                  aria-label="Pi Agent Provider"
                  value={authProvider}
                  onChange={(event) => {
                    setAuthProviderTouched(true);
                    setAuthProvider(event.target.value);
                  }}
                  disabled={authBusy}
                >
                  {authProviders.length === 0 && <option value="">没有可用 Provider</option>}
                  {authProviders.map((provider) => (
                    <option key={provider.provider_id} value={provider.provider_id}>
                      {provider.provider_id}{provider.configured ? ' · 已配置' : ''}
                      {provider.custom ? ' · Custom' : ''}
                    </option>
                  ))}
                  <option value={CUSTOM_PROVIDER}>Custom Provider（自定义端点）</option>
                </Select>
              </Field>
              {isCustomProvider ? (
                <Field label="Provider ID" hint="1–80 个字母、数字、点、下划线或短横线。">
                  <Input
                    aria-label="Custom Provider ID"
                    value={customProviderId}
                    placeholder="custom-local"
                    readOnly={Boolean(selectedAuth?.custom)}
                    onChange={(event) => setCustomProviderId(event.target.value)}
                    disabled={authBusy}
                  />
                </Field>
              ) : (
                <Field label="认证方式">
                  <Select
                    aria-label="Pi Agent 认证方式"
                    value={authMethod}
                    onChange={(event) => setAuthMethod(event.target.value as 'api_key' | 'oauth')}
                    disabled={authBusy || !authProvider}
                  >
                    <option value="api_key">API Key</option>
                    <option value="oauth">OAuth / 从全局 Pi 导入</option>
                  </Select>
                </Field>
              )}
            </div>
            {isCustomProvider && (
              <Field
                label="Base URL"
                hint="仅接受合法的 http/https 地址；保存时会读取 /models 并写入 Pi 模型目录。"
              >
                <Input
                  aria-label="Custom Provider Base URL"
                  value={customBaseUrl}
                  placeholder="http://127.0.0.1:1234/v1"
                  onChange={(event) => setCustomBaseUrl(event.target.value)}
                  disabled={authBusy}
                />
              </Field>
            )}
            {isCustomProvider || authMethod === 'api_key' ? (
              <Field
                label="API Key"
                hint={isCustomProvider
                  ? selectedAuth?.keyless
                    ? '该端点不需要密钥；留空保存不会写入凭据。'
                    : selectedAuth?.configured
                      ? '当前已配置 Key；留空会保持现有 Key，不会清除。要改为无 Key 端点，请先清除运行时凭据。'
                      : '可留空，表示该端点不需要密钥；非空 Key 只写入 Studio 的 auth.json。'
                  : selectedAuth?.configured
                    ? `当前已配置 ${selectedAuth.auth_type || '凭据'}；输入新 Key 会覆盖，读取接口不会返回旧值。`
                    : '只写不读；保存后 Pi 运行时从 Studio 独立配置读取。'}
              >
                <Input
                  aria-label="Pi Agent API Key"
                  type="password"
                  autoComplete="new-password"
                  value={apiKey}
                  placeholder={selectedAuth?.keyless
                    ? '无 Key 端点；可留空'
                    : selectedAuth?.configured ? '已配置；留空保持现有 Key' : '可留空；或粘贴 API Key'}
                  onChange={(event) => setApiKey(event.target.value)}
                  disabled={authBusy || (!isCustomProvider && !authProvider)}
                />
              </Field>
            ) : (
              <p className={styles.hint}>
                OAuth 模式会从全局 ~/.pi/agent 一次性导入选中 Provider 的 OAuth 凭据；
                Studio 不打开浏览器登录，也不会继续读取全局凭据。
              </p>
            )}
            <div className={styles.authActions}>
              <Button
                variant="accent"
                icon="check"
                onClick={() => void saveAuth()}
                disabled={authBusy || (isCustomProvider
                  ? !customProviderId.trim() || !customBaseUrl.trim()
                  : !authProvider || (authMethod === 'api_key' && !apiKey.trim()))}
              >
                {authBusy
                  ? '保存中…'
                  : isCustomProvider
                    ? '保存 Custom Provider'
                    : authMethod === 'api_key' ? '保存 API Key' : '导入 OAuth 凭据'}
              </Button>
              <Button
                icon="trash"
                onClick={() => void clearAuth()}
                disabled={authBusy || !authProvider || authProvider === CUSTOM_PROVIDER
                  || !selectedAuth?.configured || selectedAuth?.keyless}
              >
                清除运行时凭据
              </Button>
              {selectedAuth?.configured && (
                <Badge tone="accent">{selectedAuth.keyless ? '无 Key' : selectedAuth.auth_type || '已配置'}</Badge>
              )}
              {selectedAuth?.custom && <Badge tone="default">Custom Provider</Badge>}
            </div>
            {authWarnings.length > 0 && (
              <div className={styles.warning}>
                <Icon name="warning" size={15} />
                <div>
                  <strong>模型发现警告</strong>
                  {authWarnings.map((warning) => <span key={warning}>{warning}</span>)}
                </div>
              </div>
            )}
            {authError && <p className={styles.error}>{authError}</p>}
            <p className={styles.hint}>
              Custom Provider 的 Base URL 与模型目录写入 <code>models.json</code>；
              非空 API Key 只写入 <code>auth.json</code>（0600），读取接口不会回显。
              配置目录：<code>{auth.agent_dir}</code> · 认证文件：<code>{auth.auth_path}</code>。
            </p>
          </div>
        )}
      </section>
    </div>
  );
}
