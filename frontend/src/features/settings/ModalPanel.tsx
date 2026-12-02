import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Badge, Button, ConfirmDialog, EmptyState, Field, Input, Modal, useToast } from '@xmsthc/studio-ui';
import { useModalRuntime } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { openWorkspaceSettings } from '../../app/workspaceSettings';
import { queryKeys } from '../../app/query';
import type { ModalInstance, ModalInstanceCheck, ModalInstanceInput, ModalInstances, ModalRuntimePhase } from '../../api/types';
import { modalPhaseLabel } from '../../lib/runtimeLabels';
import { ModalLaunchForm } from '../../components/ModalLaunchForm';
import styles from './SettingsPage.module.css';
import backend from './BackendSettings.module.css';

const INSTANCES_KEY = ['modal-instances'] as const;

type CreateDraft = { name: string; project_dir: string; gpu: string; startup_timeout_seconds: number };

const EMPTY_CREATE: CreateDraft = { name: '', project_dir: '', gpu: 'L4', startup_timeout_seconds: 1200 };

function phaseTone(phase?: ModalRuntimePhase) {
  if (phase === 'ready') return 'accent' as const;
  if (phase === 'error') return 'danger' as const;
  if (phase && ['preparing', 'deploying', 'starting_fizgig', 'stopping'].includes(phase)) return 'warn' as const;
  return 'default' as const;
}

/** 「检测路径」的结果转成一句人话；没有问题时返回空串。 */
function pathWarning(result: ModalInstanceCheck): string {
  const problems = [
    result.project_exists ? '' : '项目目录不存在',
    result.cli_found ? '' : '找不到 Modal CLI',
    result.app_file_exists ? '' : 'app.py 不存在',
  ].filter(Boolean);
  return problems.length ? `当前路径尚未通过检查：${problems.join(' / ')}` : '';
}

function lastSegment(dir: string): string {
  const parts = dir.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] || '未填写目录';
}

export function ModalPanel() {
  const source = useStudioSource();
  const client = useQueryClient();
  const navigate = useWorkspaceNavigate();
  const { pushToast } = useToast();
  const runtime = useModalRuntime().data;
  const instancesQuery = useQuery({ queryKey: INSTANCES_KEY, queryFn: () => source.getModalInstances(), retry: 0 });
  const data = instancesQuery.data;
  const instances = data?.instances ?? [];
  const [selectedId, setSelectedId] = useState('');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [check, setCheck] = useState<{ id: string; result: ModalInstanceCheck } | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [createDraft, setCreateDraft] = useState<CreateDraft>(EMPTY_CREATE);
  const [deleteTarget, setDeleteTarget] = useState<ModalInstance | null>(null);

  useEffect(() => {
    if (!data) return;
    setSelectedId((current) => (current && data.instances.some((item) => item.id === current) ? current : data.active_id || data.instances[0]?.id || ''));
  }, [data]);

  const selected = instances.find((item) => item.id === selectedId) ?? null;
  const current = instances.find((item) => item.id === data?.active_id) ?? null;
  const isCurrent = Boolean(selected && selected.id === data?.active_id);
  const checkSignature = selected ? [selected.id, selected.project_dir, selected.app_file, selected.cli_path].join('|') : '';

  useEffect(() => {
    if (!selected) { setCheck(null); return; }
    let live = true;
    source.checkModalInstance(selected.id)
      .then((result) => { if (live) setCheck({ id: selected.id, result }); })
      .catch(() => { if (live) setCheck(null); });
    return () => { live = false; };
    // 只在实例或它的路径字段变化时重新检测，避免每次渲染都打服务端。
  }, [checkSignature, source]);

  const warning = check && selected && check.id === selected.id ? pathWarning(check.result) : undefined;

  const fail = (reason: unknown, fallback: string) => {
    const message = reason instanceof Error ? reason.message : fallback;
    setError(message);
    pushToast({ message, tone: 'danger' });
  };

  const refresh = async (next: ModalInstances) => {
    client.setQueryData(INSTANCES_KEY, next);
    await client.invalidateQueries({ queryKey: queryKeys.modalRuntime });
  };

  const save = async (input: ModalInstanceInput) => {
    if (!selected) return;
    setError('');
    try {
      await refresh(await source.updateModalInstance(selected.id, input));
      pushToast({ message: `实例「${selected.name}」的启动配置已保存`, tone: 'success' });
    } catch (reason) {
      fail(reason, '保存 Modal 实例失败');
      throw reason;
    }
  };

  const checkPaths = async () => {
    if (!selected) return;
    setBusy('check'); setError('');
    try {
      const result = await source.checkModalInstance(selected.id);
      setCheck({ id: selected.id, result });
      const issues = pathWarning(result);
      if (issues) setError(issues);
      pushToast({ message: issues || `路径检查通过：${result.app_file_resolved}`, tone: issues ? 'danger' : 'success' });
    } catch (reason) {
      fail(reason, '检测 Modal 路径失败');
    } finally { setBusy(''); }
  };

  const setCurrent = async () => {
    if (!selected) return;
    setBusy('select'); setError('');
    try {
      await refresh(await source.selectModalInstance(selected.id));
      pushToast({ message: `已将「${selected.name}」设为当前实例`, tone: 'success' });
    } catch (reason) {
      fail(reason, '切换当前实例失败');
    } finally { setBusy(''); }
  };

  const refreshRuntime = async () => {
    setBusy('runtime'); setError('');
    try {
      await client.invalidateQueries({ queryKey: queryKeys.modalRuntime });
      pushToast({ message: '已刷新 Modal 运行状态', tone: 'success' });
    } finally { setBusy(''); }
  };

  const create = async () => {
    setBusy('create'); setError('');
    try {
      const next = await source.createModalInstance({
        name: createDraft.name.trim(),
        project_dir: createDraft.project_dir.trim(),
        gpu: createDraft.gpu.trim(),
        startup_timeout_seconds: createDraft.startup_timeout_seconds,
      });
      await refresh(next);
      const created = next.instances.find((item) => !instances.some((old) => old.id === item.id));
      if (created) setSelectedId(created.id);
      setCreateOpen(false); setCreateDraft(EMPTY_CREATE);
      pushToast({ message: 'Modal 实例已新增', tone: 'success' });
    } catch (reason) {
      fail(reason, '新增 Modal 实例失败');
    } finally { setBusy(''); }
  };

  const remove = async () => {
    const target = deleteTarget;
    if (!target) return;
    setDeleteTarget(null); setBusy('delete'); setError('');
    try {
      await refresh(await source.deleteModalInstance(target.id));
      pushToast({ message: `已删除「${target.name}」`, tone: 'success' });
    } catch (reason) {
      fail(reason, '删除 Modal 实例失败');
    } finally { setBusy(''); }
  };

  const onlyOne = instances.length <= 1;

  return (
    <div className={styles.panel}>
      <div className={styles.panelHead}>
        <div>
          <span className={styles.label}>MODAL / AGENT RUNTIME</span>
          <h2>Agent 唤醒实例</h2>
          <p>每个实例是一套 Modal 项目目录、CLI 与 GPU 配置；Agent 和 Fizgig 只使用「当前」实例。启动/停止在「后端控制」页操作。</p>
        </div>
        <div className={styles.panelActions}>
          <Button icon="refresh" onClick={() => void instancesQuery.refetch()} disabled={instancesQuery.isFetching}>刷新实例</Button>
          <Button variant="primary" icon="plus" onClick={() => { setCreateDraft(EMPTY_CREATE); setCreateOpen(true); }}>新增实例</Button>
        </div>
      </div>

      <section className={backend.section}>
        <div className={backend.sectionHead}>
          <div><span className={backend.kicker}>RUNTIME</span><strong>当前实例的运行状态</strong><span>当前实例：{current?.name || '尚未读取到实例'}</span></div>
          <Badge tone={phaseTone(runtime?.phase)} dot>{modalPhaseLabel(runtime?.phase)}</Badge>
        </div>
        <div className={backend.statusLine}>
          <span>{runtime?.detail || '正在读取 Modal 运行状态…'}</span>
          {runtime?.app_name && <code>{runtime.app_name}</code>}
          {runtime?.gpu && <code>{runtime.gpu}</code>}
        </div>
        <div className={backend.fields}>
          <div><span className={backend.kicker}>PROJECT</span><p className={backend.hint}>{runtime?.project_dir || '未配置'}</p></div>
          <div><span className={backend.kicker}>APP / CLI</span><p className={backend.hint}>{runtime?.app_file || 'app.py'} · {runtime?.cli_resolved || runtime?.cli_path || '自动查找'}</p></div>
        </div>
        <div className={backend.statusLine}>
          <span>自动释放</span><code>{runtime ? (runtime.auto_stop ? '开启' : '关闭') : '读取中'}</code>
          <span>自动令牌</span><code>{runtime ? (runtime.auto_proxy_token ? '开启' : '关闭') : '读取中'}</code>
          <span>Fizgig</span><code>{runtime?.fizgig_url || '启动后自动发现'}</code>
        </div>
        {runtime?.logs?.length ? (
          <details className={backend.hint}>
            <summary>{runtime.logs.length} 行启动日志</summary>
            <pre>{runtime.logs.slice(-80).join('\n')}</pre>
          </details>
        ) : null}
        {runtime?.error && <p className={backend.error}>{runtime.error}</p>}
        <div className={backend.actions}>
          <Button icon="play" onClick={() => navigate('/runtimes')}>去后端控制</Button>
          <Button icon="server" onClick={() => openWorkspaceSettings('fizgig')}>Fizgig 连接设置</Button>
        </div>
      </section>

      {error && <p className={styles.error}>{error}</p>}
      {instancesQuery.isLoading ? <div className={styles.loading}>正在读取 Modal 实例…</div> : instancesQuery.isError ? (
        <EmptyState icon="warning" title="无法读取 Modal 实例" action={<Button onClick={() => instancesQuery.refetch()}>重试</Button>}>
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
                  <code>{lastSegment(item.project_dir)}</code>
                  <div><span className={backend.kicker}>{item.gpu || '未设置 GPU'}</span><span className={backend.kicker}>{item.app_name || 'modal-fizgig'}</span></div>
                </button>
              ))}
              {!instances.length && <p className={styles.empty}>还没有 Modal 实例，先新增一个。</p>}
            </div>
          </section>

          <section className={styles.modelColumn}>
            <div className={styles.sectionHead}>
              <div><span className={styles.label}>INSTANCE</span><h2>{selected?.name || '选择实例'}</h2></div>
              <Badge tone={isCurrent ? 'accent' : 'default'} dot>{isCurrent ? '当前实例' : '非当前'}</Badge>
            </div>
            {selected ? (
              <div className={styles.form}>
                <ModalLaunchForm key={selected.id} initial={selected} warning={warning} catalog={runtime?.gpu_catalog} onSave={save} />
                {check && check.id === selected.id && (
                  <div className={backend.statusLine}>
                    <span>{check.result.configured ? '路径检查通过' : '路径检查未通过'}</span>
                    <code>{check.result.project_dir || '未填写项目目录'}</code>
                    <code>{check.result.app_file_resolved || '未解析 app.py'}</code>
                    <code>{check.result.cli_resolved || '未找到 Modal CLI'}</code>
                  </div>
                )}
                <div className={backend.actions}>
                  <Button icon="search" onClick={() => void checkPaths()} loading={busy === 'check'}>{busy === 'check' ? '检测中…' : '检测路径'}</Button>
                  <Button icon="refresh" onClick={() => void refreshRuntime()} loading={busy === 'runtime'}>刷新状态</Button>
                </div>
                <p className={backend.hint}>启动/停止、日志与自动释放都在「后端控制」页；这里只改配置。</p>
              </div>
            ) : <p className={styles.empty}>选择左侧实例进行编辑。</p>}
          </section>
        </div>
      )}

      <div className={styles.defaultBar}>
        <div>
          <span className={styles.label}>CURRENT INSTANCE</span>
          <strong>{current?.name || '未选择实例'}</strong>
          <code>{current ? lastSegment(current.project_dir) : '没有当前实例'}</code>
        </div>
        <div className={styles.defaultActions}>
          <Button variant="quiet" icon="trash" onClick={() => selected && setDeleteTarget(selected)} disabled={Boolean(busy) || onlyOne || !selected} title={onlyOne ? '至少保留一个实例' : '删除所选实例'}>删除</Button>
          <Button variant="accent" icon="check" onClick={() => void setCurrent()} disabled={Boolean(busy) || isCurrent || !selected}>设为当前</Button>
        </div>
      </div>

      <Modal open={createOpen} title="新增 Modal 实例" wide onClose={() => setCreateOpen(false)} footer={<><Button onClick={() => setCreateOpen(false)} disabled={Boolean(busy)}>取消</Button><Button variant="primary" icon="plus" onClick={() => void create()} disabled={Boolean(busy) || !createDraft.name.trim() || !createDraft.project_dir.trim()}>{busy === 'create' ? '保存中…' : '新增实例'}</Button></>}>
        <div className={styles.form}>
          <Field label="名称"><Input value={createDraft.name} onChange={(event) => setCreateDraft({ ...createDraft, name: event.target.value })} placeholder="Modal L4" /></Field>
          <Field label="modal-fizgig 目录" hint="包含 app.py 与 deployment_config.py"><Input value={createDraft.project_dir} onChange={(event) => setCreateDraft({ ...createDraft, project_dir: event.target.value })} placeholder="~/Projects/…/modal-fizgig" /></Field>
          <div className={backend.fields}>
            <Field label="GPU" hint="映射到 MODAL_GPU"><Input value={createDraft.gpu} onChange={(event) => setCreateDraft({ ...createDraft, gpu: event.target.value })} placeholder="L4" /></Field>
            <Field label="启动超时（秒）"><Input type="number" min={60} max={7200} value={createDraft.startup_timeout_seconds} onChange={(event) => setCreateDraft({ ...createDraft, startup_timeout_seconds: Math.max(60, Number(event.target.value) || 60) })} /></Field>
          </div>
          <p className={styles.hint}>新增后可以继续在这个面板里补充 app.py、profile、保活与释放策略。</p>
          {error && <p className={styles.error}>{error}</p>}
        </div>
      </Modal>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title={`删除实例「${deleteTarget?.name || ''}」？`}
        message="只删除这个 Modal 启动配置；项目和 Modal 上的应用、Volume 都不受影响。"
        confirmLabel="删除"
        dangerous
        onClose={() => setDeleteTarget(null)}
        onConfirm={() => void remove()}
      />
    </div>
  );
}
