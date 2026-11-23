import { useEffect, useRef, useState } from 'react';
import type { ModalRuntimeInput, ModalRuntimeStatus } from '../api/types';
import { Button, Field, Select } from './ui';
import { Modal } from './Modal';
import styles from './ModalRuntimeModal.module.css';

export function ModalRuntimeModal({
  open,
  initial,
  onClose,
  onSave,
}: {
  open: boolean;
  initial?: ModalRuntimeStatus;
  onClose: () => void;
  onSave: (input: ModalRuntimeInput) => Promise<ModalRuntimeStatus>;
}) {
  const [projectDir, setProjectDir] = useState('');
  const [appFile, setAppFile] = useState('app.py');
  const [cliPath, setCliPath] = useState('');
  const [appName, setAppName] = useState('modal-fizgig');
  const [profile, setProfile] = useState('');
  const [environment, setEnvironment] = useState('');
  const [gpu, setGpu] = useState('L4->A10G');
  const [minContainers, setMinContainers] = useState(1);
  const [prefetch, setPrefetch] = useState(false);
  const [url, setUrl] = useState('');
  const [proxyToken, setProxyToken] = useState('');
  const [autoToken, setAutoToken] = useState(true);
  const [autoStop, setAutoStop] = useState(true);
  const [stopGrace, setStopGrace] = useState(90);
  const [startupTimeout, setStartupTimeout] = useState(1200);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const latestInitial = useRef(initial);
  latestInitial.current = initial;

  useEffect(() => {
    if (!open) return;
    const source = latestInitial.current;
    setProjectDir(source?.project_dir || '');
    setAppFile(source?.app_file || 'app.py');
    setCliPath(source?.cli_path || '');
    setAppName(source?.app_name || 'modal-fizgig');
    setProfile(source?.profile || '');
    setEnvironment(source?.environment || '');
    setGpu(source?.gpu || 'L4->A10G');
    setMinContainers(source?.min_containers ?? 1);
    setPrefetch(Boolean(source?.prefetch_models));
    setUrl(source?.fizgig_url || '');
    setProxyToken('');
    setAutoToken(source?.auto_proxy_token ?? true);
    setAutoStop(source?.auto_stop ?? true);
    setStopGrace(source?.stop_grace_seconds ?? 90);
    setStartupTimeout(source?.startup_timeout_seconds ?? 1200);
    setError('');
  }, [open]);

  const save = async () => {
    setSaving(true);
    setError('');
    try {
      const state = await onSave({
        project_dir: projectDir,
        app_file: appFile,
        cli_path: cliPath,
        app_name: appName,
        profile,
        environment,
        gpu,
        min_containers: minContainers,
        prefetch_models: prefetch,
        auto_proxy_token: autoToken,
        auto_stop: autoStop,
        stop_grace_seconds: stopGrace,
        startup_timeout_seconds: startupTimeout,
        ...(url ? { fizgig_url: url } : {}),
        ...(proxyToken ? { proxy_token: proxyToken } : {}),
      });
      if (!state.configured) {
        setError('配置已保存，但项目目录、app.py 或 Modal CLI 仍未通过检查');
        return;
      }
      onClose();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '保存启动配置失败');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title="Modal 启动配置"
      wide
      onClose={onClose}
      footer={<>
        <Button onClick={onClose} disabled={saving}>取消</Button>
        <Button variant="primary" icon="server" onClick={() => void save()} disabled={saving || !projectDir.trim()}>
          {saving ? '保存中…' : '保存启动配置'}
        </Button>
      </>}
    >
      <div className={styles.form}>
        <section className={styles.section}>
          <div className={styles.sectionHead}>
            <div><span className={styles.kicker}>01 · MODAL PROJECT</span><h3>应用与 CLI</h3></div>
            <span className={styles.note}>Studio 在你的本机运行 Modal CLI</span>
          </div>
          <Field label="modal-fizgig 目录" hint="包含 app.py 和 deployment_config.py">
            <input className={styles.input} aria-label="modal-fizgig 目录" value={projectDir} onChange={(event) => setProjectDir(event.target.value)} placeholder="~/Projects/…/modal-fizgig" />
          </Field>
          <div className={styles.pair}>
            <Field label="app.py" hint="相对项目目录">
              <input className={styles.input} aria-label="Modal app 文件" value={appFile} onChange={(event) => setAppFile(event.target.value)} />
            </Field>
            <Field label="App 名" hint="Modal 部署名">
              <input className={styles.input} aria-label="Modal App 名" value={appName} onChange={(event) => setAppName(event.target.value)} />
            </Field>
          </div>
          <Field label="Modal CLI" hint="留空时优先使用项目 .venv/bin/modal">
            <input className={styles.input} aria-label="Modal CLI 路径" value={cliPath} onChange={(event) => setCliPath(event.target.value)} placeholder="自动查找" />
          </Field>
          <div className={styles.pair}>
            <Field label="profile" hint="留空使用 Modal 当前 profile">
              <input className={styles.input} aria-label="Modal profile" value={profile} onChange={(event) => setProfile(event.target.value)} placeholder="当前 profile" />
            </Field>
            <Field label="environment" hint="留空使用默认环境">
              <input className={styles.input} aria-label="Modal environment" value={environment} onChange={(event) => setEnvironment(event.target.value)} placeholder="default" />
            </Field>
          </div>
          {initial && !initial.configured && (
            <p className={styles.warning}>当前路径尚未通过检查：{!initial.project_exists ? '项目目录不存在；' : ''}{!initial.cli_found ? '找不到 Modal CLI；' : ''}{!initial.app_file_exists ? 'app.py 不存在；' : ''}</p>
          )}
        </section>

        <section className={styles.section}>
          <div className={styles.sectionHead}>
            <div><span className={styles.kicker}>02 · CLOUD GPU</span><h3>资源与释放</h3></div>
            <span className={styles.note}>部署本身不训练；启动 Fizgig 后 GPU 开始计费</span>
          </div>
          <div className={styles.pair}>
            <Field label="GPU" hint="映射到 MODAL_GPU">
              <input className={styles.input} aria-label="Modal GPU" value={gpu} onChange={(event) => setGpu(event.target.value)} placeholder="L4->A10G" />
            </Field>
            <Field label="保活容器" hint="训练期间建议 1">
              <Select className={styles.select} aria-label="Modal 保活容器" value={minContainers} onChange={(event) => setMinContainers(Number(event.target.value))}>
                <option value={1}>1 · 保持一个 GPU 容器</option>
                <option value={0}>0 · 仅按请求启动（可能空闲中断）</option>
              </Select>
            </Field>
          </div>
          <label className={styles.check}>
            <input type="checkbox" checked={autoStop} onChange={(event) => setAutoStop(event.target.checked)} />
            <span><strong>训练完成后自动释放 Modal</strong><small>全局队列没有运行中、排队中或待确认的测试后，执行 `modal app stop`；Volume 中的模型、数据和 LoRA 不受影响。</small></span>
          </label>
          <div className={styles.pair}>
            <Field label="排空后等待（秒）" hint="给 Volume 最终提交留时间">
              <input className={styles.input} type="number" min={0} max={3600} value={stopGrace} onChange={(event) => setStopGrace(Math.max(0, Number(event.target.value) || 0))} />
            </Field>
            <Field label="Fizgig 启动超时（秒）" hint="首次唤醒 GPU 可更久">
              <input className={styles.input} type="number" min={60} max={7200} value={startupTimeout} onChange={(event) => setStartupTimeout(Math.max(60, Number(event.target.value) || 60))} />
            </Field>
          </div>
          <label className={styles.check}>
            <input type="checkbox" checked={prefetch} onChange={(event) => setPrefetch(event.target.checked)} />
            <span><strong>部署时预取模型</strong><small>首次准备约 140 GB，会显著拉长部署；模型已缓存在 Volume 时保持关闭。</small></span>
          </label>
        </section>

        <section className={styles.section}>
          <div className={styles.sectionHead}>
            <div><span className={styles.kicker}>03 · FIZGIG ACCESS</span><h3>Web 地址与代理令牌</h3></div>
            <span className={styles.note}>令牌只保存在本机 data/fizgig.json</span>
          </div>
          <Field label="Fizgig Web URL" hint="同一 app 重新部署通常保持不变；启动时会尝试从 deploy 输出更新">
            <input className={styles.input} aria-label="Fizgig Web URL" value={url} onChange={(event) => setUrl(event.target.value)} placeholder="https://…modal.run" />
          </Field>
          <Field label="Modal 代理令牌" hint={initial?.has_proxy_token ? '已保存；留空保持不变' : '留空且启用自动生成时，启动会创建新令牌'}>
            <input className={styles.input} type="password" aria-label="Modal 代理令牌" value={proxyToken} onChange={(event) => setProxyToken(event.target.value)} placeholder={initial?.has_proxy_token ? '已保存' : 'wk-…ws-…'} />
          </Field>
          <label className={styles.check}>
            <input type="checkbox" checked={autoToken} onChange={(event) => setAutoToken(event.target.checked)} />
            <span><strong>缺少令牌时自动生成</strong><small>运行 `modal workspace proxy-tokens create --json`，只保存 Authorization，不显示在日志或 agent 结果里。</small></span>
          </label>
          <p className={styles.hint}>Fizgig 使用 Modal 的 <code>requires_proxy_auth</code>。启动会部署应用并主动请求 Fizgig，直到 schema 返回就绪；之后训练队列才可以开始上传和训练。</p>
        </section>
        {error && <p className={styles.error}>{error}</p>}
      </div>
    </Modal>
  );
}
