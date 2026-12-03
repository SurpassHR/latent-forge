import { useCallback, useEffect, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ReviewItem, ReviewSession } from '../../api/types';
import { useDataset, useJobs, usePresets } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { Badge, Button, EmptyState, Field, IconButton, Input, Loading, MetricGrid, Page, PageHeader, Progress, Select } from '@xmsthc/studio-ui';
import { InspectorSection } from '@xmsthc/studio-ui';
import { Icon } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import { ConfirmDialog, Modal } from '@xmsthc/studio-ui';
import { useToast } from '@xmsthc/studio-ui';
import { CropCanvas } from '../../components/CropCanvas';
import { LightboxImage } from '../../components/LightboxImage';
import { useStudioStore } from '../../store/studio';
import {
  aspectOfBox,
  bucketFit,
  maxCenteredBox,
  projectedSize,
  refitBoxAroundCenter,
  type CropBox,
} from '../../lib/crop';
import { canReopenReview, stageLabel } from '../../lib/project';
import { formatResolution, useImageSize } from '../../lib/image';
import styles from './CuratePage.module.css';

const ASPECTS = [
  { value: 1, label: '1:1 正方形' },
  { value: 0.8, label: '4:5 竖幅' },
  { value: 1.25, label: '5:4 横幅' },
  { value: 0.75, label: '3:4 竖幅' },
  { value: 1.333333, label: '4:3 横幅' },
  { value: 0.666667, label: '2:3 竖幅' },
  { value: 1.5, label: '3:2 横幅' },
  { value: 0.5625, label: '9:16 竖长' },
  { value: 1.777778, label: '16:9 横长' },
];

const RAW_IMAGE_FILE = /\.(jpe?g|png|webp)$/i;
const SKIP_LABEL: Record<string, string> = {
  'md5 duplicate': '重复',
  md5_duplicate: '重复',
  too_small: '文件过小',
  unreadable: '无法读取',
  not_image: '不是图片',
};

function rawImageFiles(files?: FileList | File[] | null): File[] {
  return (files ? Array.from(files) : []).filter((file) => RAW_IMAGE_FILE.test(file.name));
}

function skippedText(skipped: Record<string, number>): string {
  return Object.entries(skipped)
    .filter(([, count]) => count > 0)
    .map(([reason, count]) => `${SKIP_LABEL[reason] || reason} ${count}`)
    .join('、');
}

export function CuratePage() {
  const { name = '' } = useParams();
  const navigate = useWorkspaceNavigate();
  const source = useStudioSource();
  const client = useQueryClient();
  const jobsQuery = useJobs();
  const datasetQuery = useDataset(name);
  const presetsQuery = usePresets();
  const selection = useStudioStore((state) => state.selection);
  const selectOnly = useStudioStore((state) => state.selectOnly);
  const toggleSelection = useStudioStore((state) => state.toggleSelection);
  const clearSelection = useStudioStore((state) => state.clearSelection);
  const cropAspect = useStudioStore((state) => state.cropAspect);
  const setCropAspect = useStudioStore((state) => state.setCropAspect);
  const { pushToast } = useToast();
  const [mode, setMode] = useState<'grid' | 'crop'>('grid');
  const [activeFile, setActiveFile] = useState<string | null>(null);
  const [cropBox, setCropBox] = useState<CropBox>({ x: 0, y: 0, w: 1, h: 1 });
  const [previewItem, setPreviewItem] = useState<ReviewItem | null>(null);
  const previewSize = useImageSize(previewItem?.url || '', previewItem?.width, previewItem?.height);
  const [frameCount, setFrameCount] = useState(6);
  const [extracting, setExtracting] = useState(false);
  const [duplicating, setDuplicating] = useState<string | null>(null);
  const [finishing, setFinishing] = useState(false);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [refetchOpen, setRefetchOpen] = useState(false);
  const [parkOpen, setParkOpen] = useState(false);
  const [reopening, setReopening] = useState(false);
  const [importing, setImporting] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const importInput = useRef<HTMLInputElement>(null);
  const dragDepth = useRef(0);
  const job = jobsQuery.data?.find((entry) => entry.name === name && entry.status === 'review');
  const liveJob = jobsQuery.data?.find((entry) => entry.name === name && ['queued', 'running', 'review'].includes(entry.status));
  const rawMode = !job && Boolean(datasetQuery.data?.has_raw) && !liveJob;
  // Review batches can take extra images too (paste / drop / picker), like i2i.
  const canImport = rawMode || Boolean(job && job.status === 'review');
  const canReview = canReopenReview(datasetQuery.data, jobsQuery.data ?? []);
  const rawQuery = useQuery({
    queryKey: queryKeys.raw(name),
    queryFn: () => source.getRawListing(name),
    enabled: rawMode,
    retry: 0,
  });
  const reviewQuery = useQuery({
    queryKey: queryKeys.review(job?.id || ''),
    queryFn: () => source.getReview(job?.id as string),
    enabled: Boolean(job),
    refetchInterval: job ? 5_000 : false,
  });
  const review = reviewQuery.data;
  const rawItems: ReviewItem[] = (rawQuery.data?.items ?? []).filter((item) => item.media === 'image').map((item) => ({
    file: item.file,
    url: item.cropV && !item.url.startsWith('data:') ? `${item.url}?v=${item.cropV}` : item.url,
    media: 'image',
    source: 'dataset raw',
    width: item.width,
    height: item.height,
    cropped: item.cropped,
    src_size: item.src_size,
    rating: '',
    tags: [],
  }));
  const items = review?.items ?? rawItems;
  const activeItem = items.find((item) => item.file === activeFile) ?? items[0] ?? null;
  const activeIndex = activeItem ? items.findIndex((item) => item.file === activeItem.file) : -1;
  const rawPreset = rawQuery.data?.preset || '';
  const preset = presetsQuery.data?.presets.find((entry) => entry.id === (review?.preset || rawPreset));
  const rejected = review?.rejected ?? [];

  useEffect(() => {
    if (!review && !rawMode) return;
    clearSelection();
    setActiveFile(review?.items[0]?.file ?? rawItems[0]?.file ?? null);
  }, [clearSelection, job?.id, rawMode, review?.round]);

  useEffect(() => {
    if (items.length && !items.some((item) => item.file === activeFile)) {
      setActiveFile(items[0].file);
    }
  }, [activeFile, items]);

  useEffect(() => {
    if (!activeItem) return;
    const aspect = cropAspect || null;
    setCropBox(aspect && activeItem.width && activeItem.height
      ? maxCenteredBox(activeItem.width, activeItem.height, aspect)
      : { x: 0, y: 0, w: 1, h: 1 });
  }, [activeItem?.file, activeItem?.width, activeItem?.height]);

  useEffect(() => {
    if (!review || mode !== 'grid') return;
    const keydown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target?.matches('input, textarea, select, [contenteditable="true"]')) return;
      if (event.key === 'ArrowDown' || event.key.toLowerCase() === 'j') {
        event.preventDefault();
        const next = items[Math.min(items.length - 1, activeIndex + 1)];
        if (next) { setActiveFile(next.file); selectOnly(next.file, items.indexOf(next)); }
      } else if (event.key === 'ArrowUp' || event.key.toLowerCase() === 'k') {
        event.preventDefault();
        const next = items[Math.max(0, activeIndex - 1)];
        if (next) { setActiveFile(next.file); selectOnly(next.file, items.indexOf(next)); }
      } else if (event.key.toLowerCase() === 'x' && activeItem) {
        event.preventDefault();
        void exclude(selection.length ? selection : [activeItem.file]);
      } else if (event.key.toLowerCase() === 'c' && activeItem) {
        event.preventDefault();
        setActiveFile(activeItem.file);
        setMode('crop');
      } else if (event.key.toLowerCase() === 'd' && job && activeItem && activeItem.media === 'image') {
        event.preventDefault();
        void duplicateItem(activeItem);
      } else if (event.key === ' ' && activeItem) {
        event.preventDefault();
        setPreviewItem(activeItem);
      }
    };
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  });

  const importRawFiles = useCallback(async (
    files: File[],
    origin: 'picker' | 'drop' | 'paste',
  ) => {
    const images = rawImageFiles(files);
    if (!canImport || importing) return;
    if (!images.length) {
      pushToast({ message: '没有找到可导入的图片（jpg / png / webp）' });
      return;
    }
    setImporting(true);
    try {
      const result = await source.importRawImages(name, images, origin);
      await Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.raw(name) }),
        client.invalidateQueries({ queryKey: queryKeys.dataset(name) }),
        ...(job ? [client.invalidateQueries({ queryKey: queryKeys.review(job.id) })] : []),
      ]);
      const skipped = skippedText(result.skipped);
      if (result.imported) {
        pushToast({
          message: `已导入 ${result.imported} 张${skipped ? `，跳过 ${skipped}` : ''}${datasetQuery.data?.built ? '；数据集需重新组装' : ''}`,
          tone: 'success',
        });
      } else {
        pushToast({ message: skipped ? `没有新增图片：${skipped}` : '没有新增图片' });
      }
    } catch (error) {
      pushToast({
        message: error instanceof Error ? error.message : '导入图片失败',
        tone: 'danger',
      });
    } finally {
      setImporting(false);
    }
  }, [canImport, client, datasetQuery.data?.built, importing, job, name, pushToast, source]);

  useEffect(() => {
    if (!canImport) return;
    const onPaste = (event: ClipboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target?.closest('input, textarea, select, [contenteditable="true"]')) return;
      const images = rawImageFiles(event.clipboardData?.files);
      if (!images.length) return;
      event.preventDefault();
      void importRawFiles(images, 'paste');
    };
    window.addEventListener('paste', onPaste);
    return () => window.removeEventListener('paste', onPaste);
  }, [canImport, importRawFiles]);

  const updateReviewCache = (updater: (current: ReviewSession) => ReviewSession) => {
    if (!job) return;
    client.setQueryData<ReviewSession>(queryKeys.review(job.id), (current) => current ? updater(current) : current);
  };

  const duplicateItem = async (item: ReviewItem) => {
    if (!job || duplicating) return;
    setDuplicating(item.file);
    try {
      const result = await source.duplicateReviewItem(job.id, item.file);
      updateReviewCache((current) => ({
        ...current,
        items: [...current.items, result.item].sort((a, b) => a.file.localeCompare(b.file)),
      }));
      clearSelection();
      setActiveFile(result.item.file);
      if (result.dataset_item) {
        void Promise.all([
          client.invalidateQueries({ queryKey: queryKeys.dataset(name) }),
          client.invalidateQueries({ queryKey: queryKeys.datasets }),
        ]);
      }
      pushToast({
        message: `已复制 ${item.file} → ${result.item.file}（caption 已保留）`,
        tone: 'success',
      });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '复制失败', tone: 'danger' });
    } finally {
      setDuplicating(null);
    }
  };

  const exclude = async (files: string[]) => {
    if (!job || !review || !files.length) return;
    const unique = [...new Set(files)];
    const snapshot = review;
    updateReviewCache((current) => ({
      ...current,
      items: current.items.filter((item) => !unique.includes(item.file)),
      rejected: [...new Set([...current.rejected, ...unique])].sort(),
    }));
    clearSelection();
    try {
      await source.rejectFiles(job.id, unique);
      pushToast({
        message: `已排除 ${unique.length} 张，可补抓或撤销`,
        action: {
          label: '撤销',
          run: async () => {
            await source.restoreFiles(job.id, unique);
            await client.invalidateQueries({ queryKey: queryKeys.review(job.id) });
            pushToast({ message: `已恢复 ${unique.length} 张`, tone: 'success' });
          },
        },
        duration: 8000,
      });
    } catch (error) {
      client.setQueryData(queryKeys.review(job.id), snapshot);
      pushToast({ message: error instanceof Error ? error.message : '排除失败', tone: 'danger' });
    }
  };

  const restoreAll = async () => {
    if (!job || !rejected.length) return;
    try {
      await source.restoreFiles(job.id, rejected);
      await client.invalidateQueries({ queryKey: queryKeys.review(job.id) });
      pushToast({ message: `已恢复 ${rejected.length} 张`, tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '恢复失败', tone: 'danger' });
    }
  };

  const finishCrop = () => {
    navigate(`/project/${encodeURIComponent(name)}/crop`);
  };

  const approve = async () => {
    if (!job) return;
    setFinishing(true);
    try {
      await source.submitReview(job.id, 'approve');
      await Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.jobs }),
        client.invalidateQueries({ queryKey: queryKeys.datasets }),
        client.invalidateQueries({ queryKey: queryKeys.dataset(name) }),
      ]);
      navigate(`/project/${encodeURIComponent(name)}/upscale`);
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '确认失败', tone: 'danger' });
    } finally {
      setFinishing(false);
    }
  };

  const refetch = async () => {
    if (!job) return;
    setRefetchOpen(false);
    try {
      await source.submitReview(job.id, 'refetch');
      clearSelection();
      await client.invalidateQueries({ queryKey: queryKeys.jobs });
      pushToast({ message: '正在补抓替换，新批次会回到这里' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '补抓失败', tone: 'danger' });
    }
  };

  const reopenReview = async () => {
    if (!canReview || reopening) return;
    setReopening(true);
    try {
      await source.recoverDataset(name, datasetQuery.data?.trigger || '');
      await Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.jobs }),
        client.invalidateQueries({ queryKey: queryKeys.datasets }),
        client.invalidateQueries({ queryKey: queryKeys.dataset(name) }),
      ]);
      clearSelection();
      pushToast({ message: '已提交人工审核，正在装载这一批原图', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法提交人工审核', tone: 'danger' });
    } finally {
      setReopening(false);
    }
  };

  const park = async () => {
    if (!job) return;
    setParkOpen(false);
    try {
      await source.parkJob(job.id);
      await client.invalidateQueries({ queryKey: queryKeys.jobs });
      pushToast({ message: '批次已暂存，可从数据集库继续审核', tone: 'success' });
      navigate('/library');
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '暂存失败', tone: 'danger' });
    }
  };

  const cancel = async () => {
    if (!job) return;
    setCancelOpen(false);
    try {
      await source.cancelJob(job.id);
      await Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.jobs }),
        client.invalidateQueries({ queryKey: queryKeys.datasets }),
      ]);
      navigate('/library');
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法放弃任务', tone: 'danger' });
    }
  };

  const setPreset = async (value: string) => {
    if (!job) return;
    try {
      await source.setReviewPreset(job.id, value);
      updateReviewCache((current) => ({ ...current, preset: value }));
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '无法修改训练底座', tone: 'danger' });
    }
  };

  const saveCrop = async (advance: boolean) => {
    if ((!job && !rawMode) || !activeItem || !activeItem.width || !activeItem.height) return;
    try {
      const result = job
        ? await source.cropReviewItem(job.id, activeItem.file, cropBox)
        : await source.cropRawItem(name, activeItem.file, cropBox);
      if (job) {
        updateReviewCache((current) => ({
          ...current,
          items: current.items.map((item) => item.file === activeItem.file ? {
            ...item,
            width: result.size[0],
            height: result.size[1],
            cropped: true,
            src_size: result.orig_size,
            url: `${item.url.split('?')[0]}?v=${Date.now()}`,
          } : item),
        }));
      } else {
        await client.invalidateQueries({ queryKey: queryKeys.raw(name) });
        await client.invalidateQueries({ queryKey: queryKeys.dataset(name) });
      }
      if (advance) nextItem();
      pushToast({ message: `已裁剪 ${activeItem.file} · ${result.size[0]}×${result.size[1]}`, tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '裁剪保存失败', tone: 'danger' });
    }
  };

  const restoreCrop = async () => {
    if ((!job && !rawMode) || !activeItem) return;
    try {
      if (job) {
        await source.restoreReviewCrop(job.id, activeItem.file);
        await client.invalidateQueries({ queryKey: queryKeys.review(job.id) });
      } else {
        await source.restoreRawCrop(name, activeItem.file);
        await client.invalidateQueries({ queryKey: queryKeys.raw(name) });
        await client.invalidateQueries({ queryKey: queryKeys.dataset(name) });
      }
      pushToast({ message: '已恢复原图', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '恢复失败', tone: 'danger' });
    }
  };

  const nextItem = () => {
    const next = items[Math.min(items.length - 1, activeIndex + 1)];
    if (next) setActiveFile(next.file);
  };

  const openCrop = (item: ReviewItem) => {
    setActiveFile(item.file);
    setMode('crop');
  };

  const toggleItem = (item: ReviewItem, index: number) => {
    setActiveFile(item.file);
    toggleSelection(item.file, index, items.map((entry) => entry.file), true, false);
  };

  const extractFrames = async () => {
    if (!job || !previewItem) return;
    setExtracting(true);
    try {
      const frames = await source.extractEvenFrames(job.id, previewItem.file, frameCount);
      await client.invalidateQueries({ queryKey: queryKeys.review(job.id) });
      setPreviewItem(null);
      pushToast({ message: `已提取 ${frames.length} 帧进入审核`, tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '取帧失败', tone: 'danger' });
    } finally {
      setExtracting(false);
    }
  };

  const viewItems = items;
  const allRejected = review && items.length === 0 && rejected.length > 0;
  const cropProjected = activeItem ? projectedSize(cropBox, activeItem.width, activeItem.height) : [0, 0] as [number, number];
  const cropBucket = activeItem && preset ? bucketFit(cropProjected[0], cropProjected[1], preset) : null;
  const cropRatio = activeItem ? aspectOfBox(cropBox, activeItem.width, activeItem.height) : 0;

  const dragHasFiles = (event: React.DragEvent<HTMLElement>) => (
    Array.from(event.dataTransfer.types).includes('Files')
  );
  const onDragEnter = (event: React.DragEvent<HTMLDivElement>) => {
    if (!canImport || !dragHasFiles(event)) return;
    event.preventDefault();
    dragDepth.current += 1;
    setDragActive(true);
  };
  const onDragOver = (event: React.DragEvent<HTMLDivElement>) => {
    if (!canImport || !dragHasFiles(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'copy';
  };
  const onDragLeave = (event: React.DragEvent<HTMLDivElement>) => {
    if (!canImport || !dragHasFiles(event)) return;
    event.preventDefault();
    dragDepth.current = Math.max(0, dragDepth.current - 1);
    if (dragDepth.current === 0) setDragActive(false);
  };
  const onDrop = (event: React.DragEvent<HTMLDivElement>) => {
    if (!canImport || !dragHasFiles(event)) return;
    event.preventDefault();
    dragDepth.current = 0;
    setDragActive(false);
    const images = rawImageFiles(event.dataTransfer.files);
    if (images.length) void importRawFiles(images, 'drop');
    else pushToast({ message: '拖入的文件里没有图片（jpg / png / webp）' });
  };

  const inspector = mode === 'crop' && activeItem ? (
    <CropInspector
      item={activeItem}
      presetId={review?.preset || rawPreset}
      presets={presetsQuery.data?.presets ?? []}
      cropAspect={cropAspect}
      projected={cropProjected}
      bucket={cropBucket}
      ratio={cropRatio}
      onAspect={(value) => {
        setCropAspect(value);
        setCropBox(maxCenteredBox(activeItem.width, activeItem.height, value));
      }}
      onRefit={() => setCropBox(refitBoxAroundCenter(cropBox, activeItem.width, activeItem.height, cropAspect))}
      onRestore={activeItem.cropped ? restoreCrop : undefined}
    />
  ) : (
    <CurateInspector
      review={review}
      rawMode={rawMode}
      activeItem={activeItem}
      presetId={review?.preset || rawPreset}
      presets={presetsQuery.data?.presets ?? []}
      rejected={rejected}
      onPreset={setPreset}
      onRestoreAll={restoreAll}
      onCrop={() => activeItem && openCrop(activeItem)}
      onPreview={() => activeItem && setPreviewItem(activeItem)}
      onReject={() => activeItem && void exclude([activeItem.file])}
      onDuplicate={() => activeItem && void duplicateItem(activeItem)}
      duplicating={Boolean(activeItem && duplicating === activeItem.file)}
      onRefetch={() => setRefetchOpen(true)}
      onPark={() => setParkOpen(true)}
      onCancel={() => setCancelOpen(true)}
      canRefetch={Boolean(review?.can_refetch)}
    />
  );

  return (
    <>
      <ProjectWorkspace
        name={name}
        stage="curate"
        inspectorTitle={mode === 'crop' ? '裁剪设置' : '审核检查器'}
        inspectorEyebrow={mode === 'crop' ? 'CROP' : 'CURATE'}
        inspector={inspector}
        commandBar={
          <CommandBar
            left={
              <span className={styles.barSelection}>
                {mode === 'crop' ? `${activeIndex + 1} / ${items.length}` : selection.length ? `已选 ${selection.length} 张` : activeItem ? `当前 ${activeIndex + 1} / ${items.length}` : '等待素材'}
              </span>
            }
            center={review ? `第 ${review.round + 1} 轮 · ${liveJob?.stage === 'crop' ? '等待裁剪' : review.crop_done ? '已审核' : '审核中'}${rejected.length ? ` · 已排除 ${rejected.length}` : ''}` : rawMode ? `数据集原图 · ${items.length} 张` : liveJob ? stageLabel(liveJob.stage) : '暂无审核任务'}
            progress={review ? (review.crop_done ? 0.72 : 0.32) : liveJob?.progress}
            actions={
              mode === 'crop' ? (
                <>
                  <Button size="sm" icon="chevron-left" onClick={() => {
                    const previous = items[Math.max(0, activeIndex - 1)];
                    if (previous) setActiveFile(previous.file);
                  }}>上一张</Button>
                  <Button size="sm" onClick={nextItem}>跳过 / 下一张</Button>
                  <Button size="sm" variant="primary" onClick={() => saveCrop(false)} disabled={!activeItem}>保存裁剪</Button>
                  <Button size="sm" variant="accent" onClick={() => saveCrop(true)} disabled={!activeItem}>保存并下一张</Button>
                  <Button size="sm" variant="quiet" onClick={() => setMode('grid')}>查看联系表</Button>
                </>
              ) : rawMode ? (
                <>
                  <Button icon="grid" onClick={() => setMode('grid')}>联系表</Button>
                  {canReview
                    ? <Button variant="primary" icon="restore" onClick={reopenReview} disabled={reopening}>{reopening ? '正在提交…' : '提交人工审核'}</Button>
                    : <Button variant="accent" icon="package" onClick={() => navigate(`/project/${encodeURIComponent(name)}/package`)}>去组装</Button>}
                </>
              ) : review ? (
                <>
                  <Button icon="grid" onClick={() => setMode('grid')}>联系表</Button>
                  {selection.length > 0 && <Button variant="quiet" onClick={clearSelection}>清空选择</Button>}
                  {selection.length > 0 && <Button variant="danger" icon="reject" onClick={() => void exclude(selection)}>排除 {selection.length}</Button>}
                  {liveJob?.stage === 'crop'
                    ? <Button variant="accent" icon="crop" onClick={finishCrop}>
                        {review.upscale ? '去裁剪' : '去裁剪（未启用放大）'}
                      </Button>
                    : <Button variant="accent" icon="check" onClick={approve} disabled={finishing}>
                        {review.upscale ? '完成审核，去放大' : '完成审核，直接去裁剪'}
                      </Button>}
                </>
              ) : liveJob ? (
                <Button variant="primary" icon="refresh" onClick={() => client.invalidateQueries({ queryKey: queryKeys.review(liveJob.id) })}>刷新进度</Button>
              ) : null
            }
          />
        }
      >
        <Page
          onDragEnter={onDragEnter}
          onDragOver={onDragOver}
          onDragLeave={onDragLeave}
          onDrop={onDrop}
        >
          <PageHeader
            kicker="CURATE / REVIEW"
            title="审核"
            description={rawMode
                ? canReview
                  ? '这批采集还没有经过人工审核。先在联系表里排除不要的图，再提交人工审核。'
                  : '在联系表里检查数据集原图；裁剪与放大在后续阶段完成。'
                : review && !review.upscale
                  ? '先在联系表里排除不要的图。这个批次没有启用 SeedVR2 放大，确认后会直接进入裁剪门；不需要裁剪时可在裁剪页标记完成。'
                  : '先在联系表里排除不要的图。确认后进入 SeedVR2 放大，再单独裁剪放大图。'}
            actions={
              <div className={styles.headerStatus}>
              {review && (
                <>
                  <Badge tone="accent" dot>人工审核</Badge>
                  <span className={styles.count}><b>{items.length}</b> 张待审核</span>
                  {rejected.length > 0 && <span className={styles.rejectedCount}>{rejected.length} 张已排除</span>}
                </>
              )}
              {rawMode && (
                <>
                  <Badge tone="accent" dot>数据集原图</Badge>
                  <span className={styles.count}><b>{items.length}</b> 张原图</span>
                </>
              )}
              {canImport && (
                <>
                  <span className={styles.importHint}>支持拖入 / ⌘V 粘贴</span>
                  <Button icon="upload" onClick={() => importInput.current?.click()} disabled={importing}>
                    {importing ? '导入中…' : '导入图片'}
                  </Button>
                </>
              )}
              <div className={styles.viewToggle}>
                <button type="button" className={mode === 'grid' ? styles.viewActive : ''} onClick={() => setMode('grid')}><Icon name="grid" size={14} />联系表</button>
              </div>
              </div>
            }
          />

          {canImport && dragActive && (
            <div className={styles.dropOverlay} role="status" aria-live="polite">
              <div className={styles.dropCard}>
                <Icon name="upload" size={30} />
                <strong>松开导入图片</strong>
                <span>JPG / PNG / WebP · 自动去重并按文件名冲突编号</span>
              </div>
            </div>
          )}

          {reviewQuery.isLoading && job ? (
            <Loading label="正在加载审核批次…" />
          ) : reviewQuery.isError ? (
            <EmptyState icon="warning" title="无法读取审核批次" action={<Button onClick={() => reviewQuery.refetch()}>重试</Button>}>
              {reviewQuery.error instanceof Error ? reviewQuery.error.message : '服务端没有返回审核数据。'}
            </EmptyState>
          ) : rawMode && rawQuery.isLoading ? (
            <Loading label="正在读取数据集原图…" />
          ) : rawMode && rawQuery.isError ? (
            <EmptyState icon="warning" title="无法读取原图" action={<Button onClick={() => rawQuery.refetch()}>重试</Button>}>
              {rawQuery.error instanceof Error ? rawQuery.error.message : '数据集没有可裁剪的原图。'}
            </EmptyState>
          ) : !job && !rawMode ? (
            <NoReview
              running={liveJob}
              onRefresh={() => jobsQuery.refetch()}
              onContinue={liveJob && liveJob.stage !== 'fetch'
                ? () => navigate(`/project/${encodeURIComponent(name)}/${liveJob.stage === 'build' ? 'package' : liveJob.stage === 'crop' ? 'crop' : liveJob.stage === 'upscale' ? 'upscale' : 'caption'}`)
                : undefined}
              onCaption={() => navigate(`/project/${encodeURIComponent(name)}/caption`)}
            />
          ) : allRejected ? (
            <EmptyState
              icon="reject"
              title="这一轮没有保留的素材"
              action={<Button variant="accent" icon="refresh" onClick={() => setRefetchOpen(true)}>补抓替换</Button>}
            >
              可以补回已排除的数量，或者放弃本轮任务。被排除的文件仍在 `_rejected/`。
            </EmptyState>
          ) : mode === 'crop' && activeItem ? (
            <div className={styles.cropWorkspace}>
              <div className={styles.cropCanvas}>
                <CropCanvas
                  src={activeItem.url}
                  width={activeItem.width}
                  height={activeItem.height}
                  box={cropBox}
                  aspect={cropAspect || null}
                  onChange={setCropBox}
                  alt={activeItem.file}
                />
              </div>
              <Filmstrip items={viewItems} activeFile={activeItem.file} onSelect={setActiveFile} rejected={rejected} onRestore={restoreAll} />
            </div>
          ) : (
            <div className={styles.gridWrap}>
              <div className={styles.grid}>
                {items.map((item, index) => (
                  <ReviewTile
                    key={item.file}
                    jobId={job?.id}
                    item={item}
                    selected={selection.includes(item.file)}
                    active={item.file === activeItem?.file}
                    onToggle={() => toggleItem(item, index)}
                    onPreview={() => setPreviewItem(item)}
                    onCrop={() => openCrop(item)}
                    onReject={() => void exclude([item.file])}
                    onDuplicate={() => void duplicateItem(item)}
                    duplicating={duplicating === item.file}
                    canReject={Boolean(job)}
                    canDuplicate={Boolean(job) && item.media === 'image'}
                  />
                ))}
              </div>
              {items.length === 0 && (
                <EmptyState icon="curate" title="本批素材已清空" />
              )}
            </div>
          )}
        </Page>
      </ProjectWorkspace>

      <Modal
        open={Boolean(previewItem)}
        wide
        title={previewItem ? `${previewItem.source} · ${previewItem.file}` : '预览'}
        footer={previewItem && job && previewItem.media === 'image' ? (
          <>
            <Button onClick={() => setPreviewItem(null)}>关闭</Button>
            <Button
              variant="primary"
              icon="plus"
              onClick={() => void duplicateItem(previewItem)}
              disabled={duplicating === previewItem.file}
            >
              {duplicating === previewItem.file ? '复制中…' : 'Duplicate 图片'}
            </Button>
          </>
        ) : undefined}
        onClose={() => setPreviewItem(null)}
      >
        {previewItem && (
          <div className={styles.preview}>
            <div className={styles.previewMedia}>
              {previewItem.media === 'video' ? (
                <video src={previewItem.url} poster={`/api/jobs/${encodeURIComponent(job?.id || '')}/review/${encodeURIComponent(previewItem.file)}/thumb`} controls autoPlay playsInline onLoadedMetadata={previewSize.onVideoMetadata} />
              ) : (
                <img src={previewItem.url} alt={previewItem.file} onLoad={previewSize.onLoad} />
              )}
              <span className={styles.previewResolution}>{formatResolution(previewSize.size)}</span>
            </div>
            <div className={styles.previewMeta}>
              <div><span>尺寸</span><strong>{previewItem.width} × {previewItem.height}</strong></div>
              <div><span>来源</span><strong>{previewItem.source || '未知'}</strong></div>
              <div><span>分级</span><strong>{previewItem.rating || '—'}</strong></div>
              <div className={styles.previewTags}>{previewItem.tags.map((tag) => <span key={tag}>{tag}</span>)}</div>
              {previewItem.media === 'video' && (
                <div className={styles.frameExtract}>
                  <Field label="服务器匀速取帧" hint="浏览器无法播放时可用" htmlFor="review-frame-count">
                    <div className={styles.frameRow}>
                      <Input id="review-frame-count" type="number" min={1} max={16} value={frameCount} onChange={(event) => setFrameCount(Number(event.target.value) || 1)} />
                      <Button variant="accent" onClick={extractFrames} disabled={extracting}>{extracting ? '取帧中…' : '提取帧'}</Button>
                    </div>
                  </Field>
                </div>
              )}
            </div>
          </div>
        )}
      </Modal>

      <ConfirmDialog
        open={refetchOpen}
        title="补抓替换？"
        message={`将补回已排除的 ${rejected.length} 张，并补齐目标数量；新批次会重新要求完成裁剪。`}
        confirmLabel="开始补抓"
        onClose={() => setRefetchOpen(false)}
        onConfirm={refetch}
      />
      <ConfirmDialog open={parkOpen} title="暂存这一批？" message="图片、审核进度和裁剪结果都会保留，可从数据集库继续审核。" confirmLabel="暂存" onClose={() => setParkOpen(false)} onConfirm={park} />
      <ConfirmDialog open={cancelOpen} title="放弃这个采集任务？" message="已抓取的原图会留在磁盘上，但本轮不会再自动进入打标。" confirmLabel="放弃任务" dangerous onClose={() => setCancelOpen(false)} onConfirm={cancel} />
      <input
        ref={importInput}
        type="file"
        multiple
        hidden
        accept="image/jpeg,image/png,image/webp"
        onChange={(event) => {
          const images = rawImageFiles(event.currentTarget.files);
          event.currentTarget.value = '';
          if (images.length) void importRawFiles(images, 'picker');
        }}
      />
    </>
  );
}

function ReviewTile({
  jobId,
  item,
  selected,
  active,
  onToggle,
  onPreview,
  onCrop,
  onReject,
  onDuplicate,
  duplicating = false,
  canReject = true,
  canDuplicate = true,
}: {
  jobId?: string;
  item: ReviewItem;
  selected: boolean;
  active: boolean;
  onToggle: () => void;
  onPreview: () => void;
  onCrop: () => void;
  onReject: () => void;
  onDuplicate: () => void;
  duplicating?: boolean;
  canReject?: boolean;
  canDuplicate?: boolean;
}) {
  const source = useStudioSource();
  const thumb = item.media === 'video'
    ? `/api/jobs/${encodeURIComponent(jobId || '')}/review/${encodeURIComponent(item.file)}/thumb`
    : item.url;
  return (
    <article className={`${styles.tile} ${selected ? styles.tileSelected : ''} ${active ? styles.tileActive : ''}`}>
      {item.media === 'video' ? (
        <button type="button" className={styles.tileImage} aria-label={`预览 ${item.file}`} onClick={onPreview}>
          <img src={thumb} alt="" loading="lazy" onError={(event) => { (event.currentTarget as HTMLImageElement).style.display = 'none'; }} />
          <span className={styles.videoFallback}><Icon name="play" size={24} /></span>
        </button>
      ) : (
        <LightboxImage
          src={item.url}
          thumb={source.thumbUrl(item.url)}
          alt={item.file}
          className={styles.tileImage}
        />
      )}
      <span className={styles.tileTop}>
        <button
          type="button"
          className={styles.selectDot}
          aria-label={selected ? `取消选择 ${item.file}` : `选择 ${item.file}`}
          aria-pressed={selected}
          onClick={onToggle}
        >
          {selected ? <Icon name="check" size={10} /> : null}
        </button>
        {item.cropped && <Badge tone="accent">已裁</Badge>}
        {item.media === 'video' && <Badge>视频</Badge>}
      </span>
      <span className={styles.tileActions}>
        {canDuplicate && <IconButton icon="plus" label={duplicating ? '复制中' : 'Duplicate'} onClick={onDuplicate} disabled={duplicating} />}
        <IconButton icon="zoom" label="预览" onClick={onPreview} />
        {item.media === 'image' && <IconButton icon="crop" label="裁剪" onClick={onCrop} />}
        {canReject && <IconButton icon="reject" label="排除" onClick={onReject} />}
      </span>
      <div className={styles.tileMeta}>
        <span>{item.width}×{item.height}</span>
        <span>{item.source}</span>
      </div>
    </article>
  );
}

function CurateInspector({
  review,
  rawMode = false,
  activeItem,
  presetId,
  presets,
  rejected,
  onPreset,
  onRestoreAll,
  onCrop,
  onPreview,
  onReject,
  onDuplicate,
  duplicating = false,
  onRefetch,
  onPark,
  onCancel,
  canRefetch,
}: {
  review?: ReviewSession;
  rawMode?: boolean;
  activeItem: ReviewItem | null;
  presetId: string;
  presets: Array<{ id: string; label: string; note: string }>;
  rejected: string[];
  onPreset: (value: string) => void;
  onRestoreAll: () => void;
  onCrop: () => void;
  onPreview: () => void;
  onReject: () => void;
  onDuplicate: () => void;
  duplicating?: boolean;
  onRefetch: () => void;
  onPark: () => void;
  onCancel: () => void;
  canRefetch: boolean;
}) {
  const source = useStudioSource();
  return (
    <div className={styles.inspector}>
      {activeItem ? (
        <InspectorSection>
          <span className={styles.inspectorLabel}>当前素材</span>
          <div className={styles.currentItem}>
            <div className={styles.currentImage}>
              {activeItem.media === 'video' ? <Icon name="play" size={22} /> : <img src={source.thumbUrl(activeItem.url)} alt="" loading="lazy" decoding="async" />}
            </div>
            <div>
              <strong>{activeItem.file}</strong>
              <span>{activeItem.width} × {activeItem.height} · {activeItem.source}</span>
              <div className={styles.inlineBadges}>
                {activeItem.cropped && <Badge tone="accent">已裁剪</Badge>}
                {activeItem.media === 'video' && <Badge>视频</Badge>}
              </div>
            </div>
          </div>
          <div className={styles.inspectorActions}>
            {!rawMode && activeItem.media === 'image' && (
              <Button size="sm" icon="plus" onClick={onDuplicate} disabled={duplicating}>
                {duplicating ? '复制中…' : 'Duplicate'}
              </Button>
            )}
            <Button size="sm" icon="zoom" onClick={onPreview}>预览</Button>
            {activeItem.media === 'image' && <Button size="sm" icon="crop" onClick={onCrop}>裁剪</Button>}
            {!rawMode && <Button size="sm" variant="danger" icon="reject" onClick={onReject}>排除</Button>}
          </div>
          {activeItem.tags.length > 0 && (
            <div className={styles.tags}>{activeItem.tags.map((tag) => <span key={tag}>{tag}</span>)}</div>
          )}
        </InspectorSection>
      ) : (
        <InspectorSection>
          <span className={styles.inspectorLabel}>当前素材</span>
          <p className={styles.muted}>在联系表里选择一张图片。</p>
        </InspectorSection>
      )}

      <InspectorSection>
        <span className={styles.inspectorLabel}>训练底座</span>
        {rawMode ? (
          <div className={styles.rawPreset}>{presets.find((entry) => entry.id === presetId)?.label || '不启用'}</div>
        ) : (
          <Select value={presetId} onChange={(event) => onPreset(event.target.value)}>
            <option value="">不启用</option>
            {presets.map((entry) => <option key={entry.id} value={entry.id}>{entry.label}</option>)}
          </Select>
        )}
        <p className={styles.inspectorHint}>决定裁剪进桶估算、几何整理和 kohya 桶参数。补抓后仍沿用这里的选择。</p>
      </InspectorSection>

      {!rawMode && <InspectorSection>
        <span className={styles.inspectorLabel}>批次控制</span>
        <div className={styles.stackButtons}>
          {rejected.length > 0 && <Button size="sm" icon="restore" onClick={onRestoreAll}>恢复全部已排除 ({rejected.length})</Button>}
          {canRefetch && <Button size="sm" icon="refresh" onClick={onRefetch}>补抓替换</Button>}
          <Button size="sm" onClick={onPark}>暂存，稍后处理</Button>
          <Button size="sm" variant="danger" icon="trash" onClick={onCancel}>放弃任务</Button>
        </div>
      </InspectorSection>}

      {review && !rawMode && (
        <InspectorSection>
          <span className={styles.inspectorLabel}>本批状态</span>
          <MetricGrid
            columns={2}
            items={[
              { label: '轮次', value: review.round + 1 },
              { label: '待审核', value: review.items.length },
              { label: '已排除', value: rejected.length, tone: rejected.length ? 'warn' : 'default' },
              { label: '裁剪遍', value: review.crop_done ? '完成' : '待完成', tone: review.crop_done ? 'accent' : 'default' },
            ]}
          />
        </InspectorSection>
      )}

      <div className={styles.shortcuts}>
        <span><kbd>J</kbd><kbd>K</kbd> 移动</span>
        <span><kbd>X</kbd> 排除</span>
        {!rawMode && <span><kbd>D</kbd> Duplicate</span>}
        <span><kbd>C</kbd> 裁剪</span>
        <span><kbd>Space</kbd> 预览</span>
        <span><kbd>Shift</kbd><kbd>⌘</kbd> 连选</span>
        <span><kbd>圆点</kbd> 多选</span>
      </div>
    </div>
  );
}

function CropInspector({
  item,
  presetId,
  presets,
  cropAspect,
  projected,
  bucket,
  ratio,
  onAspect,
  onRefit,
  onRestore,
}: {
  item: ReviewItem;
  presetId: string;
  presets: Array<{ id: string; label: string }>;
  cropAspect: number;
  projected: [number, number];
  bucket: { width: number; height: number; crop: number; upscaled: boolean } | null;
  ratio: number;
  onAspect: (value: number) => void;
  onRefit: () => void;
  onRestore?: () => void;
}) {
  const source = useStudioSource();
  const preset = presets.find((entry) => entry.id === presetId);
  return (
    <div className={styles.inspector}>
      <InspectorSection>
        <span className={styles.inspectorLabel}>当前图片</span>
        <div className={styles.currentItem}>
          <div className={styles.currentImage}><img src={source.thumbUrl(item.url)} alt="" loading="lazy" decoding="async" /></div>
          <div>
            <strong>{item.file}</strong>
            <span>{item.width} × {item.height}</span>
            {item.src_size && <span>原图 {item.src_size[0]} × {item.src_size[1]}</span>}
          </div>
        </div>
      </InspectorSection>
      <InspectorSection>
        <span className={styles.inspectorLabel}>裁剪比例</span>
        <Select value={String(cropAspect)} onChange={(event) => onAspect(Number(event.target.value))}>
          {ASPECTS.map((entry) => <option key={entry.value} value={entry.value}>{entry.label}</option>)}
        </Select>
        <Button size="sm" onClick={onRefit}>以当前中心重新适配</Button>
        <div className={styles.cropReadout}>
          <div><span>裁剪后</span><strong>{projected[0]} × {projected[1]}</strong></div>
          <div><span>画幅</span><strong>{ratio.toFixed(3)}</strong></div>
          {bucket && <div><span>进桶</span><strong>{bucket.width} × {bucket.height}</strong></div>}
          {bucket && <div><span>预计再裁</span><strong>{(bucket.crop * 100).toFixed(1)}%</strong></div>}
          {bucket?.upscaled && <div className={styles.cropWarning}><span>注</span><strong>该桶会先放大</strong></div>}
        </div>
        {!preset && <p className={styles.inspectorHint}>未选择训练底座，只显示像素尺寸，不计算训练桶。</p>}
      </InspectorSection>
      <InspectorSection>
        <span className={styles.inspectorLabel}>操作</span>
        <div className={styles.stackButtons}>
          {onRestore && <Button size="sm" icon="restore" onClick={onRestore}>恢复原图</Button>}
          <span className={styles.muted}>拖动框体移动，拖四角缩放。原图保存在 `_original/`，随时可恢复。</span>
        </div>
      </InspectorSection>
    </div>
  );
}

function NoReview({
  running,
  onRefresh,
  onContinue,
  onCaption,
}: {
  running?: { stage: string; progress: number; status: string };
  onRefresh: () => void;
  onContinue?: () => void;
  onCaption: () => void;
}) {
  if (running) {
    const stage = stageLabel(running.stage as never);
    const title = running.stage === 'fetch' ? '采集还在进行' : `正在${stage}`;
    return (
      <div className={styles.waiting}>
        <div className={styles.sonarLarge} />
        <span className={styles.kicker}>PROCESSING</span>
        <h2>{title}</h2>
        <p>当前阶段：{stage}。这一页不会自动跳走；可以刷新状态，或直接前往正在运行的阶段。</p>
        <Progress value={running.progress} />
        <span className={styles.waitingPercent}>{Math.round(running.progress * 100)}%</span>
        <div className={styles.waitingActions}>
          <Button icon="refresh" onClick={onRefresh}>刷新状态</Button>
          {onContinue && running.stage !== 'fetch' && <Button variant="accent" onClick={onContinue}>前往{stage}</Button>}
        </div>
      </div>
    );
  }
  return (
    <EmptyState icon="curate" title="当前没有待审核批次">
      <p>采集完成并停在审核门禁时会出现在这里。</p>
      <button type="button" className={styles.textLink} onClick={onCaption}>已有数据集？直接去打标 →</button>
    </EmptyState>
  );
}

function Filmstrip({
  items,
  activeFile,
  onSelect,
  rejected,
  onRestore,
}: {
  items: ReviewItem[];
  activeFile: string;
  onSelect: (file: string) => void;
  rejected: string[];
  onRestore: () => void;
}) {
  const source = useStudioSource();
  return (
    <div className={styles.filmstrip}>
      <div className={styles.filmstripScroll}>
        {items.map((item, index) => (
          <button
            type="button"
            key={item.file}
            className={`${styles.filmThumb} ${item.file === activeFile ? styles.filmActive : ''}`}
            onClick={() => onSelect(item.file)}
            title={item.file}
          >
            {item.media === 'video' ? <span><Icon name="play" size={14} /></span> : <img src={source.thumbUrl(item.url)} alt="" loading="lazy" decoding="async" />}
            <small>{String(index + 1).padStart(2, '0')}</small>
            {item.cropped && <i><Icon name="check" size={9} /></i>}
          </button>
        ))}
      </div>
      {rejected.length > 0 && (
        <button type="button" className={styles.restoreStrip} onClick={onRestore}>
          <Icon name="restore" size={13} />
          已排除 {rejected.length} 张 · 撤销全部
        </button>
      )}
    </div>
  );
}
