import { useEffect, useRef, useState } from 'react';
import type { ModalGpuOption, ModalInstance, ModalInstanceInput } from '../api/types';
import { Button, Checkbox, Field, Input, Select } from '@xmsthc/studio-ui';
import styles from './ModalLaunchForm.module.css';

/** Everything the launcher owns; the signature decides when to re-hydrate the form. */
function launchSignature(status?: ModalInstance): string {
  return JSON.stringify([
    status?.project_dir, status?.app_file, status?.cli_path, status?.app_name,
    status?.profile, status?.environment, status?.gpu, status?.min_containers,
    status?.prefetch_models, status?.auto_proxy_token, status?.auto_stop,
    status?.stop_grace_seconds, status?.startup_timeout_seconds,
  ]);
}

/**
 * The launch configuration of one Modal instance, edited in place — no dialog.
 * The panel owns the instance list; the form only edits the selected instance.
 */
export function ModalLaunchForm({
  initial,
  warning,
  catalog,
  onSave,
}: {
  initial?: ModalInstance;
  warning?: string;
  catalog?: ModalGpuOption[];
  onSave: (input: ModalInstanceInput) => Promise<void>;
}) {
  const [projectDir, setProjectDir] = useState('');
  const [appFile, setAppFile] = useState('app.py');
  const [cliPath, setCliPath] = useState('');
  const [appName, setAppName] = useState('modal-fizgig');
  const [profile, setProfile] = useState('');
  const [environment, setEnvironment] = useState('');
  const [gpu, setGpu] = useState('L4');
  const [allowedGpus, setAllowedGpus] = useState<string[]>([]);
  const [autoGpu, setAutoGpu] = useState(true);
  const [minContainers, setMinContainers] = useState(1);
  const [prefetch, setPrefetch] = useState(false);
  const [autoToken, setAutoToken] = useState(true);
  const [autoStop, setAutoStop] = useState(true);
  const [stopGrace, setStopGrace] = useState(90);
  const [startupTimeout, setStartupTimeout] = useState(1200);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const hydrated = useRef('');
  const signature = launchSignature(initial);
  const latestInitial = useRef(initial);
  latestInitial.current = initial;

  useEffect(() => {
    if (hydrated.current === signature) return;
    hydrated.current = signature;
    const source = latestInitial.current;
    setProjectDir(source?.project_dir || '');
    setAppFile(source?.app_file || 'app.py');
    setCliPath(source?.cli_path || '');
    setAppName(source?.app_name || 'modal-fizgig');
    setProfile(source?.profile || '');
    setEnvironment(source?.environment || '');
    setGpu(source?.gpu || 'L4');
    setAllowedGpus(source?.allowed_gpus ?? []);
    setAutoGpu(source?.auto_gpu ?? true);
    setMinContainers(source?.min_containers ?? 1);
    setPrefetch(Boolean(source?.prefetch_models));
    setAutoToken(source?.auto_proxy_token ?? true);
    setAutoStop(source?.auto_stop ?? true);
    setStopGrace(source?.stop_grace_seconds ?? 90);
    setStartupTimeout(source?.startup_timeout_seconds ?? 1200);
    setError('');
    setNote('');
  }, [signature]);

  const save = async () => {
    setSaving(true);
    setError('');
    setNote('');
    try {
      await onSave({
        project_dir: projectDir,
        app_file: appFile,
        cli_path: cliPath,
        app_name: appName,
        profile,
        environment,
        gpu,
        allowed_gpus: allowedGpus,
        auto_gpu: autoGpu,
        min_containers: minContainers,
        prefetch_models: prefetch,
        auto_proxy_token: autoToken,
        auto_stop: autoStop,
        stop_grace_seconds: stopGrace,
        startup_timeout_seconds: startupTimeout,
      });
      setNote('启动配置已保存');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '保存启动配置失败');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className={styles.form}>
      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <div><span className={styles.kicker}>01 · MODAL PROJECT</span><h3>应用与 CLI</h3></div>
          <span className={styles.note}>Studio 在你的本机运行 Modal CLI</span>
        </div>
        <Field label="modal-fizgig 目录" hint="包含 app.py 和 deployment_config.py">
          <Input aria-label="modal-fizgig 目录" value={projectDir} onChange={(event) => setProjectDir(event.target.value)} placeholder="~/Projects/…/modal-fizgig" />
        </Field>
        <div className={styles.pair}>
          <Field label="app.py" hint="相对项目目录">
            <Input aria-label="Modal app 文件" value={appFile} onChange={(event) => setAppFile(event.target.value)} />
          </Field>
          <Field label="App 名" hint="Modal 部署名">
            <Input aria-label="Modal App 名" value={appName} onChange={(event) => setAppName(event.target.value)} />
          </Field>
        </div>
        <Field label="Modal CLI" hint="留空时优先使用项目 .venv/bin/modal">
          <Input aria-label="Modal CLI 路径" value={cliPath} onChange={(event) => setCliPath(event.target.value)} placeholder="自动查找" />
        </Field>
        <div className={styles.pair}>
          <Field label="profile" hint="留空使用 Modal 当前 profile">
            <Input aria-label="Modal profile" value={profile} onChange={(event) => setProfile(event.target.value)} placeholder="当前 profile" />
          </Field>
          <Field label="environment" hint="留空使用默认环境">
            <Input aria-label="Modal environment" value={environment} onChange={(event) => setEnvironment(event.target.value)} placeholder="default" />
          </Field>
        </div>
        {warning && <p className={styles.warning}>{warning}</p>}
      </section>

      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <div><span className={styles.kicker}>02 · CLOUD GPU</span><h3>资源与释放</h3></div>
          <span className={styles.note}>部署本身不训练；启动 Fizgig 后 GPU 开始计费</span>
        </div>
        <div className={styles.pair}>
          <Field label="GPU" hint={autoGpu ? "自动选最便宜且装得下的卡（L4 起）" : "映射到 MODAL_GPU"}>
            <Input aria-label="Modal GPU" value={gpu} onChange={(event) => setGpu(event.target.value)} placeholder="L4" readOnly={autoGpu} />
          </Field>
          <Field label="保活容器" hint="训练期间建议 1">
            <Select className={styles.select} aria-label="Modal 保活容器" value={minContainers} onChange={(event) => setMinContainers(Number(event.target.value))}>
              <option value={1}>1 · 保持一个 GPU 容器</option>
              <option value={0}>0 · 仅按请求启动（可能空闲中断）</option>
            </Select>
          </Field>
        </div>
        <div className={styles.gpuList}>
          <Checkbox label="自动选择 GPU（按预估显存选最便宜的）" checked={autoGpu} onChange={(event) => setAutoGpu(event.target.checked)} />
          {autoGpu && (catalog ?? []).map((option) => (
            <Checkbox
              key={option.id}
              label={`${option.label} · ${option.vram_gb}GB · ${option.usd_per_hour.toFixed(2)}/h`}
              checked={allowedGpus.includes(option.id)}
              onChange={(event) => setAllowedGpus((current) => (event.target.checked
                ? [...current, option.id]
                : current.filter((item) => item !== option.id)))}
            />
          ))}
          {autoGpu && (
            <p className={styles.hint}>
              按任务预估显存从允许的卡里挑最便宜的；一张都不勾选时用默认的 L4 / A10G / L40S / A100-40GB。
            </p>
          )}
        </div>
        <Checkbox
          label={<strong>训练完成后自动释放 Modal</strong>}
          hint="全局队列没有运行中、排队中或待确认的测试后，执行 modal app stop；Volume 中的模型、数据和 LoRA 不受影响。"
          checked={autoStop}
          onChange={(event) => setAutoStop(event.target.checked)}
        />
        <div className={styles.pair}>
          <Field label="排空后等待（秒）" hint="给 Volume 最终提交留时间">
            <Input type="number" min={0} max={3600} value={stopGrace} onChange={(event) => setStopGrace(Math.max(0, Number(event.target.value) || 0))} />
          </Field>
          <Field label="Fizgig 启动超时（秒）" hint="首次唤醒 GPU 可更久">
            <Input type="number" min={60} max={7200} value={startupTimeout} onChange={(event) => setStartupTimeout(Math.max(60, Number(event.target.value) || 60))} />
          </Field>
        </div>
        <Checkbox
          label={<strong>部署时预取模型</strong>}
          hint="首次准备约 140 GB，会显著拉长部署；模型已缓存在 Volume 时保持关闭。"
          checked={prefetch}
          onChange={(event) => setPrefetch(event.target.checked)}
        />
      </section>

      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <div><span className={styles.kicker}>03 · FIZGIG ACCESS</span><h3>Fizgig 连接</h3></div>
          <span className={styles.note}>URL 与令牌在「Fizgig 训练」面板管理</span>
        </div>
        <Checkbox
          label={<strong>缺少令牌时自动生成</strong>}
          hint="运行 modal workspace proxy-tokens create --json，只保存 Authorization；生成的令牌会写回 Fizgig 连接设置。"
          checked={autoToken}
          onChange={(event) => setAutoToken(event.target.checked)}
        />
        <p className={styles.hint}>
          Fizgig 使用 Modal 的 <code>requires_proxy_auth</code>。启动会部署应用并主动请求 Fizgig，
          直到 schema 返回就绪；发现的新 URL/令牌会自动写入 Fizgig 连接设置，不需要在这里重复填写。
        </p>
      </section>

      {error && <p className={styles.error}>{error}</p>}
      <div className={styles.actions}>
        <Button variant="primary" icon="server" onClick={() => void save()} disabled={saving || !projectDir.trim()}>
          {saving ? '保存中…' : '保存启动配置'}
        </Button>
        <span className={styles.note}>保存后立即写入 data/modal.json；启动/停止在「后端控制」页。</span>
        {note && <span className={styles.saved}>{note}</span>}
      </div>
    </div>
  );
}
