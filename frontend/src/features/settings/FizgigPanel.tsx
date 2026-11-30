import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Badge, Button, ConfirmDialog, EmptyState, Field, Input, Modal, Textarea, useToast } from '@xmsthc/studio-ui';
import { useFizgigProcess } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import type { FizgigInstance, FizgigInstanceInput, FizgigInstances, FizgigProcessConfig } from '../../api/types';
import { fizgigProcessLabel } from '../../lib/runtimeLabels';
import styles from './SettingsPage.module.css';
import backend from './BackendSettings.module.css';

const INSTANCES_KEY = ['fizgig-instances'] as const;

type InstanceDraft = { name: string; url: string; proxy_token: string; password: string; launcher: FizgigProcessConfig };

type CreateDraft = { name: string; url: string; proxy_token: string; start_command: string; stop_command: string };

const EMPTY_LAUNCHER: FizgigProcessConfig = {
  host: '', workdir: '', start_command: '', stop_command: '', health_url: '', startup_timeout_seconds: 600, stop_timeout_seconds: 60,
};

const EMPTY_DRAFT: InstanceDraft = { name: '', url: '', proxy_token: '', password: '', launcher: EMPTY_LAUNCHER };

const EMPTY_CREATE: CreateDraft = { name: '', url: '', proxy_token: '', start_command: '', stop_command: '' };

function toDraft(instance: FizgigInstance): InstanceDraft {
  return { name: instance.name, url: instance.url, proxy_token: '', password: '', launcher: { ...instance.launcher } };
}

export function FizgigPanel() {
  const source = useStudioSource();
  const client = useQueryClient();
  const navigate = useWorkspaceNavigate();
  const { pushToast } = useToast();
  const instancesQuery = useQuery({ queryKey: INSTANCES_KEY, queryFn: () => source.getFizgigInstances(), retry: 0 });
  const processQuery = useFizgigProcess();
  const data = instancesQuery.data;
  const instances = data?.instances ?? [];
  const [selectedId, setSelectedId] = useState('');
  const [draft, setDraft] = useState<InstanceDraft>(EMPTY_DRAFT);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [createOpen, setCreateOpen] = useState(false);
  const [createDraft, setCreateDraft] = useState<CreateDraft>(EMPTY_CREATE);
  const [deleteTarget, setDeleteTarget] = useState<FizgigInstance | null>(null);

  useEffect(() => {
    if (!data) return;
    setSelectedId((current) => (current && data.instances.some((item) => item.id === current) ? current : data.active_id || data.instances[0]?.id || ''));
  }, [data]);

  const selected = instances.find((item) => item.id === selectedId) ?? null;
  const current = instances.find((item) => item.id === data?.active_id) ?? null;

  useEffect(() => {
    const target = data?.instances.find((item) => item.id === selectedId);
    if (target) setDraft(toDraft(target));
  }, [data, selectedId]);

  const fail = (reason: unknown, fallback: string) => {
    const message = reason instanceof Error ? reason.message : fallback;
    setError(message); pushToast({ message, tone: 'danger' });
  };

  const refresh = async (next: FizgigInstances) => {
    client.setQueryData(INSTANCES_KEY, next);
    await client.invalidateQueries({ queryKey: queryKeys.fizgig });
    await client.invalidateQueries({ queryKey: queryKeys.fizgigProcess });
  };

  const save = async () => {
    if (!selected) return;
    const input: FizgigInstanceInput = { launcher: { ...draft.launcher } };
    if (draft.name.trim() !== selected.name) input.name = draft.name.trim();
    if (draft.url.trim() !== selected.url) input.url = draft.url.trim();
    if (draft.proxy_token.trim()) input.proxy_token = draft.proxy_token.trim();
    if (draft.password.trim()) input.password = draft.password.trim();
    setBusy('save'); setError('');
    try {
      await refresh(await source.updateFizgigInstance(selected.id, input));
      setDraft((currentDraft) => ({ ...currentDraft, proxy_token: '', password: '' }));
      pushToast({ message: `实例「${draft.name.trim() || selected.name}」已保存`, tone: 'success' });
    } catch (reason) {
      fail(reason, '保存 Fizgig 实例失败');
    } finally { setBusy(''); }
  };

  const test = async () => {
    if (!selected) return;
    setBusy('test'); setError('');
    try {
      const result = await source.testFizgigInstance(selected.id);
      if (!result.reachable) setError(result.detail || `无法连接 ${result.url}`);
      pushToast({ message: result.reachable ? `连接成功：${result.url}` : `连接失败：${result.detail || result.url}`, tone: result.reachable ? 'success' : 'danger' });
    } catch (reason) {
      fail(reason, '检测 Fizgig 连接失败');
    } finally { setBusy(''); }
  };

  const setCurrent = async () => {
    if (!selected) return;
    setBusy('select'); setError('');
    try {
      await refresh(await source.selectFizgigInstance(selected.id));
      pushToast({ message: `已将「${selected.name}」设为当前实例`, tone: 'success' });
    } catch (reason) {
      fail(reason, '切换当前实例失败');
    } finally { setBusy(''); }
  };

  const create = async () => {
    setBusy('create'); setError('');
    try {
      const next = await source.createFizgigInstance({
        name: createDraft.name.trim(),
        url: createDraft.url.trim(),
        ...(createDraft.proxy_token.trim() ? { proxy_token: createDraft.proxy_token.trim() } : {}),
        launcher: { start_command: createDraft.start_command, stop_command: createDraft.stop_command },
      });
      await refresh(next);
      const created = next.instances.find((item) => !instances.some((old) => old.id === item.id));
      if (created) setSelectedId(created.id);
      setCreateOpen(false); setCreateDraft(EMPTY_CREATE);
      pushToast({ message: 'Fizgig 实例已新增', tone: 'success' });
    } catch (reason) {
      fail(reason, '新增 Fizgig 实例失败');
    } finally { setBusy(''); }
  };

  const remove = async () => {
    const target = deleteTarget;
    if (!target) return;
    setDeleteTarget(null); setBusy('delete'); setError('');
    try {
      await refresh(await source.deleteFizgigInstance(target.id));
      pushToast({ message: `已删除「${target.name}」`, tone: 'success' });
    } catch (reason) {
      fail(reason, '删除 Fizgig 实例失败');
    } finally { setBusy(''); }
  };

  const launcher = draft.launcher;
  const patchLauncher = (patch: Partial<FizgigProcessConfig>) => setDraft({ ...draft, launcher: { ...launcher, ...patch } });
  const onlyOne = instances.length <= 1;
  const phase = processQuery.data?.phase;

  return (
    <div className={styles.panel}>
      <div className={styles.panelHead}>
        <div>
          <span className={styles.label}>FIZGIG / TRAINING</span>
          <h2>训练后端实例</h2>
          <p>每个实例是一套独立的 Fizgig 部署，拥有自己的连接与启动器；启动和停止在「后端控制」页操作。</p>
        </div>
        <div className={styles.panelActions}>
          <Button icon="refresh" onClick={() => void instancesQuery.refetch()} disabled={instancesQuery.isFetching}>刷新实例</Button>
          <Button variant="primary" icon="plus" onClick={() => { setCreateDraft(EMPTY_CREATE); setCreateOpen(true); }}>新增实例</Button>
        </div>
      </div>
      {error && <p className={styles.error}>{error}</p>}
      {instancesQuery.isLoading ? <div className={styles.loading}>正在读取 Fizgig 实例…</div> : instancesQuery.isError ? (
        <EmptyState icon="warning" title="无法读取 Fizgig 实例" action={<Button onClick={() => instancesQuery.refetch()}>重试</Button>}>
          {instancesQuery.error instanceof Error ? instancesQuery.error.message : '服务端没有返回实例列表。'}
        </EmptyState>
      ) : (
        <div className={styles.layout}>
          <section className={styles.providerColumn}>
            <div className={styles.sectionHead}><span className={styles.label}>INSTANCES</span><Button size="sm" icon="plus" onClick={() => { setCreateDraft(EMPTY_CREATE); setCreateOpen(true); }}>新增</Button></div>
            <div className={styles.providers}>
              {instances.map((item) => (
                <button type="button" key={item.id} className={`${styles.providerCard} ${item.id === selectedId ? styles.providerActive : ''}`} onClick={() => setSelectedId(item.id)}>
                  <div><strong>{item.name}</strong>{item.id === data?.active_id && <Badge tone="accent">当前</Badge>}</div>
                  <code>{item.url || '未填写地址'}</code>
                  <div><Badge tone={item.has_proxy_token ? 'accent' : 'default'}>{item.has_proxy_token ? '令牌' : '无令牌'}</Badge><Badge tone={item.launcher.start_command ? 'accent' : 'default'}>{item.launcher.start_command ? '启动器' : '无启动器'}</Badge></div>
                </button>
              ))}
              {!instances.length && <p className={styles.empty}>还没有 Fizgig 实例，先新增一个。</p>}
            </div>
          </section>

          <section className={styles.modelColumn}>
            <div className={styles.sectionHead}>
              <div><span className={styles.label}>INSTANCE</span><h2>{selected?.name || '选择实例'}</h2></div>
              <Badge tone={phase === 'ready' ? 'accent' : phase === 'error' ? 'danger' : 'default'} dot>{fizgigProcessLabel(phase)}</Badge>
            </div>
            {selected ? (
              <div className={styles.form}>
                <div className={backend.fields}>
                  <Field label="名称"><Input value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} placeholder="Modal Fizgig" /></Field>
                  <Field label="Fizgig Web URL" hint="https://…modal.run 或 http://127.0.0.1:18081"><Input value={draft.url} onChange={(event) => setDraft({ ...draft, url: event.target.value })} placeholder="http://127.0.0.1:18081" /></Field>
                </div>
                <div className={backend.fields}>
                  <Field label="代理令牌" hint="Modal 代理令牌 / 后端鉴权令牌；留空保持不变"><Input type="password" value={draft.proxy_token} onChange={(event) => setDraft({ ...draft, proxy_token: event.target.value })} placeholder={selected.has_proxy_token ? '已保存；留空保持不变' : 'wk-…ws-…'} /></Field>
                  <Field label="密码" hint="可选；实例启用 Basic Auth 时填写"><Input type="password" value={draft.password} onChange={(event) => setDraft({ ...draft, password: event.target.value })} placeholder={selected.has_password ? '已保存；留空保持不变' : '未设置'} /></Field>
                </div>
                <div className={styles.sectionHead}><div><span className={styles.label}>LAUNCHER</span><h2>本机 / SSH 启动器</h2></div></div>
                <div className={backend.fields3}>
                  <Field label="SSH host" hint="留空=本机"><Input value={launcher.host} onChange={(event) => patchLauncher({ host: event.target.value })} placeholder="留空=本机" /></Field>
                  <Field label="工作目录" hint="启动命令执行目录"><Input value={launcher.workdir} onChange={(event) => patchLauncher({ workdir: event.target.value })} placeholder="/opt/fizgig" /></Field>
                  <Field label="健康检查 URL" hint="留空时用上面的 Web URL"><Input value={launcher.health_url} onChange={(event) => patchLauncher({ health_url: event.target.value })} placeholder="http://127.0.0.1:18081" /></Field>
                </div>
                <Field label="启动命令" hint="在本机或 SSH host 上执行；可以是启动脚本或隧道命令"><Textarea rows={2} value={launcher.start_command} onChange={(event) => patchLauncher({ start_command: event.target.value })} placeholder="bash /opt/aigate/20_start_fizgig.sh" /></Field>
                <Field label="停止命令" hint="关闭 Fizgig 进程；SSH 模式下必填"><Textarea rows={2} value={launcher.stop_command} onChange={(event) => patchLauncher({ stop_command: event.target.value })} placeholder="pkill -f 'bootstrap.py serve'" /></Field>
                <div className={backend.fields}>
                  <Field label="启动超时（秒）"><Input type="number" min={30} max={7200} value={launcher.startup_timeout_seconds} onChange={(event) => patchLauncher({ startup_timeout_seconds: Math.max(30, Number(event.target.value) || 30) })} /></Field>
                  <Field label="停止超时（秒）"><Input type="number" min={5} max={600} value={launcher.stop_timeout_seconds} onChange={(event) => patchLauncher({ stop_timeout_seconds: Math.max(5, Number(event.target.value) || 5) })} /></Field>
                </div>
                <div className={backend.statusLine}>
                  <span>进程：{fizgigProcessLabel(phase)}</span>{processQuery.data?.detail && <code>{processQuery.data.detail}</code>}
                </div>
                <p className={backend.hint}>启动器只作用于「当前」实例；启停请在「后端控制」页操作。</p>
                <div className={backend.actions}>
                  <Button variant="primary" icon="check" onClick={() => void save()} loading={busy === 'save'}>{busy === 'save' ? '保存中…' : '保存修改'}</Button>
                  <Button icon="refresh" onClick={() => void test()} disabled={Boolean(busy)}>{busy === 'test' ? '检测中…' : '检测连接'}</Button>
                  <Button icon="play" onClick={() => navigate('/runtimes')}>去后端控制</Button>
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
          <code>{current?.url || '没有当前实例'}</code>
        </div>
        <div className={styles.defaultActions}>
          <Button variant="quiet" icon="trash" onClick={() => selected && setDeleteTarget(selected)} disabled={Boolean(busy) || onlyOne || !selected} title={onlyOne ? '至少保留一个实例' : '删除所选实例'}>删除</Button>
          <Button variant="accent" icon="check" onClick={() => void setCurrent()} disabled={Boolean(busy) || !selected || selected.id === data?.active_id}>设为当前</Button>
        </div>
      </div>

      <Modal open={createOpen} title="新增 Fizgig 实例" wide onClose={() => setCreateOpen(false)} footer={<><Button onClick={() => setCreateOpen(false)} disabled={Boolean(busy)}>取消</Button><Button variant="primary" icon="plus" onClick={() => void create()} disabled={Boolean(busy) || !createDraft.name.trim() || !createDraft.url.trim()}>{busy === 'create' ? '保存中…' : '新增实例'}</Button></>}>
        <div className={styles.form}>
          <Field label="名称"><Input value={createDraft.name} onChange={(event) => setCreateDraft({ ...createDraft, name: event.target.value })} placeholder="Modal Fizgig" /></Field>
          <Field label="Fizgig Web URL" hint="https://…modal.run 或 http://127.0.0.1:18081"><Input value={createDraft.url} onChange={(event) => setCreateDraft({ ...createDraft, url: event.target.value })} placeholder="http://127.0.0.1:18081" /></Field>
          <Field label="代理令牌" hint="Modal 代理令牌；可留空"><Input type="password" value={createDraft.proxy_token} onChange={(event) => setCreateDraft({ ...createDraft, proxy_token: event.target.value })} placeholder="wk-…ws-…" /></Field>
          <Field label="启动命令" hint="可稍后在实例详情里补充"><Textarea rows={2} value={createDraft.start_command} onChange={(event) => setCreateDraft({ ...createDraft, start_command: event.target.value })} placeholder="bash /opt/aigate/20_start_fizgig.sh" /></Field>
          <Field label="停止命令"><Textarea rows={2} value={createDraft.stop_command} onChange={(event) => setCreateDraft({ ...createDraft, stop_command: event.target.value })} placeholder="pkill -f 'bootstrap.py serve'" /></Field>
          {error && <p className={styles.error}>{error}</p>}
        </div>
      </Modal>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title={`删除实例「${deleteTarget?.name || ''}」？`}
        message="只删除这个实例的连接与启动器配置，不影响其它实例和后端进程。"
        confirmLabel="删除"
        dangerous
        onClose={() => setDeleteTarget(null)}
        onConfirm={() => void remove()}
      />
    </div>
  );
}
