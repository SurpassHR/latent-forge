import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Badge, Button, useToast } from '@xmsthc/studio-ui';
import { useModalRuntime } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { openWorkspaceSettings } from '../../app/workspaceSettings';
import { queryKeys } from '../../app/query';
import type { ModalRuntimeInput, ModalRuntimePhase } from '../../api/types';
import { modalPhaseLabel } from '../../lib/runtimeLabels';
import { ModalRuntimeModal } from '../../components/ModalRuntimeModal';
import styles from './BackendSettings.module.css';

function tone(phase?: ModalRuntimePhase) {
  if (phase === 'ready') return 'accent' as const;
  if (phase === 'error') return 'danger' as const;
  if (phase && ['preparing', 'deploying', 'starting_fizgig', 'stopping'].includes(phase)) return 'warn' as const;
  return 'default' as const;
}

export function ModalPanel() {
  const source = useStudioSource();
  const client = useQueryClient();
  const navigate = useWorkspaceNavigate();
  const { pushToast } = useToast();
  const runtime = useModalRuntime().data;
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);

  const save = async (input: ModalRuntimeInput) => {
    setBusy(true);
    try {
      const state = await source.saveModalRuntime(input);
      client.setQueryData(queryKeys.modalRuntime, state);
      await client.invalidateQueries({ queryKey: queryKeys.fizgig });
      pushToast({
        message: state.configured ? 'Modal 启动配置已保存' : '配置已保存，但启动路径尚未通过检查',
        tone: state.configured ? 'success' : 'danger',
      });
      return state;
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={styles.body}>
      <header className={styles.hero}>
        <span>MODAL / AGENT RUNTIME</span>
        <h3>Agent 唤醒配置</h3>
        <p>Agent 使用这里的项目目录、CLI 和 GPU 配置部署 Modal，并唤醒托管在上面的 Fizgig。启动/停止在后端控制页操作。</p>
      </header>

      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <div><span className={styles.kicker}>01 · LAUNCH</span><strong>启动配置</strong></div>
          <Badge tone={tone(runtime?.phase)} dot>{modalPhaseLabel(runtime?.phase)}</Badge>
        </div>
        <div className={styles.statusLine}>
          <span>{runtime?.detail || '正在读取 Modal 配置…'}</span>
          {runtime?.app_name && <code>{runtime.app_name}</code>}
          {runtime?.gpu && <code>{runtime.gpu}</code>}
        </div>
        <div className={styles.fields}>
          <div><span className={styles.kicker}>PROJECT</span><p className={styles.hint}>{runtime?.project_dir || '未配置'}</p></div>
          <div><span className={styles.kicker}>APP / CLI</span><p className={styles.hint}>{runtime?.app_file || 'app.py'} · {runtime?.cli_resolved || runtime?.cli_path || '自动查找'}</p></div>
        </div>
        <div className={styles.statusLine}>
          <span>自动释放</span><code>{runtime ? (runtime.auto_stop ? '开启' : '关闭') : '读取中'}</code>
          <span>自动令牌</span><code>{runtime ? (runtime.auto_proxy_token ? '开启' : '关闭') : '读取中'}</code>
          <span>当前 Fizgig</span><code>{runtime?.fizgig_url || '启动后自动发现'}</code>
        </div>
        <div className={styles.actions}>
          <Button variant="primary" icon="settings" onClick={() => setOpen(true)} disabled={busy}>编辑启动配置</Button>
          <Button icon="play" onClick={() => navigate('/runtimes')}>去后端控制</Button>
          <Button icon="server" onClick={() => openWorkspaceSettings('fizgig')}>Fizgig 连接设置</Button>
        </div>
        {runtime?.error && <p className={styles.error}>{runtime.error}</p>}
      </section>

      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <div><span className={styles.kicker}>02 · AGENT</span><strong>Agent 如何使用</strong></div>
        </div>
        <p className={styles.hint}>
          用户明确要求启动训练后，Agent 通过 studio_modal_start 传 confirm_spend=true 使用这套配置。
          启动成功后自动发现的 Fizgig URL 和代理令牌会写回 Fizgig 连接设置；不需要在这里重复填写。
        </p>
        {runtime?.logs?.length ? (
          <details className={styles.hint}>
            <summary>{runtime.logs.length} 行启动日志</summary>
            <pre>{runtime.logs.slice(-80).join('\n')}</pre>
          </details>
        ) : null}
      </section>

      <ModalRuntimeModal open={open} initial={runtime} onClose={() => setOpen(false)} onSave={save} />
    </div>
  );
}
