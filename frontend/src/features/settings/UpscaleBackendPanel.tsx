import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Badge, Button, ConfirmDialog, EmptyState, Field, Input, Modal, Select, useToast } from '@xmsthc/studio-ui';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import type { ComfyInstance, ComfyInstanceInput, ComfyUIConfig } from '../../api/types';
import styles from './SettingsPage.module.css';
import backend from './BackendSettings.module.css';

type ComfyDraft = { name: string; url: string; proxy_token: string; max_short_edge: number; workflow: string; color_correction: string };

const EMPTY_DRAFT: ComfyDraft = { name: '', url: '', proxy_token: '', max_short_edge: 1280, workflow: '', color_correction: 'wavelet' };

function toDraft(instance: ComfyInstance): ComfyDraft {
  return { name: instance.name, url: instance.url, proxy_token: '', max_short_edge: instance.max_short_edge || 1280, workflow: instance.workflow, color_correction: instance.color_correction || 'wavelet' };
}

export function UpscaleBackendPanel() {
  const source = useStudioSource();
  const client = useQueryClient();
  const navigate = useWorkspaceNavigate();
  const { pushToast } = useToast();
  const configQuery = useQuery({ queryKey: queryKeys.comfyConfig, queryFn: () => source.getComfyConfig(), retry: 0 });
  const data = configQuery.data;
  const instances = data?.instances ?? [];
  const [selectedId, setSelectedId] = useState('');
  const [draft, setDraft] = useState<ComfyDraft>(EMPTY_DRAFT);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [createOpen, setCreateOpen] = useState(false);
  const [createDraft, setCreateDraft] = useState<ComfyDraft>(EMPTY_DRAFT);
  const [deleteTarget, setDeleteTarget] = useState<ComfyInstance | null>(null);

  useEffect(() => {
    if (!data) return;
    setSelectedId((current) => (current && data.instances.some((item) => item.id === current) ? current : data.active_id || data.instances[0]?.id || ''));
  }, [data]);

  const selected = instances.find((item) => item.id === selectedId) ?? null;

  useEffect(() => {
    const target = data?.instances.find((item) => item.id === selectedId);
    if (!target) return;
    setDraft(toDraft(target));
  }, [data, selectedId]);

  const fail = (reason: unknown, fallback: string) => {
    const message = reason instanceof Error ? reason.message : fallback;
    setError(message);
    pushToast({ message, tone: 'danger' });
  };

  const refresh = async (config: ComfyUIConfig) => {
    client.setQueryData(queryKeys.comfyConfig, config);
    await client.invalidateQueries({ queryKey: queryKeys.comfyConfig });
    await client.invalidateQueries({ queryKey: queryKeys.comfy(config.url || '') });
  };

  const buildInput = (sourceInstance: ComfyInstance): ComfyInstanceInput => {
    const input: ComfyInstanceInput = { max_short_edge: draft.max_short_edge, workflow: draft.workflow.trim(), color_correction: draft.color_correction.trim() };
    if (draft.name.trim() !== sourceInstance.name) input.name = draft.name.trim();
    if (draft.url.trim() !== sourceInstance.url) input.url = draft.url.trim();
    if (draft.proxy_token.trim()) input.proxy_token = draft.proxy_token.trim();
    return input;
  };

  const save = async () => {
    if (!selected) return;
    setBusy('save'); setError('');
    try {
      const config = await source.updateComfyInstance(selected.id, buildInput(selected));
      await refresh(config);
      setDraft((current) => ({ ...current, proxy_token: '' }));
      pushToast({ message: `实例「${draft.name.trim() || selected.name}」已保存`, tone: 'success' });
    } catch (reason) {
      fail(reason, '保存 ComfyUI 实例失败');
    } finally { setBusy(''); }
  };

  const test = async () => {
    if (!selected) return;
    setBusy('test'); setError('');
    try {
      const status = await source.testComfyInstance(selected.id);
      if (!status.reachable) setError(status.detail || 'ComfyUI 未响应');
      pushToast({
        message: status.reachable ? 'ComfyUI 可达' : `ComfyUI 不可达：${status.detail || '没有更多细节'}`,
        tone: status.reachable ? 'success' : 'danger',
      });
    } catch (reason) {
      fail(reason, '检测 ComfyUI 失败');
    } finally { setBusy(''); }
  };

  const setCurrent = async () => {
    if (!selected) return;
    setBusy('select'); setError('');
    try {
      const config = await source.selectComfyInstance(selected.id);
      await refresh(config);
      pushToast({ message: `已切换到「${selected.name}」`, tone: 'success' });
    } catch (reason) {
      fail(reason, '切换当前实例失败');
    } finally { setBusy(''); }
  };

  const create = async () => {
    setBusy('create'); setError('');
    try {
      const config = await source.createComfyInstance({
        url: createDraft.url.trim(),
        ...(createDraft.name.trim() ? { name: createDraft.name.trim() } : {}),
        ...(createDraft.proxy_token.trim() ? { proxy_token: createDraft.proxy_token.trim() } : {}),
        max_short_edge: createDraft.max_short_edge,
        ...(createDraft.workflow.trim() ? { workflow: createDraft.workflow.trim() } : {}),
      });
      await refresh(config);
      const created = config.instances.find((item) => !instances.some((old) => old.id === item.id));
      if (created) setSelectedId(created.id);
      setCreateOpen(false); setCreateDraft(EMPTY_DRAFT);
      pushToast({ message: 'ComfyUI 实例已新增并设为当前', tone: 'success' });
    } catch (reason) {
      fail(reason, '新增 ComfyUI 实例失败');
    } finally { setBusy(''); }
  };

  const remove = async () => {
    const target = deleteTarget;
    if (!target) return;
    setDeleteTarget(null); setBusy('delete'); setError('');
    try {
      const config = await source.deleteComfyInstance(target.id);
      await refresh(config);
      pushToast({ message: `已删除「${target.name}」`, tone: 'success' });
    } catch (reason) {
      fail(reason, '删除 ComfyUI 实例失败');
    } finally { setBusy(''); }
  };

  const onlyOne = instances.length <= 1;
  const isCurrent = Boolean(selected && selected.id === data?.active_id);

  return (
    <div className={styles.panel}>
      <div className={styles.panelHead}>
        <div>
          <span className={styles.label}>UPSCALE / COMFYUI</span>
          <h2>放大后端实例</h2>
          <p>每个实例是一个 ComfyUI 端点，拥有自己的地址、令牌、T4 门控和自定义工作流；放大阶段只使用「当前」实例。</p>
        </div>
        <div className={styles.panelActions}>
          <Button icon="refresh" onClick={() => void configQuery.refetch()} disabled={configQuery.isFetching}>刷新实例</Button>
          <Button variant="primary" icon="plus" onClick={() => { setCreateDraft(EMPTY_DRAFT); setCreateOpen(true); }}>新增实例</Button>
        </div>
      </div>
      {error && <p className={styles.error}>{error}</p>}
      {configQuery.isLoading ? <div className={styles.loading}>正在读取 ComfyUI 实例…</div> : configQuery.isError ? (
        <EmptyState icon="warning" title="无法读取 ComfyUI 配置" action={<Button onClick={() => configQuery.refetch()}>重试</Button>}>
          {configQuery.error instanceof Error ? configQuery.error.message : '服务端没有返回 ComfyUI 配置。'}
        </EmptyState>
      ) : (
        <div className={styles.layout}>
          <section className={styles.providerColumn}>
            <div className={styles.sectionHead}><span className={styles.label}>INSTANCES</span><Button size="sm" icon="plus" onClick={() => { setCreateDraft(EMPTY_DRAFT); setCreateOpen(true); }}>新增</Button></div>
            <div className={styles.providers}>
              {instances.map((item) => (
                <button type="button" key={item.id} className={`${styles.providerCard} ${item.id === selectedId ? styles.providerActive : ''}`} onClick={() => setSelectedId(item.id)}>
                  <div>
                    <strong>{item.name}</strong>
                    {item.id === data?.active_id && <Badge tone="accent">当前</Badge>}
                  </div>
                  <code>{item.url || '未填写地址'}</code>
                  <div>
                    <Badge tone={item.has_proxy_token ? 'accent' : 'default'}>{item.has_proxy_token ? '令牌' : '无令牌'}</Badge>
                    <span className={backend.kicker}>{item.workflow ? '自定义工作流' : `短边 ${item.max_short_edge}`}</span>
                  </div>
                </button>
              ))}
              {!instances.length && <p className={styles.empty}>还没有 ComfyUI 实例，先新增一个。</p>}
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
                  <Field label="名称"><Input value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} placeholder="Modal T4" /></Field>
                  <Field label="ComfyUI 地址"><Input value={draft.url} onChange={(event) => setDraft({ ...draft, url: event.target.value })} placeholder="http://127.0.0.1:8188" /></Field>
                </div>
                <div className={backend.fields}>
                  <Field label="代理令牌" hint="Modal App 使用 requires_proxy_auth 时填写；留空保持不变"><Input type="password" value={draft.proxy_token} onChange={(event) => setDraft({ ...draft, proxy_token: event.target.value })} placeholder={selected.has_proxy_token ? '已保存；留空保持不变' : 'wk-…ws-…'} /></Field>
                  <Field label="T4 短边上限" hint="1280 默认；1536 可能 OOM">
                    <Select value={String(draft.max_short_edge)} onChange={(event) => setDraft({ ...draft, max_short_edge: Number(event.target.value) })}><option value="1024">1024 · 最稳</option><option value="1280">1280 · 推荐</option><option value="1536">1536 · 高风险</option></Select>
                  </Field>
                </div>
                <Field label="自定义工作流 .json" hint="留空使用内置 SeedVR2"><Input value={draft.workflow} onChange={(event) => setDraft({ ...draft, workflow: event.target.value })} placeholder="/path/to/workflow.json" /></Field>
                <Field label="颜色校正" hint="默认 wavelet；留空沿用服务端默认"><Input value={draft.color_correction} onChange={(event) => setDraft({ ...draft, color_correction: event.target.value })} placeholder="wavelet" /></Field>
                <div className={backend.actions}>
                  <Button variant="primary" icon="check" onClick={() => void save()} loading={busy === 'save'}>{busy === 'save' ? '保存中…' : '保存修改'}</Button>
                  <Button icon="refresh" onClick={() => void test()} disabled={Boolean(busy)}>{busy === 'test' ? '检测中…' : '检测'}</Button>
                  <Button icon="play" onClick={() => navigate('/runtimes')}>去后端控制</Button>
                </div>
                <p className={backend.hint}>首次检测或放大会唤醒 T4，冷启动约 1–3 分钟并产生 GPU 费用。</p>
              </div>
            ) : <p className={styles.empty}>选择左侧实例进行编辑。</p>}
          </section>
        </div>
      )}

      <div className={styles.defaultBar}>
        <div>
          <span className={styles.label}>CURRENT INSTANCE</span>
          <strong>{instances.find((item) => item.id === data?.active_id)?.name || '未选择实例'}</strong>
          <code>{data?.url || '没有当前实例'}</code>
        </div>
        <div className={styles.defaultActions}>
          <Button variant="quiet" icon="trash" onClick={() => selected && setDeleteTarget(selected)} disabled={Boolean(busy) || onlyOne || !selected} title={onlyOne ? '至少保留一个实例' : '删除所选实例'}>删除</Button>
          <Button variant="accent" icon="check" onClick={() => void setCurrent()} disabled={Boolean(busy) || isCurrent || !selected}>设为当前</Button>
        </div>
      </div>

      <Modal open={createOpen} title="新增 ComfyUI 实例" wide onClose={() => setCreateOpen(false)} footer={<><Button onClick={() => setCreateOpen(false)} disabled={Boolean(busy)}>取消</Button><Button variant="primary" icon="plus" onClick={() => void create()} disabled={Boolean(busy) || !createDraft.url.trim()}>{busy === 'create' ? '保存中…' : '新增实例'}</Button></>}>
        <div className={styles.form}>
          <Field label="名称" hint="留空自动使用主机名"><Input value={createDraft.name} onChange={(event) => setCreateDraft({ ...createDraft, name: event.target.value })} placeholder="Modal T4" /></Field>
          <Field label="ComfyUI 地址"><Input value={createDraft.url} onChange={(event) => setCreateDraft({ ...createDraft, url: event.target.value })} placeholder="https://…modal.run" /></Field>
          <Field label="代理令牌" hint="可留空"><Input type="password" value={createDraft.proxy_token} onChange={(event) => setCreateDraft({ ...createDraft, proxy_token: event.target.value })} placeholder="wk-…ws-…" /></Field>
          <Field label="T4 短边上限">
            <Select value={String(createDraft.max_short_edge)} onChange={(event) => setCreateDraft({ ...createDraft, max_short_edge: Number(event.target.value) })}><option value="1024">1024 · 最稳</option><option value="1280">1280 · 推荐</option><option value="1536">1536 · 高风险</option></Select>
          </Field>
          <Field label="自定义工作流 .json" hint="留空使用内置 SeedVR2"><Input value={createDraft.workflow} onChange={(event) => setCreateDraft({ ...createDraft, workflow: event.target.value })} placeholder="/path/to/workflow.json" /></Field>
          <p className={styles.hint}>新增后自动设为当前实例。</p>
          {error && <p className={styles.error}>{error}</p>}
        </div>
      </Modal>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title={`删除实例「${deleteTarget?.name || ''}」？`}
        message="只删除这个 ComfyUI 端点的配置；如果删除的是当前实例，服务端会切换到其它实例。"
        confirmLabel="删除"
        dangerous
        onClose={() => setDeleteTarget(null)}
        onConfirm={() => void remove()}
      />
    </div>
  );
}
