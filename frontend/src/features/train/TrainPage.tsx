import { useEffect, useMemo, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { useDataset, useFizgig } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { Badge, Button, EmptyState, Field, Progress, Select } from '../../components/ui';
import { CommandBar } from '../../components/CommandBar';
import { FizgigConnectionModal } from '../../components/FizgigConnectionModal';
import { Icon } from '../../components/Icon';
import { useStudioStore } from '../../store/studio';
import type { FizgigConnectionInput, FizgigRun, TrainingStrategy } from '../../api/types';
import styles from './TrainPage.module.css';

function isRunning(run?: FizgigRun | null) {
  return Boolean(run && (run.running || ['starting', 'running'].includes(run.state)));
}
function formatBytes(value?: number) {
  if (!value) return '—';
  if (value > 1 << 30) return `${(value / (1 << 30)).toFixed(1)} GB`;
  if (value > 1 << 20) return `${(value / (1 << 20)).toFixed(0)} MB`;
  return `${Math.round(value / 1024)} KB`;
}

export function TrainPage() {
  const { name = '' } = useParams();
  const navigate = useWorkspaceNavigate();
  const source = useStudioSource();
  const client = useQueryClient();
  const datasetQuery = useDataset(name);
  const fizgigQuery = useFizgig();
  const pushToast = useStudioStore((state) => state.pushToast);
  const dataset = datasetQuery.data;
  const fizgig = fizgigQuery.data;
  const connected = Boolean(fizgig?.connected);
  const [liveRun, setLiveRun] = useState<FizgigRun | undefined>(undefined);
  const run = liveRun ?? fizgig?.run;
  const running = isRunning(run);
  const paused = run?.state === 'paused';
  const items = dataset?.items ?? [];
  const captioned = items.filter((item) => item.captioned).length;

  const families = useMemo(
    () => (fizgig?.schema?.families ?? []).filter((family) => !family.is_refmod),
    [fizgig?.schema?.families],
  );
  const [familyKey, setFamilyKey] = useState('');
  const [preset, setPreset] = useState('');
  const [loraName, setLoraName] = useState('');
  const [epochs, setEpochs] = useState(12);
  const [megapixels, setMegapixels] = useState('1.0');
  const [samplePrompt, setSamplePrompt] = useState('');
  const [strategy, setStrategy] = useState<TrainingStrategy>('test');
  const [connectOpen, setConnectOpen] = useState(false);
  const [starting, setStarting] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [logs, setLogs] = useState<string[]>([]);
  const since = useRef(0);

  useEffect(() => {
    if (!fizgig) return;
    setFamilyKey((current) => current || fizgig.family || families[0]?.key || 'krea2');
    setPreset((current) => current || fizgig.preset || '');
    setLoraName((current) => current || name);
    setEpochs((current) => current || fizgig.epochs || 12);
    // The saved Fizgig value is the formal-run target; test runs always use
    // the queue's low-resolution defaults (0.25 MP / 2 epochs).
    setMegapixels((current) => current || '1.0');
    setSamplePrompt((current) => current || fizgig.sample_prompt || '');
  }, [families, fizgig, name]);

  const family = families.find((entry) => entry.key === familyKey) ?? families[0];
  const presets = family?.presets ?? [];

  useEffect(() => {
    if (!family) return;
    if (!presets.some((entry) => entry.name === preset)) setPreset(presets[0]?.name || '');
  }, [family, preset, presets]);

  useEffect(() => {
    if (!connected) {
      setLiveRun(undefined);
      return;
    }
    let alive = true;
    const tick = async () => {
      try {
        const result = await source.getFizgigRun(since.current);
        if (!alive) return;
        if (result.run) setLiveRun(result.run);
        if (result.logs?.length) {
          setLogs((current) => [...current.slice(-160), ...result.logs.map((line) => String(line.text ?? line))]);
        }
        since.current = result.next || since.current;
      } catch {
        // The status query owns connection errors; the log stream is best-effort.
      }
    };
    void tick();
    const timer = window.setInterval(tick, 4_000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [connected, source]);

  const refresh = async () => {
    await Promise.all([
      client.invalidateQueries({ queryKey: queryKeys.fizgig }),
      client.invalidateQueries({ queryKey: queryKeys.datasets }),
    ]);
  };

  const refreshFields = (state: typeof fizgig) => {
    client.setQueryData(queryKeys.fizgig, state);
  };

  const saveConnection = async (input: FizgigConnectionInput) => {
    const state = await source.saveFizgig(input);
    refreshFields(state);
    if (state.connected) pushToast({ message: 'Fizgig 已连接', tone: 'success' });
    else pushToast({ message: state.detail || 'Fizgig 连接失败', tone: 'danger' });
    return state;
  };

  const upload = async () => {
    setUploading(true);
    try {
      const result = await source.uploadFizgigDataset(name);
      pushToast({ message: `已上传 ${name}（${result.folder || 'Fizgig'}）`, tone: 'success' });
      await refresh();
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '上传失败', tone: 'danger' });
    } finally {
      setUploading(false);
    }
  };

  const start = async () => {
    if (!familyKey) {
      pushToast({ message: '先选择一个 Fizgig 训练系列', tone: 'danger' });
      return;
    }
    setStarting(true);
    try {
      await source.enqueueTraining({
        name, strategy, family: familyKey, lora_name: loraName || name,
        epochs, megapixels, preset, sample_prompt: samplePrompt,
        formal_epochs: epochs, formal_megapixels: megapixels,
      });
      pushToast({ message: strategy === 'test' ? '测试训练已加入全局队列' : '正式训练已加入全局队列', tone: 'success' });
      await Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.trainingQueue }),
        client.invalidateQueries({ queryKey: queryKeys.fizgig }),
      ]);
      navigate('/train');
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法加入训练队列', tone: 'danger' });
    } finally {
      setStarting(false);
    }
  };

  const remoteDataset = fizgig?.datasets?.datasets?.find((entry) => entry.name === name);
  const progress = running ? Math.min(1, Math.max(0, (run?.progress?.percent ?? 0) / 100)) : (items.length ? captioned / items.length : 0);
  const outputs = (fizgig?.outputs?.runs ?? []).slice(0, 6);

  const inspector = (
    <div className={styles.inspector}>
      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <span className={styles.label}>FIZGIG 连接</span>
          <Badge tone={connected ? 'accent' : 'warn'} dot>{connected ? '在线' : '未连接'}</Badge>
        </div>
        <div className={styles.connectionName}>{fizgig?.url || '尚未配置'}</div>
        <p className={styles.hint}>{fizgig?.detail || '填写 Modal Fizgig 地址和 Modal 代理令牌。'}</p>
        <Button size="sm" icon="server" onClick={() => setConnectOpen(true)}>连接设置</Button>
      </section>

      <section className={styles.section}>
        <span className={styles.label}>训练参数</span>
        <Field label="训练策略" hint="默认先低分辨率测试，看样例后再排正式训练">
          <Select value={strategy} onChange={(event) => setStrategy(event.target.value as TrainingStrategy)}>
            <option value="test">先测试（0.25 MP / 2 epochs）→ 确认后正式</option>
            <option value="formal">直接正式训练（高分辨率）</option>
          </Select>
        </Field>
        <Field label="训练系列">
          <Select value={familyKey} onChange={(event) => { setFamilyKey(event.target.value); setPreset(''); }}>
            {families.map((entry) => <option key={entry.key} value={entry.key}>{entry.gui_label || entry.display_name || entry.key}</option>)}
          </Select>
        </Field>
        {presets.length > 0 && (
          <Field label="预设">
            <Select value={preset} onChange={(event) => setPreset(event.target.value)}>
              {presets.map((entry) => <option key={entry.name} value={entry.name}>{entry.name}</option>)}
            </Select>
          </Field>
        )}
        <Field label="LoRA 名称">
          <input className={styles.input} value={loraName} onChange={(event) => setLoraName(event.target.value)} placeholder={name} />
        </Field>
        <div className={styles.pair}>
          <Field label="正式 Epochs">
            <input className={styles.input} type="number" min={1} max={100} value={epochs} onChange={(event) => setEpochs(Math.max(1, Number(event.target.value) || 1))} />
          </Field>
          <Field label="正式 MP">
            <Select value={megapixels} onChange={(event) => setMegapixels(event.target.value)}>
              {['0.25', '0.37', '0.5', '0.75', '1.0'].map((value) => <option key={value} value={value}>{value}</option>)}
            </Select>
          </Field>
        </div>
        <Field label="预览 prompt" hint="Fizgig 每个 epoch 的样例图">
          <input className={styles.input} value={samplePrompt} onChange={(event) => setSamplePrompt(event.target.value)} placeholder="A high quality photo" />
        </Field>
        <p className={styles.hint}>{strategy === 'test'
          ? '测试阶段固定 2 epochs / 0.25 MP；通过后队列会按上面的正式参数安排高分辨率训练。'
          : '直接正式训练会按上面的 Epochs / MP 排队；开始训练会占用 Modal GPU 并按分钟计费。'}</p>
      </section>

      <section className={styles.section}>
        <span className={styles.label}>本地数据集</span>
        <div className={styles.facts}>
          <div><span>图片</span><strong>{items.length}</strong></div>
          <div><span>已打标</span><strong>{captioned}</strong></div>
          <div><span>远端</span><strong>{remoteDataset ? '已上传' : '未上传'}</strong></div>
          <div><span>组装</span><strong>{dataset?.built ? '完成' : '未完成'}</strong></div>
        </div>
        <Button size="sm" icon="upload" onClick={upload} disabled={!connected || !dataset?.built || uploading}>
          {uploading ? '上传中…' : '只上传，不训练'}
        </Button>
      </section>
    </div>
  );

  return (
    <>
      <ProjectWorkspace
        name={name}
        stage="train"
        inspectorTitle="训练控制台"
        inspectorEyebrow="TRAIN"
        inspector={inspector}
        commandBar={
          <CommandBar
            left={<span className={styles.barMeta}>{items.length} 张 · {captioned} 已打标</span>}
            center={<span>{running ? `训练中 · ${run?.progress?.epoch ?? 0}/${run?.progress?.total_epochs ?? epochs} epoch` : paused ? 'Fizgig 已暂停' : connected ? 'Fizgig 已连接' : '等待连接 Fizgig'}</span>}
            progress={progress}
            actions={
              <>
                <Button icon="refresh" onClick={refresh} disabled={fizgigQuery.isFetching}>刷新</Button>
                <Button icon="list" onClick={() => navigate('/train')}>训练队列</Button>
                <Button variant="primary" icon="plus" onClick={() => void start()} disabled={!connected || !dataset?.built || starting || uploading}>
                  {starting ? '加入中…' : strategy === 'test' ? '加入测试队列' : '加入正式队列'}
                </Button>
              </>
            }
          />
        }
      >
        <div className={styles.page}>
          <div className={styles.pageHeader}>
            <div>
              <span className={styles.kicker}>MODAL FIZGIG / TRAINING</span>
              <h1>训练</h1>
              <p>把已经审核、打标、组装好的数据集交给 Modal 上的 Fizgig。训练是可选阶段；连接和费用都由你控制。</p>
            </div>
            <div className={styles.headerStatus}>
              <Badge tone={connected ? 'accent' : 'warn'} dot>{connected ? 'Fizgig 在线' : '未连接'}</Badge>
              {fizgig?.stats?.device_name && <span className={styles.device}>{fizgig.stats.device_name}</span>}
            </div>
          </div>

          {!connected ? (
            <div className={styles.connectEmpty}>
              <EmptyState
                icon="server"
                title="连接 Modal Fizgig"
                action={<Button variant="accent" icon="server" onClick={() => setConnectOpen(true)}>打开连接设置</Button>}
              >
                填写 Fizgig 的 Modal Web URL 和 Modal 代理令牌。Modal 代理会完成 header 身份验证，Fizgig 没有单独的登录密码；连接只保存在本机，不会上传数据集，直到你加入训练队列。
              </EmptyState>
              <div className={styles.helpGrid}>
                <div><span>01</span><strong>部署 modal-fizgig</strong><p>已有部署可直接填 URL；模型和训练输出都在 Modal Volume。</p></div>
                <div><span>02</span><strong>生成代理令牌</strong><p><code>modal workspace proxy-tokens create --name lora-studio</code></p></div>
                <div><span>03</span><strong>加入训练队列</strong><p>默认先低分辨率测试，看样例确认后再排正式高分辨率训练。</p></div>
              </div>
            </div>
          ) : (
            <div className={styles.workspace}>
              <div className={styles.runPanel}>
                <div className={styles.runHead}>
                  <div>
                    <span className={styles.kicker}>FIZGIG CURRENT RUN · GLOBAL</span>
                    <h2>{run?.lora || loraName || name}</h2>
                  </div>
                  <Badge tone={running ? 'accent' : run?.state === 'failed' ? 'danger' : 'default'} dot>
                    {running ? '运行中' : run?.state || 'idle'}
                  </Badge>
                </div>
                <div className={styles.runMetrics}>
                  <Metric label="Epoch" value={run?.progress?.epoch != null ? `${run.progress.epoch}/${run.progress.total_epochs ?? epochs}` : '—'} />
                  <Metric label="Step" value={run?.progress?.step != null ? `${run.progress.step}/${run.progress.total_steps ?? '—'}` : '—'} />
                  <Metric label="Loss" value={run?.progress?.loss || '—'} />
                  <Metric label="ETA" value={run?.progress?.eta || '—'} />
                </div>
                <Progress value={progress} />
                {run?.progress?.speed && <span className={styles.runNote}>{run.progress.speed} · {run.progress.note || 'Fizgig 正在训练'}</span>}
                {!running && run?.state === 'completed' && <p className={styles.successLine}>训练完成，输出已出现在下方。</p>}
                {!running && run?.state === 'failed' && <p className={styles.dangerLine}>{run.error || '训练失败，请查看 Fizgig 日志。'}</p>}
              </div>

              <div className={styles.consolePanel}>
                <div className={styles.consoleHead}><span>运行日志</span><span>{logs.length ? `${logs.length} 行` : '等待训练'}</span></div>
                <div className={styles.consoleLines}>
                  {logs.length ? logs.map((line, index) => <div key={`${index}-${line}`}>{line}</div>) : <span>{running ? '正在读取 Fizgig 日志…' : '开始训练后这里会出现 Fizgig 的缓存、训练和预览日志。'}</span>}
                </div>
              </div>

              <div className={styles.readyPanel}>
                <div className={styles.sectionHead}><span className={styles.label}>开始前检查</span><Badge tone={dataset?.built && captioned === items.length ? 'accent' : 'warn'} dot>{dataset?.built && captioned === items.length ? '可训练' : '需补齐'}</Badge></div>
                <div className={styles.checkList}>
                  <Check ok={Boolean(dataset?.built)} label="数据集已组装" detail="jpg + txt 成对文件" />
                  <Check ok={items.length > 0 && captioned === items.length} label="caption 全覆盖" detail={`${captioned}/${items.length} 已打标`} />
                  <Check ok={Boolean(remoteDataset)} label="已上传到 Fizgig" detail={remoteDataset?.path || '开始时会自动上传'} />
                  <Check ok={Boolean(familyKey)} label="训练系列已选择" detail={family?.gui_label || family?.display_name || familyKey || '—'} />
                </div>
                {(!dataset?.built || captioned < items.length) && (
                  <p className={styles.hint}>先在「组装与导出」或「打标」补齐；训练页不会绕过这些门禁。</p>
                )}
              </div>

              <div className={styles.outputsPanel}>
                <div className={styles.sectionHead}><span className={styles.label}>训练输出</span><span className={styles.hint}>{fizgig?.outputs?.folders?.[0] || '/mnt/fizgig/output_loras'}</span></div>
                {outputs.length ? outputs.map((output) => (
                  <div key={`${output.folder}/${output.name}`} className={styles.outputRun}>
                    <div><strong>{output.name}</strong><span>{output.files.length} 个文件 · {output.samples ?? 0} 张预览</span></div>
                    <div className={styles.outputFiles}>
                      {output.files.slice(0, 4).map((file) => (
                        <a key={file.path} href={source.fizgigDownloadUrl(file.path)} download={file.name}>
                          <Icon name="download" size={12} />{file.name} <small>{formatBytes(file.size)}</small>
                        </a>
                      ))}
                    </div>
                  </div>
                )) : <p className={styles.hint}>还没有输出。训练完成或 Fizgig 保存第一个 epoch 后会出现在这里。</p>}
              </div>
            </div>
          )}
        </div>
      </ProjectWorkspace>

      <FizgigConnectionModal
        open={connectOpen}
        initial={fizgig}
        onClose={() => setConnectOpen(false)}
        onSave={saveConnection}
      />

    </>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return <div className={styles.metric}><span>{label}</span><strong>{value}</strong></div>;
}

function Check({ ok, label, detail }: { ok: boolean; label: string; detail: string }) {
  return (
    <div className={styles.check}>
      <span className={ok ? styles.checkOk : styles.checkWait}>{ok ? <Icon name="check" size={11} /> : '·'}</span>
      <div><strong>{label}</strong><small>{detail}</small></div>
    </div>
  );
}
