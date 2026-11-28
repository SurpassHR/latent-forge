import { useEffect, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Button, Field, Input, useToast } from '@xmsthc/studio-ui';
import type { FizgigState, ModalRuntimeStatus } from '../api/types';
import { useStudioSource } from '../app/DataSourceContext';
import { queryKeys } from '../app/query';
import styles from './FizgigConnectCard.module.css';

export function FizgigConnectCard({
  fizgig,
  runtime,
  onConfigureModal,
  onStartModal,
  compact = false,
}: {
  fizgig?: FizgigState;
  runtime?: ModalRuntimeStatus;
  onConfigureModal: () => void;
  onStartModal?: () => void;
  compact?: boolean;
}) {
  const source = useStudioSource();
  const client = useQueryClient();
  const { pushToast } = useToast();
  const [url, setUrl] = useState(fizgig?.url || runtime?.fizgig_url || '');
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const saved = fizgig?.url || runtime?.fizgig_url || '';
    if (saved) setUrl((current) => current || saved);
  }, [fizgig?.url, runtime?.fizgig_url]);

  const connect = async () => {
    setBusy(true);
    setError('');
    try {
      const state = await source.saveFizgig({
        url: url.trim(),
        ...(token.trim() ? { proxy_token: token.trim() } : {}),
      });
      await Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.fizgig }),
        client.invalidateQueries({ queryKey: queryKeys.modalRuntime }),
      ]);
      setToken('');
      pushToast({
        message: state.connected ? 'Fizgig 已连接' : 'Fizgig 地址已保存，但仍无法连接；请检查 URL 和代理令牌',
        tone: state.connected ? 'success' : 'danger',
      });
      if (!state.connected) setError(state.detail || 'Fizgig 未响应');
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : '连接 Fizgig 失败';
      setError(message);
      pushToast({ message, tone: 'danger' });
    } finally {
      setBusy(false);
    }
  };

  const modalStarting = Boolean(runtime?.phase && ['preparing', 'deploying', 'starting_fizgig'].includes(runtime.phase));

  return (
    <section className={`${styles.card} ${compact ? styles.compact : ''}`}>
      <header className={styles.head}>
        <div>
          <strong>连接 Fizgig 后端</strong>
          <span>Modal 只是可选启动方式。任何可访问的 Fizgig 后端，填 URL + 代理令牌即可训练。</span>
        </div>
        {fizgig?.connected && <span className={styles.online}>已连接</span>}
      </header>
      <div className={styles.fields}>
        <Field label="Fizgig Web URL" hint="例如 https://…modal.run">
          <Input
            aria-label="Fizgig Web URL"
            value={url}
            onChange={(event) => setUrl(event.target.value)}
            placeholder="https://…modal.run"
          />
        </Field>
        <Field
          label="代理令牌"
          hint={fizgig?.has_proxy_token || runtime?.has_proxy_token ? '已保存；留空保持不变' : 'Modal 代理令牌 / 后端鉴权令牌'}
        >
          <Input
            type="password"
            aria-label="Fizgig 代理令牌"
            value={token}
            onChange={(event) => setToken(event.target.value)}
            placeholder={fizgig?.has_proxy_token || runtime?.has_proxy_token ? '已保存' : 'wk-…ws-…'}
          />
        </Field>
      </div>
      {error && <p className={styles.error}>{error}</p>}
      <div className={styles.actions}>
        <Button variant="primary" icon="check" onClick={() => void connect()} disabled={busy || !url.trim()}>
          {busy ? '连接中…' : '连接 Fizgig'}
        </Button>
        {runtime?.phase === 'ready' && !fizgig?.connected && (
          <Button icon="refresh" onClick={() => void client.invalidateQueries({ queryKey: queryKeys.fizgig })}>
            刷新连接状态
          </Button>
        )}
        {onStartModal && runtime?.configured && !fizgig?.connected && (
          <Button icon="play" onClick={onStartModal} disabled={modalStarting}>
            {modalStarting ? 'Modal 启动中…' : '用 Modal 启动（可选）'}
          </Button>
        )}
        <Button icon="settings" onClick={onConfigureModal}>
          Modal 配置（可选）
        </Button>
      </div>
      {runtime?.detail && <p className={styles.note}>{runtime.detail}</p>}
    </section>
  );
}
