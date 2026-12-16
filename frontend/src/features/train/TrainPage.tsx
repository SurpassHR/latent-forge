import { useEffect, useMemo, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { useDataset, useFizgig, useModalRuntime } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { openWorkspaceSettings } from '../../app/workspaceSettings';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { Badge, Button, Field, Input, MetricGrid, Page, PageHeader, Progress, Select, Textarea } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import { Icon } from '@xmsthc/studio-ui';
import { useToast } from '@xmsthc/studio-ui';
import { TRAIN_MEGAPIXELS, formatBytes, megapixelLabel, trainingFamilyOptions } from '../../lib/training';
import type { FizgigRun, TrainingStrategy } from '../../api/types';
import { SamplePromptEditor } from './SamplePromptEditor';
import { appendPrompts, parsePrompts } from './samplePromptText';
import styles from './TrainPage.module.css';

function isRunning(run?: FizgigRun | null) {
  return Boolean(run && (run.running || ['starting', 'running'].includes(run.state)));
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
  // Only stream while something is actually training: a 4s poll against a
  // Modal container with nothing to do keeps it warm (and billed) forever.
  const [streaming, setStreaming] = useState(false);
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
  const pairCount = i2i?.pairs.length ?? 0;
  const endCaptioned = i2i?.sides.end.captioned ?? 0;
  const captionDone = isI2i ? (pairCount > 0 && endCaptioned >= pairCount) : (items.length > 0 && captioned === items.length);
  const dataReady = Boolean(dataset?.built);
  const datasetStale = Boolean(dataset?.needs_rebuild || (dataset?.pending_sync?.count ?? 0) > 0);
  const trainingWarnings = [
    !dataset?.built ? '数据集尚未组装，需先组装成对图片与 caption。' : '',
    !captionDone ? 'Caption 尚未全覆盖；仍可继续训练，但未打标图片的文本可能为空。' : '',
    datasetStale ? '图像已变更/待同步；训练会使用当前已组装副本，建议先重建或增量并入。' : '',
  ].filter(Boolean);
  const allFamilies = fizgig?.schema?.families ?? [];
  const mossConfigured = allFamilies.some((entry) => entry.key === 'moss_image');
  const mossEditBlocked = isI2i && mossConfigured && !families.some((entry) => entry.key === 'moss_image');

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
    const state = String(fizgig?.run?.state || '');
    if (['starting', 'running', 'paused'].includes(state)) setStreaming(true);
  }, [fizgig?.run?.state]);

  useEffect(() => {
    if (!connected) {
      setLiveRun(undefined);
      setStreaming(false);
      return;
    }
    if (!streaming) return;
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
        const next = String(result.run?.state || '');
        if (!['starting', 'running', 'paused'].includes(next)) setStreaming(false);
      } catch {
        // The status query owns connection errors; the log stream is best-effort.
      }
    };
    void tick();
    const timer = window.setInterval(tick, 4_000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [connected, source, streaming]);

  const refresh = async () => {
    await Promise.all([
      client.invalidateQueries({ queryKey: queryKeys.fizgig }),
      client.invalidateQueries({ queryKey: queryKeys.modalRuntime }),
      client.invalidateQueries({ queryKey: queryKeys.datasets }),
    ]);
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
        trigger: dataset?.scheme === 'style' ? '' : (dataset?.trigger || loraName || name),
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

  const inspector = (
    <div className={styles.inspector}>
      <section className={styles.section}>
        <span className={styles.label}>训练控制台</span>
        <p className={styles.hint}>训练参数、运行环境和本地数据集都已移到左侧主区域，侧栏只保留入口。</p>
        <p className={styles.hint}>{connected ? 'Fizgig 已连接；训练配置在左侧「训练配置」。' : 'Fizgig 未连接；在左侧连接后端。'}</p>
        <Button size="sm" icon="list" onClick={() => navigate('/train')}>打开训练队列</Button>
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
            center={<span>{running ? `训练中 · ${run?.progress?.epoch ?? 0}/${run?.progress?.total_epochs ?? epochs} epoch` : paused ? 'Fizgig 已暂停' : connected ? 'Fizgig 已连接' : fizgig?.detail || '等待连接 Fizgig'}</span>}
            progress={progress}
            actions={
              <>
                <Button icon="refresh" onClick={refresh} disabled={fizgigQuery.isFetching}>刷新</Button>
                <Button icon="list" onClick={() => navigate('/train')}>训练队列</Button>
                <Button variant="primary" icon="plus" onClick={() => void start()} disabled={!(connected || runtime?.configured) || !dataReady || starting || uploading}>
                  {starting ? '加入中…' : strategy === 'test' ? '加入测试队列' : '加入正式队列'}
                </Button>
              </>
            }
          />
        }
      >
        <Page>
          <PageHeader
            kicker="FIZGIG / TRAINING"
            title="训练"
            description="把已经审核、打标、组装好的数据集交给 Fizgig 后端。Modal 只是可选的启动方式；连接和费用都由你控制。"
            actions={
              <div className={styles.headerStatus}>
              <Badge tone={connected ? 'accent' : runtime?.phase === 'error' ? 'danger' : 'warn'} dot>
                {connected ? 'Fizgig 在线' : runtime?.phase === 'ready' ? 'Fizgig 唤醒中' : 'Fizgig 未连接'}
              </Badge>
              {fizgig?.stats?.device_name && <span className={styles.device}>{fizgig.stats.device_name}</span>}
              </div>
            }
          />

          {!connected ? (
            <div className={styles.connectEmpty}>
              <section className={styles.backendPrompt}>
                <div>
                  <strong>Fizgig 未连接</strong>
                  <span>Fizgig 连接在「工作台设置 → Fizgig 训练」，Modal 启动在「Modal 启动」；启停在「后端控制」。</span>
                </div>
                <Button variant="accent" icon="server" onClick={() => openWorkspaceSettings('fizgig')}>打开 Fizgig 设置</Button>
              </section>
              <div className={styles.helpGrid}>
                <div><span>01</span><strong>连接已有 Fizgig</strong><p>在「工作台设置 → Fizgig 训练」填 Web URL 和代理令牌。</p></div>
                <div><span>02</span><strong>或用 Modal 启动</strong><p>Modal 配置在「Modal 启动」；Agent 也可以按需唤醒。</p></div>
                <div><span>03</span><strong>去后端控制启停</strong><p>Fizgig 进程或 Modal 的启动/停止都在「后端控制」页。</p></div>
              </div>
            </div>
          ) : (
            <div className={styles.workspace}>
              <section className={styles.setupPanel}>
                <div className={styles.setupHead}>
                  <div>
                    <strong>训练配置</strong>
                    <span>在这里选系列和参数，然后直接开始；完整参数在步骤设置里。</span>
                  </div>
                  <Badge tone={connected ? 'accent' : 'warn'} dot>{connected ? 'Fizgig 在线' : 'Fizgig 未连接'}</Badge>
                </div>
                <div className={styles.setupGrid}>
                  <Field label="训练策略" hint="先测试，看样例后再正式">
                    <Select value={strategy} onChange={(event) => setStrategy(event.target.value as TrainingStrategy)}>
                      <option value="test">先测试（0.25 MP / 2 epochs）</option>
                      <option value="formal">直接正式训练</option>
                    </Select>
                  </Field>
                  <Field label="训练系列" hint={familyChoices[0]?.pendingSchema ? '启动 Fizgig 后加载完整列表；当前使用默认系列' : undefined}>
                    <Select
                      value={selectedFamily}
                      disabled={familyChoices[0]?.pendingSchema}
                      onChange={(event) => { setFamilyKey(event.target.value); setPreset(''); }}
                    >
                      {mossEditBlocked && <option value="moss_image" disabled>MOSS-Image（不支持 Edit/I2I）</option>}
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
                  <Field label="正式 Epochs">
                    <Input type="number" min={1} max={100} value={epochs} onChange={(event) => setEpochs(Math.max(1, Number(event.target.value) || 1))} />
                  </Field>
                  <Field label="正式 MP">
                    <Select value={megapixels} onChange={(event) => setMegapixels(event.target.value)}>
                      {TRAIN_MEGAPIXELS.map((value) => <option key={value} value={value}>{megapixelLabel(value)}</option>)}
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
                  <section className={styles.advancedPanel}>
                    <span className={styles.label}>样本提示词（可选）</span>
                    <SamplePromptEditor
                      value={samplePromptText}
                      onChange={updatePromptText}
                      onGenerate={generatePrompts}
                      generating={generatingPrompts}
                      error={promptError}
                      onOpenSettings={() => openWorkspaceSettings('providers')}
                      trigger={dataset?.scheme === 'style' ? '' : dataset?.trigger}
                    />
                  </section>
                )}
                <div className={styles.setupActions}>
                  <Button variant="primary" icon="play" onClick={() => void start()} disabled={!connected || !dataReady || starting || uploading}>
                    {starting ? '加入中…' : strategy === 'test' ? '开始：加入测试队列' : '开始：加入正式队列'}
                  </Button>
                  <span className={styles.setupHint}>
                    {dataReady
                      ? (trainingWarnings.length
                        ? '仍可继续训练；图像/Caption 有变更提醒，建议先处理下游重建或打标。'
                        : '数据集已就绪；开始后会先上传到 Fizgig。')
                      : '先完成组装；图像与打标变更会显示提醒，但不会阻止查看或继续操作。'}
                  </span>
                </div>
              </section>

              {mossEditBlocked && (
                <section className={styles.warningBanner}>
                  <strong>当前是 I2I 数据集，但 MOSS-Image 不支持 Edit LoRA</strong>
                  <span>
                    Fizgig 的 MOSS 系列没有 edit_training，所以训练系列里 MOSS 只显示为禁用项，当前自动落到了其它 Edit 系列。
                    要用已配置的 MOSS Base/SFT：请用 end 图建一个 T2I 风格 LoRA，推理时再用 img2img；
                    要训练真正的 I2I Edit LoRA，需要下载 Flux 2 Klein / Flux 3 / Qwen Image 等支持 Edit 的底模。
                    当前选中的 Edit 系列如果还没下载底模，开始会失败；请先在 Fizgig Preferences 下载。
                  </span>
                </section>
              )}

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
                <div className={styles.sectionHead}><span className={styles.label}>开始前检查</span><Badge tone={dataReady && !trainingWarnings.length ? 'accent' : 'warn'} dot>{dataReady ? (trainingWarnings.length ? '有提醒' : '可训练') : '需补齐'}</Badge></div>
                <div className={styles.checkList}>
                  <Check ok={Boolean(dataset?.built)} label="数据集已组装" detail="jpg + txt 成对文件" />
                  <Check ok={captionDone} label="caption 全覆盖" detail={isI2i ? `${endCaptioned}/${pairCount} end 已打标` : `${captioned}/${items.length} 已打标`} />
                  <Check ok={Boolean(remoteDataset)} label="已上传到 Fizgig" detail={remoteDataset?.path || '开始时会自动上传'} />
                  <Check
                    ok={Boolean(selectedFamily)}
                    label="训练系列已选择"
                    detail={familyChoices.find((entry) => entry.value === selectedFamily)?.label || selectedFamily}
                  />
                </div>
                {!dataReady && (
                  <p className={styles.hint}>先在「组装与导出」或「打标」补齐；图像变更后训练页只显示提醒，不阻止查看已有内容。</p>
                )}
                {dataReady && trainingWarnings.length > 0 && (
                  <p className={styles.hint}>{trainingWarnings.join(' ')}</p>
                )}
              </div>

              <div className={styles.datasetPanel}>
                <div className={styles.sectionHead}><span className={styles.label}>本地数据集</span><span className={styles.hint}>{name}</span></div>
                <MetricGrid
                  columns={2}
                  items={[
                    { label: isI2i ? '配对数' : '图片', value: isI2i ? pairCount : items.length },
                    { label: '已打标', value: isI2i ? endCaptioned : captioned, tone: captionDone ? 'accent' : 'warn' },
                    { label: '远端', value: remoteDataset ? '已上传' : '未上传' },
                    { label: '组装', value: dataset?.built ? '完成' : '未完成' },
                  ]}
                />
                <Button size="sm" icon="upload" onClick={() => void upload()} disabled={!connected || !dataset?.built || uploading}>
                  {uploading ? '上传中…' : '只上传，不训练'}
                </Button>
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
