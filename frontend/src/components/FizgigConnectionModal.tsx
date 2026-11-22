import { useEffect, useState } from 'react';
import type { FizgigConnectionInput, FizgigState } from '../api/types';
import { Button, Field } from './ui';
import { Modal } from './Modal';
import styles from './FizgigConnectionModal.module.css';

export function FizgigConnectionModal({
  open,
  initial,
  onClose,
  onSave,
}: {
  open: boolean;
  initial?: FizgigState;
  onClose: () => void;
  onSave: (input: FizgigConnectionInput) => Promise<FizgigState>;
}) {
  const [url, setUrl] = useState('');
  const [proxyToken, setProxyToken] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) return;
    setUrl(initial?.url || '');
    setProxyToken('');
    setError('');
  }, [initial?.url, open]);

  const save = async () => {
    setSaving(true);
    setError('');
    try {
      const state = await onSave({
        url,
        ...(proxyToken ? { proxy_token: proxyToken } : {}),
      });
      if (state.connected) onClose();
      else setError(state.detail || '连接失败');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '连接失败');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title="连接 Modal Fizgig"
      onClose={onClose}
      footer={<><Button onClick={onClose} disabled={saving}>取消</Button><Button variant="primary" icon="server" onClick={save} disabled={saving || !url.trim()}>{saving ? '测试连接…' : '测试并保存'}</Button></>}
    >
      <div className={styles.form}>
        <Field label="Fizgig Web URL" hint="Modal deploy 输出的 https://…modal.run">
          <input className={styles.input} value={url} onChange={(event) => setUrl(event.target.value)} placeholder="https://…modal.run" />
        </Field>
        <Field label="Modal 代理令牌" hint={initial?.has_proxy_token ? '已保存；留空保持不变' : 'modal workspace proxy-tokens create --name lora-studio'}>
          <input className={styles.input} value={proxyToken} onChange={(event) => setProxyToken(event.target.value)} placeholder={initial?.has_proxy_token ? '已保存' : 'wk-…ws-… 或 Bearer wk-…ws-…'} />
        </Field>
        <p className={styles.hint}>Modal 代理在请求到达 Fizgig 前完成 <code>requires_proxy_auth</code> 的 header 验证；Fizgig 没有单独的登录密码。令牌只保存在本机 <code>data/fizgig.json</code>，不会出现在 agent 对话里。</p>
        {error && <p className={styles.error}>{error}</p>}
      </div>
    </Modal>
  );
}
