import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Badge, Button, Field, Input, Textarea, useToast } from '@xmsthc/studio-ui';
import { useFizgig, useFizgigProcess, useModalRuntime } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { openWorkspaceSettings } from '../../app/workspaceSettings';
import { queryKeys } from '../../app/query';
import type { FizgigProcessConfig } from '../../api/types';
import { fizgigProcessLabel } from '../../lib/runtimeLabels';
import styles from './BackendSettings.module.css';

const EMPTY_PROCESS: FizgigProcessConfig = {
  host: '',
  workdir: '',
  start_command: '',
  stop_command: '',
  health_url: '',
  startup_timeout_seconds: 600,
  stop_timeout_seconds: 60,
};

export function FizgigPanel() {
  const source = useStudioSource();
  const client = useQueryClient();
  const navigate = useWorkspaceNavigate();
  const { pushToast } = useToast();
  const fizgig = useFizgig().data;
  const runtime = useModalRuntime().data;
  const processQuery = useFizgigProcess();
  const [url, setUrl] = useState('');
  const [token, setToken] = useState('');
  const [process, setProcess] = useState<FizgigProcessConfig>(EMPTY_PROCESS);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const hydrated = useRef(false);

  useEffect(() => {
    const saved = fizgig?.url || runtime?.fizgig_url || '';
    if (saved) setUrl((current) => current || saved);
  }, [fizgig?.url, runtime?.fizgig_url]);

  useEffect(() => {
    if (!processQuery.data || hydrated.current) return;
    hydrated.current = true;
    const { phase: _phase, detail: _detail, error: _error, logs: _logs, pid: _pid,
      started_at: _started, ready_at: _ready, stopped_at: _stopped, ...config } = processQuery.data;
    setProcess((current) => ({ ...current, ...config }));
  }, [processQuery.data]);

  const saveConnection = async () => {
    setBusy('connection');
    setError('');
    try {
      const state = await source.saveFizgig({
        url: url.trim(),
        ...(token.trim() ? { proxy_token: token.trim() } : {}),
      });
      client.setQueryData(queryKeys.fizgig, state);
      setUrl(state.url || url);
      await client.invalidateQueries({ queryKey: queryKeys.modalRuntime });
      setToken('');
      pushToast({
        message: state.connected ? 'Fizgig 已连接' : '地址已保存，但暂时连不上；请检查 URL 和代理令牌',
        tone: state.connected ? 'success' : 'danger',
      });
      if (!state.connected) setError(state.detail || 'Fizgig 未响应');
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : '保存 Fizgig 连接失败';
      setError(message);
      pushToast({ message, tone: 'danger' });
    } finally {
      setBusy('');
    }
  };

  const saveProcess = async () => {
    setBusy('process');
    setError('');
    try {
      const state = await source.saveFizgigProcess(process);
      client.setQueryData(queryKeys.fizgigProcess, state);
      setProcess({
        host: state.host, workdir: state.workdir, start_command: state.start_command,
        stop_command: state.stop_command, health_url: state.health_url,
        startup_timeout_seconds: state.startup_timeout_seconds,
        stop_timeout_seconds: state.stop_timeout_seconds,
      });
      pushToast({ message: 'Fizgig 进程启动器已保存', tone: 'success' });
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : '保存 Fizgig 启动器失败';
      setError(message);
      pushToast({ message, tone: 'danger' });
    } finally {
      setBusy('');
    }
  };

  const modalManaged = Boolean(fizgig?.url && /\.modal\.run(?:[:/]|$)/i.test(fizgig.url));

  return (
    <div className={styles.body}>
      <header className={styles.hero}>
        <span>FIZGIG / TRAINING</span>
        <h3>训练后端连接与进程</h3>
        <p>Fizgig 是训练执行端。这里保存连接和本机/SSH 启动命令；启停在后端控制页操作。</p>
      </header>

      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <div><span className={styles.kicker}>01 · CONNECTION</span><strong>Fizgig Web 连接</strong></div>
          <Badge tone={fizgig?.connected ? 'accent' : 'warn'} dot>{fizgig?.connected ? '已连接' : '未连接'}</Badge>
        </div>
        <div className={styles.fields}>
          <Field label="Fizgig Web URL" hint="例如 https://…modal.run 或 http://127.0.0.1:18081">
            <Input value={url} onChange={(event) => setUrl(event.target.value)} placeholder="http://127.0.0.1:18081" />
          </Field>
          <Field label="代理令牌" hint={fizgig?.has_proxy_token || runtime?.has_proxy_token ? '已保存；留空保持不变' : 'Modal 代理令牌 / 后端鉴权令牌'}>
            <Input type="password" value={token} onChange={(event) => setToken(event.target.value)} placeholder={fizgig?.has_proxy_token ? '已保存' : 'wk-…ws-…'} />
          </Field>
        </div>
        <div className={styles.statusLine}>
          <span>{fizgig?.detail || '还没有连接 Fizgig'}</span>
          {fizgig?.stats?.device_name && <code>{fizgig.stats.device_name}</code>}
          {modalManaged && <Badge tone="accent">Modal 托管</Badge>}
        </div>
        <div className={styles.actions}>
          <Button variant="primary" icon="check" onClick={() => void saveConnection()} disabled={busy === 'connection' || !url.trim()}>
            {busy === 'connection' ? '保存中…' : '保存并连接'}
          </Button>
          <Button icon="play" onClick={() => navigate('/runtimes')}>去后端控制</Button>
          <Button icon="server" onClick={() => openWorkspaceSettings('modal')}>Modal 启动配置</Button>
        </div>
        <p className={styles.hint}>Modal 托管时，启动/停止在 Modal 卡片；本机或 SSH Fizgig 使用下面的启动器。</p>
      </section>

      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <div><span className={styles.kicker}>02 · PROCESS LAUNCHER</span><strong>本机 / SSH 启动器</strong></div>
          <Badge tone={processQuery.data?.phase === 'ready' ? 'accent' : processQuery.data?.phase === 'error' ? 'danger' : 'default'} dot>
            {fizgigProcessLabel(processQuery.data?.phase)}
          </Badge>
        </div>
        <div className={styles.fields3}>
          <Field label="SSH host" hint="留空=本机；例如 myhost">
            <Input value={process.host} onChange={(event) => setProcess({ ...process, host: event.target.value })} placeholder="留空=本机" />
          </Field>
          <Field label="工作目录" hint="远端或本机的启动目录">
            <Input value={process.workdir} onChange={(event) => setProcess({ ...process, workdir: event.target.value })} placeholder="/opt/fizgig" />
          </Field>
          <Field label="健康检查 URL" hint="留空时用上面的 Fizgig URL">
            <Input value={process.health_url} onChange={(event) => setProcess({ ...process, health_url: event.target.value })} placeholder="http://127.0.0.1:18081" />
          </Field>
        </div>
        <Field label="启动命令" hint="在本机或 SSH host 上执行；可以是启动脚本或隧道命令">
          <Textarea rows={2} value={process.start_command} onChange={(event) => setProcess({ ...process, start_command: event.target.value })} placeholder="bash /opt/aigate/20_start_fizgig.sh" />
        </Field>
        <Field label="停止命令" hint="关闭 Fizgig 进程；SSH 模式下必填">
          <Textarea rows={2} value={process.stop_command} onChange={(event) => setProcess({ ...process, stop_command: event.target.value })} placeholder="pkill -f 'bootstrap.py serve'" />
        </Field>
        <div className={styles.fields}>
          <Field label="启动超时（秒）">
            <Input type="number" min={30} max={7200} value={process.startup_timeout_seconds} onChange={(event) => setProcess({ ...process, startup_timeout_seconds: Math.max(30, Number(event.target.value) || 30) })} />
          </Field>
          <Field label="停止超时（秒）">
            <Input type="number" min={5} max={600} value={process.stop_timeout_seconds} onChange={(event) => setProcess({ ...process, stop_timeout_seconds: Math.max(5, Number(event.target.value) || 5) })} />
          </Field>
        </div>
        <div className={styles.actions}>
          <Button variant="primary" icon="server" onClick={() => void saveProcess()} disabled={busy === 'process'}>
            {busy === 'process' ? '保存中…' : '保存启动器'}
          </Button>
          <Button icon="play" onClick={() => navigate('/runtimes')}>去后端控制启停</Button>
        </div>
        {processQuery.data?.detail && <p className={styles.hint}>{processQuery.data.detail}</p>}
        {processQuery.data?.error && <p className={styles.error}>{processQuery.data.error}</p>}
        {processQuery.data?.logs?.length ? (
          <details className={styles.hint}>
            <summary>{processQuery.data.logs.length} 行启动日志</summary>
            <pre>{processQuery.data.logs.slice(-80).join('\n')}</pre>
          </details>
        ) : null}
      </section>

      {error && <p className={styles.error}>{error}</p>}
    </div>
  );
}
