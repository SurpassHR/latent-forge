import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { useJobs, useJobStream } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { queryKeys } from '../../app/query';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { Button, Checkbox, Field, InspectorSection, Page, PageHeader, Progress, Select, Textarea, useToast } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import type { DatasetDetail, I2iInstructionReport, I2iPair, JobEvent } from '../../api/types';
import { Thumbnail } from '../../components/Thumbnail';
import styles from './I2iStages.module.css';

type SideChoice = 'both' | 'start' | 'end';
type CaptionMode = 'long' | 'casual' | 'booru' | 'sd' | 'instruction';
type PairFilter = 'all' | 'uncaptioned' | 'instruction';
type ManualDraft = { start: string; end: string; instruction: string };

function draftOf(pair: I2iPair): ManualDraft {
  return {
    start: pair.start_caption ?? '',
    end: pair.end_caption ?? '',
    instruction: pair.instruction ?? '',
  };
}

function i2iImageUrl(name: string, side: 'start' | 'end', file: string, finalized: boolean): string {
  const datasetPath = `/data/raw/${encodeURIComponent(name)}`;
  const sidePath = `${side}/${encodeURIComponent(file)}`;
  return finalized ? `${datasetPath}/${sidePath}` : `${datasetPath}/_i2i/inbox/${sidePath}`;
}

export function I2iCaptionPanel({ name, dataset }: { name: string; dataset: DatasetDetail }) {
  const source = useStudioSource();
  const client = useQueryClient();
  const jobsQuery = useJobs();
  const { pushToast } = useToast();
  const state = dataset.i2i;
  const finalized = Boolean(state?.finalized);
  const [side, setSide] = useState<SideChoice>('both');
  const [mode, setMode] = useState<CaptionMode>((state?.caption_mode as CaptionMode) || 'long');
  const [force, setForce] = useState(false);
  const [analyze, setAnalyze] = useState(true);
  const [dryRun, setDryRun] = useState(true);
  const [skipDegenerate, setSkipDegenerate] = useState(true);
  const [templateText, setTemplateText] = useState('');
  const [pairFilter, setPairFilter] = useState<PairFilter>('all');
  const [instructionReport, setInstructionReport] = useState<I2iInstructionReport | null>(null);
  const [selectedPairId, setSelectedPairId] = useState<string | null>(null);
  const [manualDraft, setManualDraft] = useState<ManualDraft>({ start: '', end: '', instruction: '' });
  const [manualSaved, setManualSaved] = useState<ManualDraft>({ start: '', end: '', instruction: '' });
  const [manualState, setManualState] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [runId, setRunId] = useState<string | null>(null);
  const [progress, setProgress] = useState(0);
  const [logs, setLogs] = useState<string[]>([]);
  const [starting, setStarting] = useState(false);
  const logRef = useRef<HTMLPreElement>(null);
  const skipManualSync = useRef(false);
  const activeJob = jobsQuery.data?.find((job) => job.name === name
    && job.kind === 'i2i_caption' && ['queued', 'running'].includes(job.status));
  const currentRunId = runId || activeJob?.id || null;
  const pairs = state?.pairs.length ?? 0;
  const filteredPairs = (state?.pairs ?? []).filter((pair) => {
    if (pairFilter === 'uncaptioned') {
      return !pair.start_captioned || !pair.end_captioned;
    }
    if (pairFilter === 'instruction') return Boolean(pair.instruction);
    return true;
  });
  const selectedPair = state?.pairs.find((pair) => pair.id === selectedPairId) ?? null;
  const manualDirty = Boolean(selectedPair) && (
    manualDraft.start !== manualSaved.start
    || manualDraft.end !== manualSaved.end
    || manualDraft.instruction !== manualSaved.instruction
  );

  // Bulk captioning can refresh the selected pair while its editor is open.
  // Adopt that value only when the draft has no unsaved edits.
  useEffect(() => {
    if (skipManualSync.current) {
      skipManualSync.current = false;
      return;
    }
    if (!selectedPair || manualDirty) return;
    const next = draftOf(selectedPair);
    if (next.start === manualSaved.start
        && next.end === manualSaved.end
        && next.instruction === manualSaved.instruction) return;
    setManualDraft(next);
    setManualSaved(next);
    setManualState('idle');
  }, [selectedPair, manualDirty, manualSaved]);

  // Clicking a blank area drops the selection and closes the side editor.
  useEffect(() => {
    if (!selectedPairId) return;
    const clearOnBlank = (event: PointerEvent) => {
      const target = event.target;
      if (!(target instanceof Element)) return;
      if (target.closest('[data-i2i-pair], [data-i2i-editor], button, a, input, select, textarea, label, option, [role="button"]')) {
        return;
      }
      setSelectedPairId(null);
      setManualState('idle');
    };
    document.addEventListener('pointerdown', clearOnBlank);
    return () => document.removeEventListener('pointerdown', clearOnBlank);
  }, [selectedPairId]);
  const imageUrl = (side: 'start' | 'end', file: string) => i2iImageUrl(name, side, file, finalized);
  const instructionPairs = instructionReport?.pairs ?? [];
  const instructionOutcomes = new Map(instructionPairs.map((row) => [row.pair, row]));

  useEffect(() => {
    if (activeJob) {
      setRunId(activeJob.id);
      setProgress(activeJob.progress);
    }
  }, [activeJob?.id, activeJob?.progress]);

  useJobStream(currentRunId, (event: JobEvent) => {
    if (event.type === 'log' && event.message) setLogs((current) => [...current.slice(-120), event.message as string]);
    if (event.type === 'progress') setProgress(Number(event.progress ?? event.value ?? 0));
    if (event.type === 'caption_start' || event.type === 'caption_image' || event.type === 'caption_done') {
      const label = event.side === 'start' ? 'start' : event.side === 'end' ? 'end' : '';
      if (event.type === 'caption_image') setLogs((current) => [...current.slice(-120), `${label} ${event.done}/${event.total} ${String(event.file || '')}`]);
    }
    if (event.type === 'done') {
      setProgress(1);
      setRunId(null);
      setLogs((current) => [...current, String(event.message || 'i2i 打标完成')]);
      void client.invalidateQueries({ queryKey: queryKeys.dataset(name) });
      void client.invalidateQueries({ queryKey: queryKeys.datasets });
      void client.invalidateQueries({ queryKey: queryKeys.jobs });
    }
    if (event.type === 'error' && event.message) {
      setRunId(null);
      setLogs((current) => [...current, `错误：${event.message}`]);
      pushToast({ message: event.message as string, tone: 'danger' });
    }
  });

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [logs]);

  const start = async () => {
    if (!state?.finalized) {
      pushToast({ message: '先完成配对并写出 start/end', tone: 'danger' });
      return;
    }
    setStarting(true);
    try {
      const result = await source.startI2iCaption(name, {
        side, mode, force,
        ...(mode === 'instruction' ? {
          analyze,
          dry_run: dryRun,
          skip_degenerate: skipDegenerate,
          template_pool: templateText.split('\n').map((line) => line.trim()).filter(Boolean),
          keep_clause_prob: 0.6,
          seed: 42,
        } : {}),
      });
      if (mode === 'instruction') {
        const report = result as I2iInstructionReport;
        setInstructionReport(report);
        const reportPairs = report.pairs ?? [];
        const rejected = reportPairs.filter((row) => row.status === 'rejected').length;
        const outcomes = reportPairs
          .filter((row) => !['written', 'would_write'].includes(row.status))
          .map((row) => {
            const reason = row.rejection_reason || row.skip_reason || row.reason || '未写入';
            const requested = row.requested_instruction ? `（请求：${row.requested_instruction}）` : '';
            return `${row.status} #${row.pair}：${reason}${requested}`;
          });
        const lines = [
          `指令${report.dry_run ? '预览' : '写入'}：拟写 ${report.would_write}，已写 ${report.written}，拒绝 ${rejected}，跳过 ${report.skipped}。`,
          report.skipped_degenerate.length
            ? `退化 pair：${report.skipped_degenerate.join('、')}` : '',
          report.long_pairs.length
            ? `超尺寸：${report.long_pairs.map((row) => `${row.file} ${row.size}`).join('；')}` : '',
          ...outcomes,
          ...report.errors.map((row) => `错误 ${row.pair || row.file || ''}：${row.reason}`),
        ].filter(Boolean);
        setLogs(lines.length ? lines : ['指令模式完成。']);
        // Rejections leave the old on-disk instruction untouched. Refresh even
        // when nothing was written so the pair cards never keep showing a
        // stale value from a previous call.
        await Promise.all([
          client.invalidateQueries({ queryKey: queryKeys.dataset(name) }),
          client.invalidateQueries({ queryKey: queryKeys.datasets }),
        ]);
        pushToast({
          message: report.dry_run
            ? `指令预览完成：拟写 ${report.would_write} 对`
            : `指令写入完成：${report.written} 对${rejected ? `，拒绝 ${rejected} 对` : ''}`,
          tone: report.errors.length || rejected ? 'danger' : 'success',
        });
        return;
      }
      setRunId(result.job_id || null);
      setProgress(0);
      setLogs([`已启动 i2i 打标（${side}，${mode}）…`]);
      await client.invalidateQueries({ queryKey: queryKeys.jobs });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法启动打标', tone: 'danger' });
    } finally {
      setStarting(false);
    }
  };

  const selectPair = (pair: I2iPair) => {
    if (selectedPairId === pair.id) return;
    const draft = draftOf(pair);
    setSelectedPairId(pair.id);
    setManualDraft(draft);
    setManualSaved(draft);
    setManualState('idle');
  };

  const resetManual = () => {
    setManualDraft(manualSaved);
    setManualState('idle');
  };

  const saveManual = async () => {
    if (!selectedPair || !state?.finalized || !manualDirty || manualState === 'saving') return;
    setManualState('saving');
    try {
      const updated = await source.updateI2iPairCaption(name, selectedPair.id, {
        start_caption: manualDraft.start,
        end_caption: manualDraft.end,
        instruction: manualDraft.instruction,
      });
      const updatedPair = updated.i2i?.pairs.find((pair) => pair.id === selectedPair.id);
      const saved = updatedPair ? draftOf(updatedPair) : manualDraft;
      client.setQueryData(queryKeys.dataset(name), updated);
      skipManualSync.current = true;
      setManualDraft(saved);
      setManualSaved(saved);
      setManualState('saved');
      void client.invalidateQueries({ queryKey: queryKeys.datasets });
      pushToast({ message: `已保存 pair #${selectedPair.id} 的打标`, tone: 'success' });
    } catch (error) {
      setManualState('error');
      pushToast({ message: error instanceof Error ? error.message : '保存打标失败', tone: 'danger' });
    }
  };

  const editManual = (field: keyof ManualDraft, value: string) => {
    setManualDraft((current) => ({ ...current, [field]: value }));
    setManualState('idle');
  };

  const inspector = (
    <div className={styles.inspector}>
      <InspectorSection title={selectedPair ? `手动打标 · #${selectedPair.id}` : '手动打标'}>
        {selectedPair ? (
          <div className={styles.inspectorStack} data-i2i-editor="true">
            <div className={styles.manualPair}>
              <span title={selectedPair.start}>{selectedPair.start}</span>
              <b aria-hidden="true">→</b>
              <span title={selectedPair.end}>{selectedPair.end}</span>
            </div>
            <Field label="START caption">
              <Textarea
                rows={4}
                value={manualDraft.start}
                placeholder="原图侧内容描述（只存档）"
                onChange={(event) => editManual('start', event.target.value)}
              />
            </Field>
            <Field label="END caption" hint="会进入 data/dataset 的训练 caption。">
              <Textarea
                rows={4}
                value={manualDraft.end}
                placeholder="编辑侧内容描述"
                onChange={(event) => editManual('end', event.target.value)}
              />
            </Field>
            <Field label="编辑指令（两侧 .txt）" hint="同一 pair 写入 start/end 两侧；留空会删除两侧 .txt，改用 end caption。">
              <Textarea
                rows={3}
                value={manualDraft.instruction}
                placeholder="例如 Remove the mosaic and restore the hidden detail."
                onChange={(event) => editManual('instruction', event.target.value)}
              />
            </Field>
            <div className={styles.manualActions}>
              <Button
                size="sm"
                variant="primary"
                onClick={() => void saveManual()}
                disabled={!state?.finalized || !manualDirty || manualState === 'saving'}
              >
                {manualState === 'saving' ? '保存中…' : '保存这对'}
              </Button>
              <Button size="sm" onClick={resetManual} disabled={!manualDirty || manualState === 'saving'}>
                撤销
              </Button>
              {manualState === 'saved' && <span className={styles.manualState}>已保存</span>}
              {manualState === 'error' && <span className={styles.warnText}>保存失败</span>}
            </div>
            {dataset.built && (
              <p className={styles.text}>数据集已组装；重新组装后，这对的改动才会进入训练集。</p>
            )}
            {!state?.finalized && (
              <p className={styles.warnText}>先完成配对并写入 start/end，才能保存这对的手动打标。</p>
            )}
          </div>
        ) : (
          <p className={styles.text}>点选下方任意 pair 卡片，在这里手动修改它的 start/end caption 和编辑指令；点击空白区域收起编辑。</p>
        )}
      </InspectorSection>
      <InspectorSection title="打标范围">
        <div className={styles.inspectorStack}>
          <Field label="Side" hint={mode === 'instruction' ? '指令按 pair 写入，不区分 side。' : undefined}>
            <Select
              value={side}
              disabled={mode === 'instruction'}
              onChange={(event) => setSide(event.target.value as SideChoice)}
            >
              <option value="both">两侧都打标</option>
              <option value="start">仅 START</option>
              <option value="end">仅 END</option>
            </Select>
          </Field>
          <Field label="处理模式">
            <Select value={mode} onChange={(event) => setMode(event.target.value as CaptionMode)}>
              <option value="long">自然语言 · long</option>
              <option value="casual">口语 · casual</option>
              <option value="booru">Booru 标签</option>
              <option value="sd">SD Prompt</option>
              <option value="instruction">编辑指令 · instruction</option>
            </Select>
          </Field>
          {mode === 'instruction' && (
            <>
              <Checkbox label="分析 start/end 像素差异" checked={analyze} onChange={(event) => setAnalyze(event.target.checked)} />
              <Checkbox label="Dry run（只报告，不写 txt）" checked={dryRun} onChange={(event) => setDryRun(event.target.checked)} />
              <Checkbox label="跳过退化 / 近似相同的 pair" checked={skipDegenerate} onChange={(event) => setSkipDegenerate(event.target.checked)} />
              <Field label="模板池（可选）" hint="一行一条；留空使用按打码类型分组的默认模板。">
                <Textarea
                  rows={4}
                  value={templateText}
                  placeholder="Remove the mosaic pixelation and restore the hidden detail."
                  onChange={(event) => setTemplateText(event.target.value)}
                />
              </Field>
            </>
          )}
          <Checkbox
            label={mode === 'instruction' ? '覆盖已有指令' : '覆盖已有 caption'}
            checked={force}
            onChange={(event) => setForce(event.target.checked)}
          />
          <Button variant="primary" icon="caption" onClick={() => void start()} disabled={starting || !state?.finalized}>
            {starting ? '处理中…' : mode === 'instruction'
              ? (dryRun ? '预览指令' : '写入指令')
              : '开始打标'}
          </Button>
        </div>
      </InspectorSection>
      <InspectorSection title="规则">
        <p className={styles.text}>{mode === 'instruction'
          ? '指令按 pair 同步写入 start/end 的 .txt；不调用 JoyCaption，也不修改 captions.json。写入前旧值保存在 _i2i/instruction.prev.json。'
          : 'start/end 都写内容描述；Fizgig Edit LoRA 只把 end caption 写进训练集，start caption 保留在 raw/导出中。'}</p>
      </InspectorSection>
    </div>
  );

  return (
    <ProjectWorkspace
      name={name}
      stage="caption"
      inspectorTitle="i2i 打标"
      inspectorEyebrow="I2I CAPTION"
      inspector={inspector}
      commandBar={
        <CommandBar
          left={<span className={styles.barMeta}>{pairs} 对 · start {state?.sides.start.captioned ?? 0}/{pairs} · end {state?.sides.end.captioned ?? 0}/{pairs}</span>}
          center={currentRunId ? '打标进行中…' : mode === 'instruction' ? '逐对编辑指令；不调用打标模型' : '两侧内容描述；start caption 只存档'}
          progress={progress}
          actions={<Button size="sm" variant="primary" onClick={() => void start()} disabled={starting || Boolean(currentRunId) || !state?.finalized}>
            {mode === 'instruction' ? (dryRun ? '预览指令' : '写入指令') : '开始打标'}
          </Button>}
        />
      }
    >
      <Page>
        <PageHeader
          kicker="I2I · CAPTION"
          title={name}
          description={mode === 'instruction'
            ? '按 pair 写入编辑指令；可先分析像素差异、检查退化 pair 和超尺寸提示，再正式写入。也可点选任意 pair，在侧边栏手动改写。'
            : 'start 与 end 都跑 JoyCaption 内容描述；也可点选任意 pair，在侧边栏手动改 caption。'}
        />
        {state && !state.finalized && (
          <section className={styles.inboxNotice} aria-label="未完成配对提示">
            <div className={styles.inboxNoticeText}>
              <strong>尚未完成配对</strong>
              <span>当前预览来自 _i2i/inbox；完成配对后才能保存手动打标 / 开始打标。</span>
            </div>
            <Link className={styles.inboxNoticeLink} to={`/project/${encodeURIComponent(name)}/pairs`}>
              去配对页完成配对 →
            </Link>
          </section>
        )}
        <div className={styles.stats}>
          <div className={styles.stat}><b>{pairs}</b><span>配对</span></div>
          <div className={styles.stat}><b>{state?.sides.start.captioned ?? 0}/{pairs}</b><span>START 已打标</span></div>
          <div className={styles.stat}><b>{state?.sides.end.captioned ?? 0}/{pairs}</b><span>END 已打标</span></div>
          <div className={styles.stat}><b>{Math.round(progress * 100)}%</b><span>当前进度</span></div>
        </div>
        {instructionReport && (
          <section className={styles.sideCard}>
            <div className={styles.sideHead}>
              <strong>INSTRUCTION REPORT</strong>
              <span>{instructionReport.dry_run ? 'DRY RUN' : 'WRITTEN'} · {instructionReport.total_pairs} pairs</span>
            </div>
            <p className={styles.text}>
              拟写 {instructionReport.would_write} · 已写 {instructionReport.written} · 拒绝 {instructionPairs.filter((row) => row.status === 'rejected').length} · 跳过 {instructionReport.skipped}
              {instructionReport.skipped_degenerate.length ? ` · 退化 ${instructionReport.skipped_degenerate.length}` : ''}
            </p>
            {instructionPairs.some((row) => !['written', 'would_write'].includes(row.status)) && (
              <ul className={styles.reportList}>
                {instructionPairs
                  .filter((row) => !['written', 'would_write'].includes(row.status))
                  .map((row) => (
                    <li key={row.pair}>
                      <span className={styles.reportStatus}>{row.status}</span>
                      <b>#{row.pair}</b>
                      <span>{row.rejection_reason || row.skip_reason || row.reason || '未写入'}</span>
                      {row.requested_instruction && <small>请求：{row.requested_instruction}</small>}
                    </li>
                  ))}
              </ul>
            )}
            {instructionReport.skipped_degenerate.length > 0 && (
              <p className={styles.text}>退化 pair：{instructionReport.skipped_degenerate.join('、')}</p>
            )}
            {instructionReport.long_pairs.length > 0 && (
              <p className={styles.text}>
                超尺寸：{instructionReport.long_pairs.map((row) => `${row.file} ${row.size}`).join('；')}
              </p>
            )}
            {instructionReport.template_warnings.length > 0 && (
              <p className={styles.text}>
                模板集中：{instructionReport.template_warnings.join('；')}
              </p>
            )}
          </section>
        )}
        <div className={styles.sideGrid}>
          {(['start', 'end'] as const).map((sideName) => {
            const sideState = state?.sides[sideName];
            const done = sideState?.captioned ?? 0;
            const total = Math.max(1, sideState?.finalized ?? 0);
            return (
              <section className={styles.sideCard} key={sideName}>
                <div className={styles.sideHead}>
                  <strong>{sideName.toUpperCase()}</strong>
                  <span>{done}/{sideState?.finalized ?? 0} 已打标</span>
                </div>
                <Progress value={done / total} />
                <p className={styles.text}>{mode === 'instruction'
                  ? '指令模式：同一 pair 的 start/end 会写入同一条指令；组装时复制到 _control 与 image_dir。'
                  : sideName === 'start' ? '原图侧：内容描述只存档，不进入 Fizgig 训练 caption。' : '编辑侧：内容描述会在组装时写进 data/dataset 的 .txt，是 Fizgig 的训练 caption。'}</p>
              </section>
            );
          })}
        </div>
        <section className={styles.pairSection}>
          <div className={styles.pairToolbar}>
            <div>
              <strong>图像与 caption</strong>
              <span>{filteredPairs.length} / {pairs} 对</span>
            </div>
            <Select
              aria-label="筛选 i2i 图像"
              value={pairFilter}
              onChange={(event) => setPairFilter(event.target.value as PairFilter)}
            >
              <option value="all">全部 pair</option>
              <option value="uncaptioned">缺少 caption / 指令</option>
              <option value="instruction">已有编辑指令</option>
            </Select>
          </div>
          {filteredPairs.length ? (
            <div className={styles.pairGrid}>
              {filteredPairs.map((pair) => (
                <article
                  className={`${styles.pairCard} ${selectedPairId === pair.id ? styles.pairCardSelected : ''}`}
                  key={pair.id}
                  onClick={() => selectPair(pair)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault();
                      selectPair(pair);
                    }
                  }}
                  tabIndex={0}
                  aria-label={`pair #${pair.id}，点击选择并编辑`}
                  data-i2i-pair={pair.id}
                >
                  <div className={styles.pairHead}>
                    <strong>#{pair.id}</strong>
                    <span>
                      {pair.start_width}×{pair.start_height} / {pair.end_width}×{pair.end_height}
                    </span>
                  </div>
                  <div className={styles.pairImages}>
                    {(['start', 'end'] as const).map((sideName) => {
                      const file = sideName === 'start' ? pair.start : pair.end;
                      const fullUrl = imageUrl(sideName, file);
                      const caption = sideName === 'start' ? pair.start_caption : pair.end_caption;
                      const done = sideName === 'start' ? pair.start_captioned : pair.end_captioned;
                      return (
                        <figure className={styles.pairImage} key={sideName}>
                          <div className={styles.pairThumb}>
                            <Thumbnail
                              src={fullUrl}
                              thumb={source.thumbUrl(fullUrl, undefined, 420)}
                              copySrc={fullUrl}
                              alt={`${pair.id} ${sideName} ${file}`}
                              title={`${sideName} ${file}`}
                              fit="contain"
                              fallback={(
                                <span className={styles.pairThumbFallback}>
                                  图片文件未找到，请完成配对或检查文件
                                </span>
                              )}
                            />
                          </div>
                          <figcaption>
                            <div className={styles.captionHead}>
                              <b>{sideName.toUpperCase()}</b>
                              <span>{done ? (pair.instruction ? '指令' : '已打标') : '未打标'}</span>
                            </div>
                            <p className={!caption ? styles.captionMissing : styles.captionText}>
                              {caption || (pair.instruction
                                ? '无内容 caption；训练使用 pair instruction'
                                : '— 无 caption')}
                            </p>
                            <small title={file}>{file}</small>
                          </figcaption>
                        </figure>
                      );
                    })}
                  </div>
                  {pair.instruction && (
                    <div className={styles.pairInstruction}>
                      <b>当前磁盘指令</b>
                      <span>{pair.instruction}</span>
                    </div>
                  )}
                  {(() => {
                    const outcome = instructionOutcomes.get(pair.id);
                    if (!outcome || !['rejected', 'skipped', 'error'].includes(outcome.status)) {
                      return null;
                    }
                    return (
                      <p className={styles.warnText}>
                        本次 {outcome.status}：{outcome.rejection_reason || outcome.skip_reason || outcome.reason || '未写入'}
                      </p>
                    );
                  })()}
                </article>
              ))}
            </div>
          ) : (
            <div className={styles.pairEmpty}>
              {pairs ? '没有符合筛选条件的图像。' : '还没有配对图像，先完成配对与 finalize。'}
            </div>
          )}
        </section>
        <pre className={styles.log} ref={logRef}>{logs.length ? logs.join('\n') : '等待打标…'}</pre>
      </Page>
    </ProjectWorkspace>
  );
}
