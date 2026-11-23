import { useEffect, useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useAgentSettings, useServerStatus } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { queryKeys } from '../../app/query';
import { AppShell } from '../../components/AppShell';
import { Badge, Button, EmptyState, Field } from '../../components/ui';
import { CommandBar } from '../../components/CommandBar';
import { ConfirmDialog, Modal } from '../../components/Modal';
import { Icon } from '../../components/Icon';
import { useStudioStore } from '../../store/studio';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import type { AgentProvider, AgentProviderInput } from '../../api/types';
import styles from './SettingsPage.module.css';

type ProviderDraft = Required<Pick<AgentProviderInput, 'name' | 'base_url' | 'manual_models' | 'allow_unverified'>> & {
  api_key: string;
};

const EMPTY_DRAFT: ProviderDraft = {
  name: '', base_url: '', api_key: '', manual_models: [], allow_unverified: false,
};

export function SettingsPage() {
  const source = useStudioSource();
  const navigate = useWorkspaceNavigate();
  const client = useQueryClient();
  const serverQuery = useServerStatus();
  const settingsQuery = useAgentSettings();
  const [providerId, setProviderId] = useState('');
  const [modelId, setModelId] = useState('');
  const [query, setQuery] = useState('');
  const [providerOpen, setProviderOpen] = useState(false);
  const [editingProvider, setEditingProvider] = useState<AgentProvider | null>(null);
  const [draft, setDraft] = useState<ProviderDraft>(EMPTY_DRAFT);
  const [deleteProvider, setDeleteProvider] = useState<AgentProvider | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const pushToast = useStudioStore((state) => state.pushToast);
  const activeSettings = useAgentSettings(providerId).data ?? settingsQuery.data;
  const settings = activeSettings;
  const providers = settings?.providers ?? [];
  const selectedProvider = settings?.provider ?? providers.find((item) => item.id === providerId) ?? null;
  const activeProviderId = providerId || settings?.selection.provider_id || '';

  useEffect(() => {
    if (!settings || providerId) return;
    setProviderId(settings.selection.provider_id || settings.providers[0]?.id || '');
  }, [providerId, settings]);

  useEffect(() => {
    if (!settings) return;
    if (settings.selection.provider_id === activeProviderId) {
      setModelId(settings.selection.model_id);
      return;
    }
    setModelId((current) => settings.models.some((model) => model.id === current && model.available)
      ? current
      : settings.models.find((model) => model.available)?.id || '');
  }, [activeProviderId, settings]);

  const visibleModels = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return (settings?.models ?? []).filter((model) => !needle
      || `${model.id} ${model.display_name} ${model.description || ''}`.toLowerCase().includes(needle));
  }, [query, settings?.models]);

  const invalidate = async () => {
    await client.invalidateQueries({ queryKey: ['agent-settings'] });
    await client.invalidateQueries({ queryKey: queryKeys.agentStatus });
  };

  const saveDefault = async () => {
    if (!activeProviderId || !modelId) return;
    setBusy(true);
    setError('');
    try {
      await source.saveAgentSettings({ provider_id: activeProviderId, model_id: modelId });
      await invalidate();
      pushToast({ message: '默认 Provider / Model 已保存', tone: 'success' });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '保存默认模型失败');
    } finally {
      setBusy(false);
    }
  };

  const refreshModels = async () => {
    if (!activeProviderId) return;
    setBusy(true);
    setError('');
    try {
      const result = await source.testAgentProvider(activeProviderId);
      if (!result.ok) {
        throw new Error(String(result.detail || 'Provider 连接失败'));
      }
      await invalidate();
      pushToast({ message: 'Provider 连接成功，模型列表已刷新', tone: 'success' });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Provider 测试失败');
    } finally {
      setBusy(false);
    }
  };

  const openCreate = () => {
    setEditingProvider(null);
    setDraft(EMPTY_DRAFT);
    setError('');
    setProviderOpen(true);
  };

  const openEdit = (provider: AgentProvider) => {
    setEditingProvider(provider);
    setDraft({
      name: provider.name, base_url: provider.base_url, api_key: '',
      manual_models: provider.manual_models, allow_unverified: provider.allow_unverified,
    });
    setError('');
    setProviderOpen(true);
  };

  const saveProvider = async () => {
    setBusy(true);
    setError('');
    try {
      const input: AgentProviderInput = {
        name: draft.name,
        base_url: draft.base_url,
        manual_models: draft.manual_models,
        allow_unverified: draft.allow_unverified,
        ...(draft.api_key ? { api_key: draft.api_key } : {}),
      };
      const saved = editingProvider
        ? await source.updateAgentProvider(editingProvider.id, input)
        : await source.createAgentProvider(input);
      setProviderOpen(false);
      setProviderId(saved.id);
      await invalidate();
      pushToast({ message: 'Provider 已保存', tone: 'success' });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '保存 Provider 失败');
    } finally {
      setBusy(false);
    }
  };

  const removeProvider = async () => {
    if (!deleteProvider) return;
    const target = deleteProvider;
    setDeleteProvider(null);
    setBusy(true);
    try {
      await source.deleteAgentProvider(target.id);
      setProviderId('');
      await invalidate();
      pushToast({ message: 'Provider 已删除', tone: 'success' });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '删除 Provider 失败');
    } finally {
      setBusy(false);
    }
  };

  const selectionIsActive = settings?.selection.provider_id === activeProviderId;
  const currentValidation = selectionIsActive ? settings?.validation : undefined;
  const canSaveDefault = Boolean(activeProviderId && modelId && selectedProvider?.compatible !== false
    && (settings?.models ?? []).some((model) => model.id === modelId && model.available));
  const inspector = (
    <div className={styles.inspector}>
      <section className={styles.section}>
        <span className={styles.label}>DEFAULT MODEL</span>
        <div className={styles.defaultCard}>
          <strong>{selectedProvider?.name || activeProviderId || '未选择 Provider'}</strong>
          <code>{modelId || '未选择模型'}</code>
          <Badge tone={currentValidation?.status === 'valid' ? 'accent' : currentValidation?.status === 'invalid' ? 'danger' : 'warn'} dot>
            {currentValidation?.status === 'valid' ? '可用' : currentValidation?.status === 'invalid' ? '不可用' : '未验证'}
          </Badge>
        </div>
        <Button size="sm" variant="accent" icon="check" onClick={() => void saveDefault()} disabled={busy || !canSaveDefault}>设为默认</Button>
      </section>
      <section className={styles.section}>
        <span className={styles.label}>PROVIDER</span>
        {selectedProvider ? (
          <div className={styles.providerFacts}>
            <span>来源</span><strong>{selectedProvider.source === 'codex' ? 'Codex config.toml' : 'Studio 本地'}</strong>
            <span>协议</span><strong>{selectedProvider.wire_api}</strong>
            <span>鉴权</span><strong>{selectedProvider.has_token ? '已配置' : '无密钥'}</strong>
            <span>模型</span><strong>{settings?.models.length ?? 0} 个</strong>
          </div>
        ) : <p>选择一个 Provider 查看详情。</p>}
        <div className={styles.inspectorActions}>
          <Button size="sm" icon="refresh" onClick={() => void refreshModels()} disabled={busy || !activeProviderId}>测试并刷新</Button>
          {selectedProvider?.editable && <><Button size="sm" icon="settings" onClick={() => openEdit(selectedProvider)}>编辑</Button><Button size="sm" variant="quiet" icon="trash" onClick={() => setDeleteProvider(selectedProvider)}>删除</Button></>}
        </div>
      </section>
      <section className={styles.section}>
        <span className={styles.label}>CODEX HOME</span>
        <code className={styles.path}>{settings?.codex_home || '—'}</code>
        <p>Studio 只读取全局 Provider，不修改 `config.toml`。默认选择只写入本机 data/agent_settings.json。</p>
      </section>
    </div>
  );

  return (
    <>
      <AppShell
        activeStage="settings"
        serverOnline={Boolean(serverQuery.data?.running)}
        statusText="Provider / Models 设置"
        onNavigate={(stage) => {
          if (stage === 'library') navigate('/library');
          else if (stage === 'collect') navigate('/collect');
          else if (stage === 'queue') navigate('/train');
          else if (stage === 'workflows') navigate('/workflows');
        }}
        inspectorTitle="模型检查器"
        inspectorEyebrow="PROVIDER / MODEL"
        inspector={inspector}
        commandBar={<CommandBar left={<span className={styles.barMeta}>{providers.length} 个 Provider · {settings?.models.length ?? 0} 个模型</span>} center={<span>选择默认 Agent 模型</span>} actions={<><Button icon="refresh" onClick={() => void refreshModels()} disabled={busy || !activeProviderId}>刷新模型</Button><Button variant="primary" icon="plus" onClick={openCreate}>新增 Provider</Button></>} />}
      >
        <div className={styles.page}>
          <div className={styles.pageHeader}>
            <div>
              <span className={styles.kicker}>AGENT / PROVIDERS / MODELS</span>
              <h1>Provider & Models</h1>
              <p>管理 Codex Agent 的 Provider 与模型。选择仅作用于 Studio，不修改全局 `~/.codex/config.toml`。</p>
            </div>
            <Badge tone={currentValidation?.status === 'invalid' ? 'danger' : 'accent'} dot>
              {settings?.selection.model_id || '未选择模型'}
            </Badge>
          </div>
          {currentValidation?.status === 'invalid' && (
            <div className={styles.warning}>
              <Icon name="warning" size={15} />
              <div><strong>当前默认模型不可用</strong><span>{currentValidation.detail}。选择一个可用模型后保存。</span></div>
            </div>
          )}
          {error && <p className={styles.error}>{error}</p>}
          {settingsQuery.isLoading ? <div className={styles.loading}>正在读取 Provider…</div> : settingsQuery.isError ? (
            <EmptyState icon="warning" title="无法读取 Provider 设置" action={<Button onClick={() => settingsQuery.refetch()}>重试</Button>}>{settingsQuery.error instanceof Error ? settingsQuery.error.message : '服务端没有返回设置。'}</EmptyState>
          ) : (
            <div className={styles.layout}>
              <section className={styles.providerColumn}>
                <div className={styles.sectionHead}><span className={styles.label}>PROVIDERS</span><Button size="sm" icon="plus" onClick={openCreate}>新增</Button></div>
                <div className={styles.providers}>
                  {providers.map((provider) => (
                    <button type="button" key={provider.id} className={`${styles.providerCard} ${activeProviderId === provider.id ? styles.providerActive : ''}`} onClick={() => { setProviderId(provider.id); setQuery(''); }}>
                      <div><strong>{provider.name}</strong><Badge tone={provider.source === 'codex' ? 'default' : 'accent'}>{provider.source === 'codex' ? 'Codex' : 'Studio'}</Badge></div>
                      <code>{provider.base_url}</code>
                      <span>{provider.has_token ? '鉴权已配置' : '无密钥'} · {provider.wire_api}</span>
                      {!provider.compatible && <em>仅支持 responses Provider</em>}
                    </button>
                  ))}
                </div>
              </section>
              <section className={styles.modelColumn}>
                <div className={styles.sectionHead}>
                  <div><span className={styles.label}>MODELS</span><h2>{selectedProvider?.name || 'Provider'}</h2></div>
                  <input className={styles.search} value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索模型 ID 或名称…" />
                </div>
                {settings?.models_status === 'error' && <p className={styles.warningLine}>模型发现失败：{settings.models_detail || '沿用缓存或手工模型'}</p>}
                <div className={styles.modelList}>
                  {visibleModels.map((model) => (
                    <button type="button" key={model.id} className={`${styles.modelRow} ${modelId === model.id ? styles.modelSelected : ''}`} onClick={() => setModelId(model.id)} disabled={!model.available && !selectedProvider?.allow_unverified} title={model.description || model.id}>
                      <span className={styles.radio}>{modelId === model.id ? <Icon name="check" size={11} /> : null}</span>
                      <span className={styles.modelIdentity}><strong>{model.display_name || model.id}</strong><code>{model.id}</code></span>
                      <span className={styles.modelMeta}>{model.context_window ? `${Math.round(model.context_window / 1000)}k ctx` : ''}</span>
                      <Badge tone={model.source === 'manual' ? 'warn' : 'default'}>{model.source === 'manual' ? '手工' : '发现'}</Badge>
                    </button>
                  ))}
                  {!visibleModels.length && <p className={styles.empty}>没有匹配的模型。可编辑 Provider 添加手工模型。</p>}
                </div>
              </section>
            </div>
          )}
        </div>
      </AppShell>

      <Modal
        open={providerOpen}
        title={editingProvider ? '编辑 Provider' : '新增 Provider'}
        wide
        onClose={() => setProviderOpen(false)}
        footer={<><Button onClick={() => setProviderOpen(false)} disabled={busy}>取消</Button><Button variant="primary" icon="server" onClick={() => void saveProvider()} disabled={busy || !draft.name.trim() || !draft.base_url.trim()}>{busy ? '保存中…' : '保存 Provider'}</Button></>}
      >
        <div className={styles.form}>
          <Field label="名称"><input className={styles.input} value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} placeholder="Local Responses" /></Field>
          <Field label="Base URL" hint="支持 /v1/models 的 OpenAI Responses Provider"><input className={styles.input} value={draft.base_url} onChange={(event) => setDraft({ ...draft, base_url: event.target.value })} placeholder="http://127.0.0.1:1234/v1" /></Field>
          <Field label="API Key" hint={editingProvider?.has_token ? '已保存；留空保持不变' : '保存在本机 data/codex_providers.json（0600）'}><input className={styles.input} type="password" value={draft.api_key} onChange={(event) => setDraft({ ...draft, api_key: event.target.value })} placeholder={editingProvider?.has_token ? '已保存' : 'sk-…'} /></Field>
          <Field label="手工模型" hint="每行或逗号分隔；发现接口不完整时使用"><textarea className={styles.textarea} value={draft.manual_models.join('\n')} onChange={(event) => setDraft({ ...draft, manual_models: event.target.value.split(/[\n,]+/).map((item) => item.trim()).filter(Boolean) })} /></Field>
          <label className={styles.check}><input type="checkbox" checked={draft.allow_unverified} onChange={(event) => setDraft({ ...draft, allow_unverified: event.target.checked })} /><span>允许使用未在 Provider 模型列表中出现的模型</span></label>
          <p className={styles.hint}>Studio 不修改全局 Codex 配置；密钥只注入 Codex 子进程环境，不进入命令行或日志。</p>
          {error && <p className={styles.error}>{error}</p>}
        </div>
      </Modal>

      <ConfirmDialog open={Boolean(deleteProvider)} title={`删除 Provider「${deleteProvider?.name || ''}」？`} message="只删除 Studio 本地 Provider 和密钥，不影响 Codex config.toml。" confirmLabel="删除" dangerous onClose={() => setDeleteProvider(null)} onConfirm={() => void removeProvider()} />
    </>
  );
}
