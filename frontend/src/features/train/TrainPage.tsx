import { useEffect, useMemo, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { useDataset, useFizgig, useModalRuntime } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { Badge, Button, EmptyState, Field, Input, MetricGrid, Page, PageHeader, Progress, Select, Textarea } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import { ModalRuntimeCard } from '../../components/ModalRuntimeCard';
import { ModalRuntimeModal } from '../../components/ModalRuntimeModal';
import { ConfirmDialog } from '@xmsthc/studio-ui';
import { Icon } from '@xmsthc/studio-ui';
import { useToast } from '@xmsthc/studio-ui';
import { trainingFamilyOptions } from '../../lib/training';
import type { FizgigRun, ModalRuntimeInput, TrainingStrategy } from '../../api/types';
import { SamplePromptEditor } from './SamplePromptEditor';
import { appendPrompts, parsePrompts } from './samplePromptText';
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
  const runtimeQuery = useModalRuntime();
  const { pushToast } = useToast();
  const dataset = datasetQuery.data;
  const isI2i = dataset?.type === 'i2i';
  const fizgig = fizgigQuery.data;
  const runtime = runtimeQuery.data;
  const connected = Boolean(fizgig?.connected);
  const lastRuntimePhase = useRef(runtime?.phase);
  const [liveRun, setLiveRun] = useState<FizgigRun | undefined>(undefined);
  const run = liveRun ?? fizgig?.run;
  const running = isRunning(run);
  const paused = run?.state === 'paused';
  const items = dataset?.items ?? [];
  const captioned = items.filter((item) => item.captioned).length;
  const i2i = dataset?.i2i;

  const families = useMemo(
    () => (fizgig?.schema?.families ?? []).filter((family) => !family.is_refmod
      && (!isI2i || family.edit_training)),
    [fizgig?.schema?.families, isI2i],
  );
  const familyChoices = useMemo(
    () => trainingFamilyOptions(families, fizgig?.family || 'krea2'),
    [families, fizgig?.family],
  );
  const [familyKey, setFamilyKey] = useState('');
  const [preset, setPreset] = useState('');
  const [loraName, setLoraName] = useState('');
  const [epochs, setEpochs] = useState(12);
  const [megapixels, setMegapixels] = useState('1.0');
  const [samplePromptText, setSamplePromptText] = useState('');
  const [editInstruction, setEditInstruction] = useState('');
  const [generatingPrompts, setGeneratingPrompts] = useState(false);
  const [promptError, setPromptError] = useState('');
  const [strategy, setStrategy] = useState<TrainingStrategy>('test');
  const [connectOpen, setConnectOpen] = useState(false);
  const [stopRuntimeOpen, setStopRuntimeOpen] = useState(false);
  const [runtimeBusy, setRuntimeBusy] = useState(false);
  const [starting, setStarting] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [logs, setLogs] = useState<string[]>([]);
  const since = useRef(0);

  useEffect(() => {
    if (!fizgig) return;
    setFamilyKey((current) => {
      const wanted = current || fizgig.family || families[0]?.key || 'krea2';
      return families.some((entry) => entry.key === wanted)
        ? wanted
        : (families[0]?.key || wanted);
    });
    setPreset((current) => current || fizgig.preset || '');
    setLoraName((current) => current || name);
    setEpochs((current) => current || fizgig.epochs || 12);
    // The saved Fizgig value is the formal-run target; test runs always use
    // the queue's low-resolution defaults (0.25 MP / 2 epochs).
    setMegapixels((current) => current || '1.0');
    setSamplePromptText((current) => current || (
      fizgig.sample_prompts?.length ? fizgig.sample_prompts.join('\n') : fizgig.sample_prompt || ''
    ));
    setEditInstruction((current) => current || dataset?.edit_instruction || '');
  }, [families, fizgig, name, dataset?.edit_instruction]);

  const family = families.find((entry) => entry.key === familyKey) ?? families[0];
  const selectedFamily = familyKey || familyChoices[0]?.value || 'krea2';
  const presets = family?.presets ?? [];

  useEffect(() => {
    if (!family) return;
    if (!presets.some((entry) => entry.name === preset)) {
      const preferred = isI2i
        ? presets.find((entry) => /edit/i.test(entry.name))?.name
        : '';
      setPreset(preferred || presets[0]?.name || '');
    }
  }, [family, preset, presets, isI2i]);

  useEffect(() => {
    if (!runtime?.phase) return;
    if (lastRuntimePhase.current !== runtime.phase
        && ['ready', 'stopped', 'error', 'unconfigured'].includes(runtime.phase)) {
      void client.invalidateQueries({ queryKey: queryKeys.fizgig });
    }
    lastRuntimePhase.current = runtime.phase;
  }, [client, runtime?.phase]);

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
      client.invalidateQueries({ queryKey: queryKeys.modalRuntime }),
      client.invalidateQueries({ queryKey: queryKeys.datasets }),
    ]);
  };

  const saveRuntime = async (input: ModalRuntimeInput) => {
    const state = await source.saveModalRuntime(input);
    client.setQueryData(queryKeys.modalRuntime, state);
    await client.invalidateQueries({ queryKey: queryKeys.fizgig });
    pushToast({
      message: state.configured ? 'Modal 启动配置已保存' : '配置已保存，但启动路径尚未通过检查',
      tone: state.configured ? 'success' : 'danger',
    });
    return state;
  };

  const startRuntime = async () => {
    setRuntimeBusy(true);
    try {
      const state = await source.startModalRuntime();
      client.setQueryData(queryKeys.modalRuntime, state);
      pushToast({ message: 'Modal 部署已开始；Fizgig 就绪后即可加入训练', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法启动 Modal', tone: 'danger' });
    } finally {
      setRuntimeBusy(false);
    }
  };

  const stopRuntime = async () => {
    setStopRuntimeOpen(false);
    setRuntimeBusy(true);
    try {
      const state = await source.stopModalRuntime();
      client.setQueryData(queryKeys.modalRuntime, state);
      pushToast({ message: '已停止 Modal，GPU 资源正在释放', tone: 'success' });
      await refresh();
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '停止 Modal 失败', tone: 'danger' });
    } finally {
      setRuntimeBusy(false);
    }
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

  const generatePrompts = async () => {
    setGeneratingPrompts(true);
    setPromptError('');
    try {
      const result = await source.generateSamplePrompts({
        dataset: name,
        count: 4,
        trigger: dataset?.trigger || loraName || name,
        mode: strategy,
      });
      setSamplePromptText((current) => appendPrompts(current, result.prompts));
      pushToast({ message: `AI 已生成 ${result.prompts.length} 条采样 prompt`, tone: 'success' });
    } catch (error) {
      const message = error instanceof Error ? error.message : 'AI 生成采样 prompt 失败';
      setPromptError(message);
      pushToast({ message, tone: 'danger' });
    } finally {
      setGeneratingPrompts(false);
    }
  };

  const updatePromptText = (value: string) => {
    setSamplePromptText(value);
    if (promptError) setPromptError('');
  };

  const start = async () => {
    if (!selectedFamily) {
      pushToast({ message: '先选择一个 Fizgig 训练系列', tone: 'danger' });
      return;
    }
    setStarting(true);
    try {
      const prompts = parsePrompts(samplePromptText);
      await source.enqueueTraining({
        name, strategy, family: selectedFamily, lora_name: loraName || name,
        epochs, megapixels, preset,
        sample_prompt: prompts.join('\n'), sample_prompts: prompts,
        formal_epochs: epochs, formal_megapixels: megapixels,
        train_mode: isI2i ? 'i2i' : 't2i',
        edit_instruction: isI2i ? editInstruction.trim() : '',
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
  const progress = running
    ? Math.min(1, Math.max(0, (run?.progress?.percent ?? 0) / 100))
    : (isI2i
      ? (i2i?.pairs.length ? Math.min(1, i2i.sides.end.captioned / i2i.pairs.length) : 0)
      : (items.length ? captioned / items.length : 0));
  const outputs = (fizgig?.outputs?.runs ?? []).slice(0, 6);
  const runtimeStarting = Boolean(runtime?.phase && ['preparing', 'deploying', 'starting_fizgig', 'stopping'].includes(runtime.phase));

  const inspector = (
    <div className={styles.inspector}>
      <section className={styles.section}>
        <ModalRuntimeCard
          status={runtime}
          busy={runtimeBusy}
          onConfigure={() => setConnectOpen(true)}
          onStart={() => void startRuntime()}
          onStop={() => setStopRuntimeOpen(true)}
        />
      </section>

      <section className={styles.section}>
        <span className={styles.label}>训练参数</span>
        <Field label="训练策略" hint="默认先低分辨率测试，看样例后再排正式训练">
          <Select value={strategy} onChange={(event) => setStrategy(event.target.value as TrainingStrategy)}>
            <option value="test">先测试（0.25 MP / 2 epochs）→ 确认后正式</option>
            <option value="formal">直接正式训练（高分辨率）</option>
          </Select>
        </Field>
        <Field label="训练系列" hint={familyChoices[0]?.pendingSchema ? '启动 Fizgig 后加载完整列表；当前使用默认系列' : undefined}>
          <Select
            value={selectedFamily}
            disabled={familyChoices[0]?.pendingSchema}
            onChange={(event) => { setFamilyKey(event.target.value); setPreset(''); }}
          >
            {familyChoices.map((entry) => <option key={entry.value} value={entry.value}>{entry.label}</option>)}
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
          <Input value={loraName} onChange={(event) => setLoraName(event.target.value)} placeholder={name} />
        </Field>
        <div className={styles.pair}>
          <Field label="正式 Epochs">
            <Input type="number" min={1} max={100} value={epochs} onChange={(event) => setEpochs(Math.max(1, Number(event.target.value) || 1))} />
          </Field>
          <Field label="正式 MP">
            <Select value={megapixels} onChange={(event) => setMegapixels(event.target.value)}>
              {['0.25', '0.37', '0.5', '0.75', '1.0'].map((value) => <option key={value} value={value}>{value}</option>)}
            </Select>
          </Field>
        </div>
        {isI2i ? (
          <Field label="Edit 指令" hint="只用于 Fizgig Edit 预览，不写入 caption；留空时用第一张 end caption">
            <Textarea
              value={editInstruction}
              onChange={(event) => setEditInstruction(event.target.value)}
              rows={3}
              placeholder="例如 turn this into a photorealistic photo"
            />
          </Field>
        ) : (
          <SamplePromptEditor
            value={samplePromptText}
            onChange={updatePromptText}
            onGenerate={generatePrompts}
            generating={generatingPrompts}
            error={promptError}
            onOpenSettings={() => navigate('/settings')}
            trigger={dataset?.trigger}
          />
        )}
        <p className={styles.hint}>{strategy === 'test'
          ? '测试阶段固定 2 epochs / 0.25 MP；通过后队列会按上面的正式参数安排高分辨率训练。'
          : '直接正式训练会按上面的 Epochs / MP 排队；开始训练会占用 Modal GPU 并按分钟计费。'}</p>
      </section>

      <section className={styles.section}>
        <span className={styles.label}>本地数据集</span>
        <MetricGrid
          columns={2}
          items={[
            { label: isI2i ? '配对数' : '图片', value: isI2i ? (i2i?.pairs.length ?? 0) : items.length },
            { label: '已打标', value: isI2i ? (i2i?.sides.end.captioned ?? 0) : captioned, tone: (isI2i ? (i2i?.sides.end.captioned ?? 0) === (i2i?.pairs.length ?? 0) : captioned === items.length) ? 'accent' : 'warn' },
            { label: '远端', value: remoteDataset ? '已上传' : '未上传' },
            { label: '组装', value: dataset?.built ? '完成' : '未完成' },
          ]}
        />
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
            center={<span>{running ? `训练中 · ${run?.progress?.epoch ?? 0}/${run?.progress?.total_epochs ?? epochs} epoch` : paused ? 'Fizgig 已暂停' : connected ? 'Fizgig 已连接' : runtime?.detail || '等待启动 Modal'}</span>}
            progress={progress}
            actions={
              <>
                <Button icon="refresh" onClick={refresh} disabled={fizgigQuery.isFetching}>刷新</Button>
                <Button icon="list" onClick={() => navigate('/train')}>训练队列</Button>
                <Button variant="primary" icon="plus" onClick={() => void start()} disabled={!(connected || runtime?.configured) || !dataset?.built || starting || uploading}>
                  {starting ? '加入中…' : strategy === 'test' ? '加入测试队列' : '加入正式队列'}
                </Button>
              </>
            }
          />
        }
      >
        <Page>
          <PageHeader
            kicker="MODAL FIZGIG / TRAINING"
            title="训练"
            description="把已经审核、打标、组装好的数据集交给 Modal 上的 Fizgig。训练是可选阶段；连接和费用都由你控制。"
            actions={
              <div className={styles.headerStatus}>
              <Badge tone={connected ? 'accent' : runtime?.phase === 'error' ? 'danger' : 'warn'} dot>
                {connected ? 'Fizgig 在线' : runtime?.phase === 'ready' ? 'Fizgig 唤醒中' : 'Modal 未就绪'}
              </Badge>
              {fizgig?.stats?.device_name && <span className={styles.device}>{fizgig.stats.device_name}</span>}
              </div>
            }
          />

          {!connected ? (
            <div className={styles.connectEmpty}>
              <EmptyState
                icon="server"
                title={runtime?.phase === 'ready' ? 'Fizgig 正在唤醒' : runtime?.configured ? '启动 Modal 与 Fizgig' : '配置 Modal 启动方式'}
                action={runtime?.phase === 'ready' ? (
                  <Button icon="refresh" onClick={() => void refresh()}>刷新 Fizgig 状态</Button>
                ) : runtime?.configured ? (
                  <Button variant="accent" icon="play" onClick={() => void startRuntime()} disabled={runtimeBusy || runtimeStarting}>
                    {runtimeStarting ? '正在启动…' : '一键启动 Modal + Fizgig'}
                  </Button>
                ) : (
                  <Button variant="accent" icon="settings" onClick={() => setConnectOpen(true)}>打开启动配置</Button>
                )}
              >
                在启动配置里指定本机的 modal-fizgig 目录、Modal CLI 和 GPU。Studio 会部署 Modal、创建或复用代理令牌，并主动唤醒 Fizgig；训练排空后可以自动停止应用释放 GPU。
              </EmptyState>
              <div className={styles.helpGrid}>
                <div><span>01</span><strong>配置 Modal 启动</strong><p>选择 modal-fizgig 项目、CLI、profile 和 GPU；不启动就不会产生 GPU 费用。</p></div>
                <div><span>02</span><strong>启动并唤醒</strong><p>Studio 执行 deploy，自动生成缺失的代理令牌，再请求 Fizgig 直到 schema 就绪。</p></div>
                <div><span>03</span><strong>训练后释放</strong><p>默认先测试再正式；队列无运行中或待确认任务后自动 <code>modal app stop</code>。</p></div>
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
                  <Check
                    ok={Boolean(selectedFamily)}
                    label="训练系列已选择"
                    detail={familyChoices.find((entry) => entry.value === selectedFamily)?.label || selectedFamily}
                  />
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
        </Page>
      </ProjectWorkspace>

      <ModalRuntimeModal
        open={connectOpen}
        initial={runtime}
        onClose={() => setConnectOpen(false)}
        onSave={saveRuntime}
      />

      <ConfirmDialog
        open={stopRuntimeOpen}
        title="停止 Modal 并释放 GPU？"
        message={running
          ? '当前还有 Fizgig 训练；停止 Modal 会中断训练，已提交到 Volume 的 epoch 会保留。'
          : 'Fizgig 和 Modal GPU 容器会退出，模型、数据集和训练产物保留在 Volume。需要时可重新启动。'}
        confirmLabel="停止并释放"
        dangerous
        onClose={() => setStopRuntimeOpen(false)}
        onConfirm={() => void stopRuntime()}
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
