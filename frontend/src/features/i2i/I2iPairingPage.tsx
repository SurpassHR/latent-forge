import { useEffect, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { useDataset, useDatasets } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { queryKeys } from '../../app/query';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { Badge, Button, Field, InspectorSection, Loading, Modal, Page, PageHeader, Select, useToast } from '@xmsthc/studio-ui';
import { Icon } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import type { I2iSideImage } from '../../api/types';
import { MediaLightbox } from '../../components/MediaPreview';
import { useClipboardPasteListener, useImagePasteMenu } from '../../components/ImagePasteMenu';
import { Thumbnail } from '../../components/Thumbnail';
import {
  IMAGE_INPUT_ACCEPT,
  NO_SUPPORTED_IMAGE_MESSAGE,
  dataTransferFiles,
  filterSupportedImages,
  readImageInputFiles,
} from '../../lib/clipboard';
import styles from './I2iPairingPage.module.css';

type Side = 'start' | 'end';

function aspectMismatch(a: I2iSideImage | undefined, b: I2iSideImage | undefined) {
  if (!a || !b || !a.height || !b.height) return false;
  const ra = a.width / a.height;
  const rb = b.width / b.height;
  return Math.abs(ra - rb) / ra > 0.02;
}

export function I2iPairingPage() {
  const { name = '' } = useParams();
  const source = useStudioSource();
  const client = useQueryClient();
  const datasetQuery = useDataset(name);
  const datasetsQuery = useDatasets();
  const dataset = datasetQuery.data;
  const state = dataset?.i2i;
  const { pushToast } = useToast();
  const [selected, setSelected] = useState<{ start: string | null; end: string | null }>({ start: null, end: null });
  const [busy, setBusy] = useState<string | null>(null);
  const [dragSide, setDragSide] = useState<Side | null>(null);
  const [collectOpen, setCollectOpen] = useState(false);
  const [collectStart, setCollectStart] = useState('');
  const [collectEnd, setCollectEnd] = useState('');
  const [preview, setPreview] = useState<{ src: string; alt: string } | null>(null);
  const startFolder = useRef<HTMLInputElement>(null);
  const endFolder = useRef<HTMLInputElement>(null);
  const startFiles = useRef<HTMLInputElement>(null);
  const endFiles = useRef<HTMLInputElement>(null);
  const activePane = useRef<Side | null>(null);

  const refresh = async () => {
    await Promise.all([
      client.invalidateQueries({ queryKey: queryKeys.dataset(name) }),
      client.invalidateQueries({ queryKey: queryKeys.datasets }),
    ]);
  };

  const importFiles = async (side: Side, files: File[]) => {
    const images = filterSupportedImages(files);
    if (!images.length) {
      pushToast({ message: NO_SUPPORTED_IMAGE_MESSAGE, tone: 'danger' });
      return;
    }
    setBusy(`import-${side}`);
    try {
      const result = await source.importI2iSide(name, side, images);
      await refresh();
      const skipped = Object.values(result.skipped || {}).reduce((sum, value) => sum + value, 0);
      pushToast({
        message: `已导入 ${result.imported.length} 张${skipped ? `，跳过 ${skipped} 张` : ''}${result.errors?.length ? `，${result.errors.length} 张失败` : ''}`,
        tone: result.errors?.length ? 'danger' : 'success',
      });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '导入失败', tone: 'danger' });
    } finally {
      setBusy(null);
    }
  };

  const pair = async () => {
    if (!selected.start || !selected.end || busy) return;
    setBusy('pair');
    try {
      await source.addI2iPair(name, selected.start, selected.end);
      setSelected({ start: null, end: null });
      await refresh();
      pushToast({ message: '已配对，两张图已进入候选栏', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '配对失败', tone: 'danger' });
    } finally {
      setBusy(null);
    }
  };

  const unpair = async (pairId: string) => {
    if (busy) return;
    setBusy(`unpair-${pairId}`);
    try {
      await source.removeI2iPair(name, pairId);
      await refresh();
      pushToast({ message: '已取消配对，两张图回到面板' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '取消失败', tone: 'danger' });
    } finally {
      setBusy(null);
    }
  };

  const removeInbox = async (side: Side, file: string) => {
    if (busy) return;
    setBusy(`remove-${side}-${file}`);
    try {
      await source.removeI2iInbox(name, side, file);
      if (selected[side] === file) setSelected((current) => ({ ...current, [side]: null }));
      await refresh();
      pushToast({ message: '已移除未配对图' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '移除失败', tone: 'danger' });
    } finally {
      setBusy(null);
    }
  };

  const finalize = async () => {
    if (!state?.pairs.length || busy) return;
    setBusy('finalize');
    try {
      await source.finalizeI2i(name);
      await refresh();
      pushToast({ message: `已写出 start/ 与 end/（${state.pairs.length} 对）`, tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '写入失败', tone: 'danger' });
    } finally {
      setBusy(null);
    }
  };

  const addCollections = async () => {
    if (!collectStart || !collectEnd || busy) return;
    setBusy('collect');
    try {
      const result = await source.addI2iCollections(name, collectStart, collectEnd);
      await refresh();
      setCollectOpen(false);
      setCollectStart(''); setCollectEnd('');
      pushToast({
        message: `已从两个采集配对${result.warnings?.length ? `，${result.warnings.length} 对跳过` : ''}`,
        tone: result.warnings?.length ? 'danger' : 'success',
      });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '配对失败', tone: 'danger' });
    } finally {
      setBusy(null);
    }
  };

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)) return;
      if (event.key === 'Enter' && selected.start && selected.end) {
        event.preventDefault();
        void pair();
      } else if (event.key === 'Escape') {
        setSelected({ start: null, end: null });
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selected.start, selected.end, busy]);

  const inboxUrl = (side: Side, file: string) => (
    `/data/raw/${encodeURIComponent(name)}/_i2i/inbox/${side}/${encodeURIComponent(file)}`
  );
  const thumb = (side: Side, file: string) => (
    source.thumbUrl(inboxUrl(side, file), dataset?.mtime, 360)
  );
  const fullUrl = (side: Side, file: string) => inboxUrl(side, file);

  useEffect(() => {
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (!target?.closest('[data-i2i-pane], [role="menu"]')) activePane.current = null;
    };
    const onFocusIn = (event: FocusEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest('[role="menu"]')) return;
      const pane = target?.closest<HTMLElement>('[data-i2i-pane]');
      const side = pane?.dataset.i2iPane;
      activePane.current = side === 'start' || side === 'end' ? side : null;
    };
    document.addEventListener('pointerdown', onPointerDown, true);
    document.addEventListener('focusin', onFocusIn, true);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown, true);
      document.removeEventListener('focusin', onFocusIn, true);
    };
  }, []);

  const startPaste = useImagePasteMenu({
    label: '粘贴到 START',
    onFiles: (files) => importFiles('start', files),
    disabled: !state,
    busy: busy === 'import-start',
    onOpen: (event) => {
      activePane.current = 'start';
      event.currentTarget.focus({ preventScroll: true });
    },
  });
  const endPaste = useImagePasteMenu({
    label: '粘贴到 END',
    onFiles: (files) => importFiles('end', files),
    disabled: !state,
    busy: busy === 'import-end',
    onOpen: (event) => {
      activePane.current = 'end';
      event.currentTarget.focus({ preventScroll: true });
    },
  });
  const resolvePasteTarget = () => activePane.current;
  const handlePasteEvent = (files: File[], side: Side) => (
    side === 'start'
      ? startPaste.acceptPasteFiles(files, 'event')
      : endPaste.acceptPasteFiles(files, 'event')
  );
  useClipboardPasteListener({
    enabled: Boolean(state),
    resolveTarget: resolvePasteTarget,
    onPaste: handlePasteEvent,
  });

  const endCaptioned = state?.sides.end.captioned ?? 0;
  const pairCount = state?.pairs.length ?? 0;
  const canPair = Boolean(selected.start && selected.end) && !busy;
  const renderPane = (side: Side) => {
    const sideState = state?.sides[side];
    const items = sideState?.available ?? [];
    const otherSelected = side === 'start'
      ? state?.sides.end.available.find((item) => item.file === selected.end)
      : state?.sides.start.available.find((item) => item.file === selected.start);
    return (
      <section
        className={styles.pane}
        key={side}
        data-i2i-pane={side}
        tabIndex={0}
        onPointerDown={() => {
          activePane.current = side;
        }}
        onContextMenu={(event) => {
          (side === 'start' ? startPaste : endPaste).openPasteMenu(event);
        }}
        onDragOver={(event) => { event.preventDefault(); setDragSide(side); }}
        onDragLeave={() => setDragSide((current) => current === side ? null : current)}
        onDrop={(event) => {
          event.preventDefault();
          setDragSide(null);
          void importFiles(side, dataTransferFiles(event.dataTransfer));
        }}
      >
        <header className={styles.paneHead}>
          <div className={styles.paneTitle}>
            <strong>{side === 'start' ? 'START · BEFORE' : 'END · AFTER'}</strong>
            <span>{items.length} 张 · 未配对</span>
          </div>
          <div className={styles.paneTools}>
            <Button size="sm" variant="ghost" icon="upload" onClick={() => (side === 'start' ? startFiles : endFiles).current?.click()}>文件</Button>
            <Button size="sm" variant="ghost" icon="folder" onClick={() => (side === 'start' ? startFolder : endFolder).current?.click()}>文件夹</Button>
          </div>
        </header>
        <div
          className={`${styles.dropRow} ${dragSide === side ? styles.dropHot : ''}`}
        >
          <Icon name="upload" size={12} />
          <kbd>Ctrl</kbd>+<kbd>V</kbd> 粘贴 · 拖入图片 · 点击面板后粘贴
        </div>
        <div className={styles.grid}>
          {items.length === 0 ? (
            <div className={styles.emptyPane}>
              <strong>EMPTY</strong>
              <span>{side === 'start' ? '先导入 start（原图）' : '再导入 end（Edit 后）'}</span>
            </div>
          ) : items.map((item, index) => {
            const active = selected[side] === item.file;
            const warn = aspectMismatch(item, otherSelected);
            return (
              <div
                key={item.file}
                role="button"
                tabIndex={0}
                className={`${styles.tile} ${active ? styles.tileSelected : ''}`}
                onClick={() => setSelected((current) => ({ ...current, [side]: active ? null : item.file }))}
                onKeyDown={(event) => {
                  if (event.key === ' ') {
                    event.preventDefault();
                    setSelected((current) => ({ ...current, [side]: active ? null : item.file }));
                  }
                }}
                title={`${item.file} · ${item.width}×${item.height}`}
              >
                <Thumbnail
                  src={fullUrl(side, item.file)}
                  thumb={thumb(side, item.file)}
                  copySrc={fullUrl(side, item.file)}
                  alt={item.file}
                  fit="cover"
                />
                <span className={styles.tileIndex}>{String(index + 1).padStart(2, '0')}</span>
                {active && <span className={styles.check}>✓</span>}
                {warn && <span className={styles.warn}>比例不符</span>}
                <button
                  type="button"
                  className={styles.removeTile}
                  title="移除这张未配对图"
                  onClick={(event) => { event.stopPropagation(); void removeInbox(side, item.file); }}
                >×</button>
              </div>
            );
          })}
        </div>
      </section>
    );
  };

  const inspector = (
    <div className={styles.inspector}>
      <InspectorSection title="配对规则">
        <p className={styles.inspectorText}>左右各选一张，点「配对」或按 Enter。配对后两张图会从面板移除，进入下方候选栏。</p>
        <p className={styles.inspectorText}>start/end 长宽比必须一致（相差 ≤ 2%）；Fizgig Edit LoRA 要求同裁剪、同比例。</p>
      </InspectorSection>
      <InspectorSection title="当前数据集">
        <div className={styles.facts}>
          <div><span>START</span><strong>{state?.sides.start.total ?? 0} 张</strong></div>
          <div><span>END</span><strong>{state?.sides.end.total ?? 0} 张</strong></div>
          <div><span>已配对</span><strong>{pairCount} 对</strong></div>
          <div><span>end 已打标</span><strong>{endCaptioned}/{pairCount}</strong></div>
        </div>
      </InspectorSection>
      <InspectorSection title="下一步">
        <p className={styles.inspectorText}>完成配对后点「完成配对」写出 `start/` 与 `end/`，再去打标。</p>
        <Button variant="primary" icon="check" onClick={() => void finalize()} disabled={!pairCount || Boolean(busy)}>
          完成配对 →
        </Button>
      </InspectorSection>
    </div>
  );

  if (datasetQuery.isLoading) {
    return <ProjectWorkspace name={name} stage="pairs" inspectorTitle="配对检查器" inspector={inspector}><Loading label="正在读取 i2i 数据集…" /></ProjectWorkspace>;
  }
  if (!dataset || !state) {
    return (
      <ProjectWorkspace name={name} stage="pairs" inspectorTitle="配对检查器" inspector={inspector}>
        <Page><div className={styles.missing}>这不是 i2i 数据集，或数据集不存在。</div></Page>
      </ProjectWorkspace>
    );
  }

  return (
    <ProjectWorkspace
      name={name}
      stage="pairs"
      inspectorTitle="配对检查器"
      inspectorEyebrow="I2I PAIRS"
      inspector={inspector}
      commandBar={
        <CommandBar
          left={<span className={styles.barMeta}>{pairCount} 对 · start {state.sides.start.available.length} 可用 · end {state.sides.end.available.length} 可用</span>}
          center={selected.start && selected.end ? '已各选一张，点「配对」或按 Enter 完成这一对' : '左右两侧各选一张，然后点「配对」或按 Enter'}
          progress={pairCount ? Math.min(1, pairCount / Math.max(1, pairCount + state.sides.start.available.length)) : 0}
          actions={
            <>
              <Button size="sm" variant="ghost" onClick={() => setSelected({ start: null, end: null })} disabled={!selected.start && !selected.end}>清空选择</Button>
              <Button size="sm" variant="primary" onClick={() => void pair()} disabled={!canPair}>配对 ⏎</Button>
              <Button size="sm" icon="check" onClick={() => void finalize()} disabled={!pairCount || Boolean(busy)}>完成配对</Button>
            </>
          }
        />
      }
    >
      <Page>
        <PageHeader
          kicker="I2I · EDIT LORA DATASET"
          title={name}
          description="导入 start 与 end 两侧图片，手动配对；配对完成后写出 start/ 与 end/。"
          actions={<div className={styles.headerActions}><Badge>I2I</Badge><span className={styles.headerMeta}>{state.finalized ? '已写入 start/end' : '尚未完成配对'}</span><Button size="sm" icon="folder" onClick={() => setCollectOpen(true)}>从已有采集</Button></div>}
        />
        <div className={styles.stats}>
          <div className={styles.stat}><b>{state.sides.start.total}</b><span>START · 总图</span></div>
          <div className={styles.stat}><b>{state.sides.end.total}</b><span>END · 总图</span></div>
          <div className={styles.stat}><b>{pairCount}</b><span>已配对</span></div>
          <div className={styles.stat}><b>{endCaptioned}/{pairCount}</b><span>END · 已打标</span></div>
        </div>
        <div className={styles.workspace}>
          {renderPane('start')}
          {renderPane('end')}
        </div>
        <section className={styles.pairPanel}>
          <div className={styles.pairHead}>
            <div><strong>已配对</strong> <span>{pairCount} 对 · 候选栏</span></div>
            <span>取消配对会把两张图放回面板</span>
          </div>
          <div className={styles.pairList}>
            {pairCount === 0 ? (
              <div className={styles.pairEmpty}><strong>EMPTY</strong> 还没有配对。左右各选一张开始。</div>
            ) : state.pairs.map((pair, index) => (
              <div className={styles.pairCard} key={pair.id}>
                <span className={styles.pairIndex}>PAIR {String(index + 1).padStart(2, '0')}</span>
                <Thumbnail
                  src={fullUrl('start', pair.start)}
                  thumb={thumb('start', pair.start)}
                  copySrc={fullUrl('start', pair.start)}
                  alt={pair.start}
                  fit="cover"
                  title={`${pair.start} · 点击查看大图`}
                  role="button"
                  tabIndex={0}
                  onClick={() => setPreview({ src: fullUrl('start', pair.start), alt: pair.start })}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault();
                      event.stopPropagation();
                      setPreview({ src: fullUrl('start', pair.start), alt: pair.start });
                    }
                  }}
                />
                <span className={styles.pairArrow}>→</span>
                <Thumbnail
                  src={fullUrl('end', pair.end)}
                  thumb={thumb('end', pair.end)}
                  copySrc={fullUrl('end', pair.end)}
                  alt={pair.end}
                  fit="cover"
                  title={`${pair.end} · 点击查看大图`}
                  role="button"
                  tabIndex={0}
                  onClick={() => setPreview({ src: fullUrl('end', pair.end), alt: pair.end })}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault();
                      event.stopPropagation();
                      setPreview({ src: fullUrl('end', pair.end), alt: pair.end });
                    }
                  }}
                />
                <button type="button" className={styles.unpair} onClick={() => void unpair(pair.id)} disabled={Boolean(busy)}>取消</button>
              </div>
            ))}
          </div>
        </section>
        <div className={styles.footerNote}>
          <span>aspect 差 &gt; 2% 会被拒绝 · 未配对图可用右上角 × 移除</span>
          <span>Ctrl+V / 拖入 / 文件夹</span>
        </div>
        <MediaLightbox
          open={Boolean(preview)}
          src={preview?.src || ''}
          alt={preview?.alt || ''}
          copySrc={preview?.src || ''}
          variant="bare"
          closeLabel="关闭预览"
          onClose={() => setPreview(null)}
        />
      </Page>
      {startPaste.menu}
      {endPaste.menu}
      <input ref={startFolder} type="file" multiple hidden {...({ webkitdirectory: '', directory: '' } as Record<string, string>)} onChange={(event) => {
        const { files, rejected } = readImageInputFiles(event.currentTarget);
        if (files.length) void importFiles('start', files);
        else if (rejected.length) pushToast({ message: NO_SUPPORTED_IMAGE_MESSAGE, tone: 'danger' });
      }} />
      <input ref={endFolder} type="file" multiple hidden {...({ webkitdirectory: '', directory: '' } as Record<string, string>)} onChange={(event) => {
        const { files, rejected } = readImageInputFiles(event.currentTarget);
        if (files.length) void importFiles('end', files);
        else if (rejected.length) pushToast({ message: NO_SUPPORTED_IMAGE_MESSAGE, tone: 'danger' });
      }} />
      <input ref={startFiles} type="file" multiple hidden accept={IMAGE_INPUT_ACCEPT} onChange={(event) => {
        const { files, rejected } = readImageInputFiles(event.currentTarget);
        if (files.length) void importFiles('start', files);
        else if (rejected.length) pushToast({ message: NO_SUPPORTED_IMAGE_MESSAGE, tone: 'danger' });
      }} />
      <input ref={endFiles} type="file" multiple hidden accept={IMAGE_INPUT_ACCEPT} onChange={(event) => {
        const { files, rejected } = readImageInputFiles(event.currentTarget);
        if (files.length) void importFiles('end', files);
        else if (rejected.length) pushToast({ message: NO_SUPPORTED_IMAGE_MESSAGE, tone: 'danger' });
      }} />
      <Modal
        open={collectOpen}
        title="从已有采集配对"
        onClose={() => !busy && setCollectOpen(false)}
        footer={
          <>
            <Button onClick={() => setCollectOpen(false)} disabled={Boolean(busy)}>取消</Button>
            <Button variant="primary" icon="check" onClick={() => void addCollections()} disabled={!collectStart || !collectEnd || Boolean(busy)}>
              {busy === 'collect' ? '配对中…' : '导入并配对'}
            </Button>
          </>
        }
      >
        <div className={styles.modalForm}>
          <p className={styles.inspectorText}>从两个已有采集按同名文件配对，图片会复制进当前 i2i 数据集的 inbox；已有的配对不会受影响。</p>
          <Field label="START 采集">
            <Select value={collectStart} onChange={(event) => setCollectStart(event.target.value)}>
              <option value="">选择已有采集</option>
              {(datasetsQuery.data || []).filter((item) => item.type !== 'i2i' && item.images > 0)
                .map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}
            </Select>
          </Field>
          <Field label="END 采集">
            <Select value={collectEnd} onChange={(event) => setCollectEnd(event.target.value)}>
              <option value="">选择已有采集</option>
              {(datasetsQuery.data || []).filter((item) => item.type !== 'i2i' && item.images > 0 && item.name !== collectStart)
                .map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}
            </Select>
          </Field>
        </div>
      </Modal>
    </ProjectWorkspace>
  );
}
