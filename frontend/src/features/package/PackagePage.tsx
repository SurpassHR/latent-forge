import { useEffect, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import type { DatasetDetail, DatasetItem, PackResponse } from '../../api/types';
import { useDataset, usePresets, useSettings } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { Badge, Button, Checkbox, EmptyState, Field, Input, MetricGrid, Page, PageHeader, Select, Textarea } from '@xmsthc/studio-ui';
import { InspectorSection } from '@xmsthc/studio-ui';
import { Icon } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import { ConfirmDialog, Modal } from '@xmsthc/studio-ui';
import { useToast } from '@xmsthc/studio-ui';
import { formatDate } from '../../lib/project';
import { formatResolution, useImageSize } from '../../lib/image';
import { MediaViewport } from '../../components/MediaPreview';
import { useClipboardPasteListener, useImagePasteMenu } from '../../components/ImagePasteMenu';
import { Thumbnail } from '../../components/Thumbnail';
import {
  IMAGE_INPUT_ACCEPT,
  NO_SUPPORTED_IMAGE_MESSAGE,
  filterSupportedImages,
  readImageInputFiles,
} from '../../lib/clipboard';
import { I2iPackagePanel } from '../i2i/I2iPackagePanel';
import styles from './PackagePage.module.css';

export function PackagePage() {
  const { name = '' } = useParams();
  const navigate = useWorkspaceNavigate();
  const source = useStudioSource();
  const client = useQueryClient();
  const datasetQuery = useDataset(name);
  const presetsQuery = usePresets();
  const settingsQuery = useSettings();
  const { pushToast } = useToast();
  const [preset, setPreset] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [report, setReport] = useState<NormReport | PackResponse | null>(null);
  const [editorItem, setEditorItem] = useState<DatasetItem | null>(null);
  const editorSize = useImageSize(
    editorItem?.effective_url || editorItem?.url || '',
    editorItem?.effective_width ?? editorItem?.width,
    editorItem?.effective_height ?? editorItem?.height,
  );
  const [caption, setCaption] = useState('');
  const [savingCaption, setSavingCaption] = useState(false);
  const [duplicating, setDuplicating] = useState(false);
  const [deleteItemOpen, setDeleteItemOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleteRaw, setDeleteRaw] = useState(false);
  const [rebuildOpen, setRebuildOpen] = useState(false);
  const [discardOpen, setDiscardOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [exportTrigger, setExportTrigger] = useState('');
  const [fetchOpen, setFetchOpen] = useState(false);
  const [fetchCount, setFetchCount] = useState(5);
  const [recoverOpen, setRecoverOpen] = useState(false);
  const [recoverTrigger, setRecoverTrigger] = useState('');
  const folderInput = useRef<HTMLInputElement>(null);
  const dataset = datasetQuery.data;
  const items = dataset?.items ?? [];
  const captioned = items.filter((item) => item.captioned).length;
  const pendingCount = dataset?.pending_sync?.count ?? 0;
  const staleItems = items.filter((item) => item.stale);
  const missingCount = dataset?.missing_from_raw?.length ?? 0;
  const rejectedRawCount = dataset?.rejected_raw?.length ?? 0;
  const stalePixels = staleItems.filter(
    (item) => !(dataset?.missing_from_raw ?? []).includes(String(item.src || '')),
  ).length;
  const needsRebuild = staleItems.length > 0 || missingCount > 0;
  const built = Boolean(dataset) && dataset?.built !== false;
  const presetChoices = presetsQuery.data?.presets ?? [];

  useEffect(() => {
    const value = dataset?.preset || (dataset?.cfg?.preset as string | undefined) || '';
    if (value) setPreset((current) => current || value);
  }, [dataset?.preset, dataset?.cfg?.preset]);

  useEffect(() => {
    if (typeof settingsQuery.data?.topupCount === 'number') setFetchCount(settingsQuery.data.topupCount);
  }, [settingsQuery.data?.topupCount]);

  const refresh = async () => {
    await Promise.all([
      client.invalidateQueries({ queryKey: queryKeys.dataset(name) }),
      client.invalidateQueries({ queryKey: queryKeys.datasets }),
    ]);
  };

  const normalize = async () => {
    if (!preset) { pushToast({ message: '请先选择训练底座', tone: 'danger' }); return; }
    setBusy('normalize');
    try {
      const result = await source.normalizeDataset(name, preset);
      setReport(result);
      pushToast({ message: `几何整理完成：${result.normalized} 张`, tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '几何整理失败', tone: 'danger' });
    } finally { setBusy(null); }
  };

  const createPack = async () => {
    if (!preset) { pushToast({ message: '请先选择训练底座', tone: 'danger' }); return; }
    setBusy('pack');
    try {
      const result = await source.createPack(name, preset);
      setReport(result);
      pushToast({ message: `训练包已生成：${result.status}`, tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '生成训练包失败', tone: 'danger' });
    } finally { setBusy(null); }
  };

  const rebuild = async () => {
    setRebuildOpen(false);
    setBusy('rebuild');
    try {
      await source.rebuildDataset(name);
      await refresh();
      pushToast({ message: '数据集已重建', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '重建失败', tone: 'danger' });
    } finally { setBusy(null); }
  };

  const syncPending = async (closeExport = false) => {
    setBusy('sync');
    try {
      const result = await source.syncPending(name);
      await refresh();
      if (closeExport) setExportOpen(false);
      pushToast({
        message: result.appended_count
          ? `已增量并入 ${result.appended_count} 张，现有 ${result.counts.images} 个条目`
          : '没有待同步的原图',
        tone: result.appended_count ? 'success' : 'default',
      });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '增量并入失败', tone: 'danger' });
    } finally { setBusy(null); }
  };

  const deleteDataset = async () => {
    setDeleteOpen(false);
    try {
      await source.deleteDataset(name, deleteRaw);
      await refresh();
      navigate('/library');
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '删除失败', tone: 'danger' });
    }
  };

  const discardRaw = async () => {
    setDiscardOpen(false);
    try {
      await source.discardRaw(name);
      await refresh();
      navigate('/library');
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法丢弃采集', tone: 'danger' });
    }
  };

  const exportZip = () => {
    const link = document.createElement('a');
    link.href = source.exportUrl(name, exportTrigger);
    link.download = '';
    document.body.appendChild(link);
    link.click();
    link.remove();
    setExportOpen(false);
  };

  const refetch = async () => {
    setFetchOpen(false);
    try {
      await source.startFetch(name, fetchCount);
      await source.saveSettings({ topupCount: fetchCount });
      pushToast({ message: `正在补抓 ${fetchCount} 张，完成后会进入审核`, tone: 'success' });
      navigate(`/project/${encodeURIComponent(name)}/curate`);
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '补抓失败', tone: 'danger' });
    }
  };

  const recover = async () => {
    setRecoverOpen(false);
    try {
      await source.recoverDataset(name, recoverTrigger);
      pushToast({ message: '已恢复采集，接下来进入审核', tone: 'success' });
      navigate(`/project/${encodeURIComponent(name)}/curate`);
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '恢复失败', tone: 'danger' });
    }
  };

  const saveItemCaption = async () => {
    if (!editorItem) return;
    setSavingCaption(true);
    try {
      await source.updateCaption(name, editorItem.file, caption);
      await refresh();
      setEditorItem(null);
      pushToast({ message: '标注已保存', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '保存失败', tone: 'danger' });
    } finally { setSavingCaption(false); }
  };

  const recaptionItem = async () => {
    if (!editorItem) return;
    setSavingCaption(true);
    try {
      const result = await source.recaptionItem(name, editorItem.file);
      setCaption(result.caption);
      await refresh();
      pushToast({ message: '已重新打标', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '重新打标失败', tone: 'danger' });
    } finally { setSavingCaption(false); }
  };

  const deleteItem = async () => {
    if (!editorItem) return;
    setDeleteItemOpen(false);
    try {
      await source.deleteItem(name, editorItem.file);
      await refresh();
      setEditorItem(null);
      pushToast({ message: '图片已从数据集删除', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '删除失败', tone: 'danger' });
    }
  };

  const duplicateItem = async () => {
    if (!editorItem || duplicating) return;
    setDuplicating(true);
    try {
      const result = await source.duplicateDatasetItem(name, editorItem.file);
      await refresh();
      setEditorItem(result.item);
      setCaption(result.item.caption || '');
      pushToast({
        message: `已复制 ${editorItem.file} → ${result.item.file}（caption 已保留）`,
        tone: 'success',
      });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '复制失败', tone: 'danger' });
    } finally {
      setDuplicating(false);
    }
  };

  const upload = async (files: File[]) => {
    const images = filterSupportedImages(files);
    if (!images.length) {
      pushToast({ message: NO_SUPPORTED_IMAGE_MESSAGE, tone: 'danger' });
      return;
    }
    setBusy('upload');
    try {
      await source.uploadItems(name, images);
      await refresh();
      pushToast({ message: `已上传 ${images.length} 张`, tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '上传失败', tone: 'danger' });
    } finally { setBusy(null); }
  };

  const pasteEnabled = dataset?.type !== 'i2i' && built;
  const packagePaste = useImagePasteMenu({
    label: '粘贴图片',
    onFiles: upload,
    disabled: !pasteEnabled,
    busy: busy === 'upload',
  });
  const resolvePackagePasteTarget = () => (pasteEnabled ? true : null);
  const handlePackagePasteEvent = (files: File[]) => packagePaste.acceptPasteFiles(files, 'event');
  useClipboardPasteListener({
    enabled: pasteEnabled,
    resolveTarget: resolvePackagePasteTarget,
    onPaste: handlePackagePasteEvent,
  });

  const openItem = (item: DatasetItem) => {
    setEditorItem(item);
    setCaption(item.caption || '');
  };

  if (dataset?.type === 'i2i') {
    return <I2iPackagePanel name={name} dataset={dataset} />;
  }

  return (
    <>
      <ProjectWorkspace
        name={name}
        stage="package"
        inspectorTitle="训练包控制台"
        inspectorEyebrow="PACKAGE"
        inspector={
          <div className={styles.inspector}>
            <InspectorSection>
              <span className={styles.inspectorLabel}>项目摘要</span>
              <div className={styles.projectFacts}>
                <div><span>名称</span><strong>{name}</strong></div>
                <div><span>图片</span><strong>{items.length}</strong></div>
                <div><span>已打标</span><strong>{captioned}</strong></div>
                <div><span>待同步</span><strong>{pendingCount}</strong></div>
                <div><span>触发词</span><strong>{dataset?.trigger || '—'}</strong></div>
                <div><span>最近同步</span><strong>{formatSyncTime(dataset)}</strong></div>
                <div><span>原始采集</span><strong>{dataset?.has_raw ? '保留' : '无'}</strong></div>
              </div>
            </InspectorSection>
            <InspectorSection>
              <span className={styles.inspectorLabel}>训练底座</span>
              <Select value={preset} onChange={(event) => setPreset(event.target.value)}>
                <option value="">不启用</option>
                {presetChoices.map((entry) => <option key={entry.id} value={entry.id}>{entry.label}</option>)}
              </Select>
              <p>几何整理与训练包都使用这个预设；它是 kohya 桶参数的来源。</p>
            </InspectorSection>
            <InspectorSection>
              <span className={styles.inspectorLabel}>产物</span>
              <div className={styles.artifactList}>
                <div><Icon name="package" size={14} /><span>train_network.toml</span></div>
                <div><Icon name="list" size={14} /><span>preflight.md / .json</span></div>
                <div><Icon name="folder" size={14} /><span>jpg + txt 成对文件</span></div>
              </div>
              <Button size="sm" icon="download" onClick={() => setExportOpen(true)}>导出 zip</Button>
            </InspectorSection>
            <InspectorSection>
              <span className={styles.inspectorLabel}>数据集操作</span>
              <div className={styles.stackButtons}>
                <Button size="sm" icon="refresh" onClick={() => setFetchOpen(true)}>补抓图片</Button>
                <Button size="sm" icon="refresh" onClick={() => setRebuildOpen(true)} disabled={!dataset?.has_raw}>重建数据集</Button>
                <Button size="sm" icon="upload" onClick={() => folderInput.current?.click()}>上传图片</Button>
                <Button size="sm" variant="danger" icon="trash" onClick={() => setDeleteOpen(true)}>删除数据集</Button>
              </div>
            </InspectorSection>
          </div>
        }
        commandBar={
          <CommandBar
            left={<span className={styles.barMeta}>{built ? '已组装' : '原始采集'} · {captioned}/{items.length} 已打标</span>}
            center={<span>{dataset?.trigger ? `触发词：${dataset.trigger}` : '未设置触发词'}</span>}
            progress={items.length ? captioned / items.length : 0}
            actions={
              <>
                <Button icon="refresh" onClick={normalize} disabled={!built || Boolean(busy) || !preset}>{busy === 'normalize' ? '整理中…' : '几何整理'}</Button>
                <Button icon="package" onClick={createPack} disabled={!built || Boolean(busy) || !preset}>{busy === 'pack' ? '生成中…' : '生成训练包'}</Button>
                <Button variant="accent" icon="play" onClick={() => navigate(`/project/${encodeURIComponent(name)}/train`)} disabled={!built}>进入训练</Button>
                <Button variant="primary" icon="download" onClick={() => setExportOpen(true)} disabled={!built}>导出 .zip</Button>
              </>
            }
          />
        }
      >
        <Page>
          <PageHeader
            kicker="PACKAGE / EXPORT"
            title="组装与导出"
            description="确认标注覆盖和训练桶结果，把成对图片与描述打包带走。危险操作只出现在这一页。"
            actions={
              <div className={styles.headerMeta}>
              <Badge tone={built && !needsRebuild && pendingCount === 0 ? 'accent' : 'warn'} dot>
                {built
                  ? pendingCount > 0
                    ? `${pendingCount} 张待同步`
                    : needsRebuild ? '待重建' : '训练包可用'
                  : '尚未组装'}
              </Badge>
              <span>{dataset?.trigger || '无触发词'}</span>
              </div>
            }
          />

          {!built ? (
            <div className={styles.unbuilt}>
              <EmptyState icon="folder" title={dataset ? '这是一份尚未组装完成的采集' : '正在读取项目'} action={dataset?.recoverable ? <Button variant="accent" onClick={() => setRecoverOpen(true)}>恢复组装</Button> : undefined}>
                原始图片仍在采集目录。恢复后会先进入审核，再打标并组装成数据集。也可以直接丢弃这份记录。
              </EmptyState>
              {dataset && <Button variant="danger" onClick={() => setDiscardOpen(true)}>丢弃采集记录</Button>}
            </div>
          ) : (
            <>
              <MetricGrid
                columns={4}
                items={[
                  { label: '图片', value: items.length },
                  { label: '已打标', value: captioned, tone: captioned === items.length ? 'accent' : 'warn' },
                  { label: '未打标', value: items.length - captioned, tone: items.length - captioned ? 'warn' : 'default' },
                  { label: '覆盖', value: `${items.length ? Math.round(captioned / items.length * 100) : 0}%`, tone: 'accent' },
                ]}
              />

              {needsRebuild && (
                <div className={styles.staleNotice}>
                  <div>
                    <strong>图像已变更，数据集待重建</strong>
                    <span>
                      {stalePixels > 0 ? `${stalePixels} 张像素已变更；` : ''}
                      {missingCount > 0 ? `${missingCount} 张原图已移出${rejectedRawCount ? `（其中 ${rejectedRawCount} 张在 _rejected/，可恢复）` : ''}；` : ''}
                      当前成对文件仍是旧内容；继续查看/导出/训练会使用旧副本，重建后才会同步最新像素与增删。
                    </span>
                  </div>
                  <Button size="sm" variant="accent" icon="refresh" onClick={() => setRebuildOpen(true)}>重建数据集</Button>
                </div>
              )}

              {pendingCount > 0 && (
                <div className={`${styles.staleNotice} ${styles.pendingNotice}`}>
                  <div>
                    <strong>{pendingCount} 张原图未同步</strong>
                    <span>这些图片仍在原始采集目录，导出 zip 不会包含；增量并入只追加新条目，保留现有编号、caption 和手工修改。</span>
                  </div>
                  <Button size="sm" variant="accent" icon="plus" onClick={() => void syncPending()} disabled={Boolean(busy)}>
                    {busy === 'sync' ? '并入中…' : '增量并入'}
                  </Button>
                </div>
              )}

              {report && (
                <div className={styles.reportBox}>
                  <div className={styles.reportHead}>
                    <span>{'status' in report ? `训练包 · ${report.status}` : '几何整理'}</span>
                    <button type="button" onClick={() => setReport(null)} aria-label="关闭报告">×</button>
                  </div>
                  <pre>{'status' in report ? packReportText(report) : normReportText(report)}</pre>
                </div>
              )}

              <div className={styles.datasetToolbar}>
                <div>
                  <span className={styles.inspectorLabel}>数据集内容</span>
                  <strong>{items.length} 张图片{pendingCount > 0 ? ` · ${pendingCount} 张待同步` : ''}</strong>
                </div>
                <div className={styles.toolbarActions}>
                  <Button icon="crop" onClick={() => navigate(`/project/${encodeURIComponent(name)}/curate`)} disabled={!dataset?.has_raw}>继续裁剪</Button>
                  <Button icon="upscale" onClick={() => navigate(`/project/${encodeURIComponent(name)}/upscale`)}>继续放大</Button>
                  <Button icon="caption" onClick={() => navigate(`/project/${encodeURIComponent(name)}/caption`)}>补打标</Button>
                  <Button variant="accent" icon="play" onClick={() => navigate(`/project/${encodeURIComponent(name)}/train`)}>进入训练</Button>
                </div>
              </div>

              <div className={styles.pasteArea} data-paste-area="package" onContextMenu={packagePaste.openPasteMenu}>
                {items.length === 0 ? (
                  <EmptyState icon="package" title="数据集里没有图片" />
                ) : (
                  <div className={styles.grid}>
                    {items.map((item, index) => (
                      <button type="button" className={styles.item} key={item.file} onClick={() => openItem(item)}>
                        <div className={styles.itemImage}>
                          <Thumbnail
                            src={item.effective_url || item.url}
                            thumb={source.thumbUrl(item.effective_url || item.url, dataset?.mtime)}
                            copySrc={item.effective_url || item.url}
                            alt={item.file}
                            fit="cover"
                          />
                          <span className={styles.itemIndex}>{String(index + 1).padStart(3, '0')}</span>
                          {item.effective_width && item.effective_height && (
                            <span className={styles.itemSize}>{item.effective_width} × {item.effective_height}</span>
                          )}
                          {item.stale && <span className={styles.itemStale}>高清待重建</span>}
                          {!item.captioned && <span className={styles.itemMissing}>未打标</span>}
                        </div>
                        <div className={styles.itemCaption}>{item.caption || '（空描述）'}</div>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </>
          )}
        </Page>
      </ProjectWorkspace>

      {packagePaste.menu}
      <input ref={folderInput} type="file" multiple accept={IMAGE_INPUT_ACCEPT} hidden onChange={(event) => {
        const { files, rejected } = readImageInputFiles(event.currentTarget);
        if (files.length) void upload(files);
        else if (rejected.length) pushToast({ message: NO_SUPPORTED_IMAGE_MESSAGE, tone: 'danger' });
      }} />

      <Modal
        open={Boolean(editorItem)}
        wide
        title={editorItem?.file || '图片标注'}
        onClose={() => setEditorItem(null)}
        footer={<><Button variant="danger" icon="trash" onClick={() => setDeleteItemOpen(true)}>删除图片</Button><Button icon="plus" onClick={duplicateItem} disabled={duplicating}>{duplicating ? '复制中…' : 'Duplicate'}</Button><Button onClick={() => setEditorItem(null)}>取消</Button><Button variant="primary" onClick={saveItemCaption} disabled={savingCaption}>保存修改</Button></>}
      >
        {editorItem && (
          <div className={styles.itemEditor}>
            <MediaViewport
              className={styles.editorImage}
              imageClassName={styles.editorImageThumb}
              src={editorItem.effective_url || editorItem.url}
              copySrc={editorItem.effective_url || editorItem.url}
              alt={editorItem.file}
              fit="contain"
              onLoad={editorSize.onLoad}
            >
              <span className={styles.imageResolution}>{formatResolution(editorSize.size)}</span>
            </MediaViewport>
            <div className={styles.editorForm}>
              <div className={styles.editorMeta}><Badge tone={editorItem.captioned ? 'accent' : 'warn'}>{editorItem.captioned ? '已打标' : '未打标'}</Badge>{editorItem.stale && <Badge tone="warn">高清图待重建</Badge>}<span>{editorItem.file}</span></div>
              <Field label="自然语言标注">
                <Textarea rows={8} value={caption} onChange={(event) => setCaption(event.target.value)} />
              </Field>
              {editorItem.tags.length > 0 && <div className={styles.tags}>{editorItem.tags.map((tag) => <span key={tag}>{tag}</span>)}</div>}
              <Button icon="sparkles" onClick={recaptionItem} disabled={savingCaption}>{savingCaption ? '处理中…' : '重新打标'}</Button>
            </div>
          </div>
        )}
      </Modal>

      <ConfirmDialog open={deleteItemOpen} title={`删除 ${editorItem?.file || ''}？`} message="图片和对应 .txt 会从数据集目录移除；若存在原始采集，对应原图会移入 _rejected/ 可恢复，数据集需重建。" confirmLabel="删除图片" dangerous onClose={() => setDeleteItemOpen(false)} onConfirm={deleteItem} />
      <ConfirmDialog open={rebuildOpen} title="按最佳衍生图重建？" message="数据集会按当前触发词与最佳像素（_hr > _norm > 原图）重新生成；直接上传到数据集目录或手工修改的文件会丢失。" confirmLabel="重建" onClose={() => setRebuildOpen(false)} onConfirm={rebuild} />
      <ConfirmDialog open={discardOpen} title="丢弃采集记录？" message="原始图片与当前记录都会被删除，此操作不可恢复。" confirmLabel="确认丢弃" dangerous onClose={() => setDiscardOpen(false)} onConfirm={discardRaw} />
      <ConfirmDialog
        open={deleteOpen}
        title={`删除数据集「${name}」？`}
        message="数据集目录会立即删除。原始采集记录可以保留，方便之后恢复。"
        confirmLabel="删除数据集"
        dangerous
        onClose={() => setDeleteOpen(false)}
        onConfirm={deleteDataset}
      >
        <Checkbox label="同时删除原始采集目录（不可恢复）" checked={deleteRaw} onChange={(event) => setDeleteRaw(event.target.checked)} />
      </ConfirmDialog>

      <Modal open={exportOpen} title="导出训练数据" onClose={() => setExportOpen(false)} footer={<><Button onClick={() => setExportOpen(false)}>取消</Button>{pendingCount > 0 && <Button icon="plus" onClick={() => void syncPending(true)} disabled={Boolean(busy)}>{busy === 'sync' ? '并入中…' : '先增量并入'}</Button>}<Button variant="primary" icon="download" onClick={exportZip}>{pendingCount > 0 ? '仍然下载 .zip' : '下载 .zip'}</Button></>}>
        <div className={styles.exportForm}>
          <p>默认按当前 caption 导出。可临时前置一个触发词；只修改 zip 内的副本，不动磁盘上的数据集。</p>
          {pendingCount > 0 && (
            <div className={styles.exportWarning}>
              <strong>{pendingCount} 张原图尚未同步</strong>
              <span>现在导出会缺少这些图片。建议先「增量并入」，只会追加新条目，不会重新编号。</span>
            </div>
          )}
          <Field label="导出触发词" hint="可留空">
            <Input value={exportTrigger} onChange={(event) => setExportTrigger(event.target.value)} placeholder={dataset?.trigger || '例如 miku'} />
          </Field>
        </div>
      </Modal>
      <Modal open={fetchOpen} title="补抓图片" onClose={() => setFetchOpen(false)} footer={<><Button onClick={() => setFetchOpen(false)}>取消</Button><Button variant="primary" onClick={refetch}>开始补抓</Button></>}>
        <div className={styles.exportForm}>
          <p>新图片会先进入审核，确认后追加到已有数据集；手工修改不会丢失。</p>
          <Field label="补抓数量"><Input type="number" min={1} max={500} value={fetchCount} onChange={(event) => setFetchCount(Number(event.target.value) || 1)} /></Field>
        </div>
      </Modal>
      <Modal open={recoverOpen} title="恢复采集记录" onClose={() => setRecoverOpen(false)} footer={<><Button onClick={() => setRecoverOpen(false)}>取消</Button><Button variant="primary" onClick={recover}>恢复并审核</Button></>}>
        <div className={styles.exportForm}>
          <p>已有图片会进入审核与打标流程。</p>
          <Field label="触发词" hint="可留空"><Input value={recoverTrigger} onChange={(event) => setRecoverTrigger(event.target.value)} /></Field>
        </div>
      </Modal>
    </>
  );
}

function formatSyncTime(dataset: DatasetDetail | undefined) {
  if (!dataset) return '—';
  if (dataset.last_sync) {
    const parsed = Date.parse(dataset.last_sync);
    if (Number.isFinite(parsed)) return formatDate(parsed / 1000);
  }
  return formatDate(dataset.mtime || 0);
}

interface NormReport { preset: string; long_edge_cap: number; normalized: number; unchanged: number; cached: number; failed: number; total: number; note?: string }

function normReportText(report: NormReport) {
  return [
    `preset: ${report.preset}`,
    `long edge cap: ${report.long_edge_cap}px`,
    `normalized: ${report.normalized}  unchanged: ${report.unchanged}  cached: ${report.cached}  failed: ${report.failed}`,
    `total: ${report.total}`,
    report.note || '',
  ].filter(Boolean).join('\n');
}

function packReportText(report: PackResponse) {
  return [
    `train_config: ${report.train_config}`,
    `preflight: ${report.status}`,
    `images: ${report.report?.images ?? '—'}`,
    `bucket crop median: ${((report.report?.bucket?.crop_median ?? 0) * 100).toFixed(1)}%`,
    `caption coverage: ${Math.round((report.report?.captions?.coverage ?? 0) * 100)}%`,
    ...(report.warnings || []).map((warning) => `warning: ${warning}`),
  ].join('\n');
}
