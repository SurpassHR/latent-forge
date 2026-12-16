import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { RawListing, ReviewFolder, ReviewFoldersState, ReviewItem, ReviewSession } from '../../api/types';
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
import { useClipboardPasteListener, useImagePasteMenu } from '../../components/ImagePasteMenu';
import { MediaViewport } from '../../components/MediaPreview';
import { Thumbnail } from '../../components/Thumbnail';
import { useStudioStore } from '../../store/studio';
import {
  aspectOfBox,
  bucketFit,
  CROP_ASPECT_GROUPS,
  normalizeCropAspectSetting,
  projectedSize,
  refitBoxAroundCenter,
  resolveCropAspect,
  type CropAspectEntry,
  type CropAspectSetting,
  type CropBox,
} from '../../lib/crop';
import { canReopenReview, stageLabel } from '../../lib/project';
import { formatResolution, useImageSize } from '../../lib/image';
import {
  DRAG_NO_IMAGE_MESSAGE,
  IMAGE_INPUT_ACCEPT,
  NO_SUPPORTED_IMAGE_MESSAGE,
  filterSupportedImages,
  imageFilesFromDataTransfer,
  readImageInputFiles,
} from '../../lib/clipboard';
import styles from './CuratePage.module.css';

const REVIEW_DRAG_MIME = 'application/x-latent-forge-review-files';
const SKIP_LABEL: Record<string, string> = {
  'md5 duplicate': '重复',
  md5_duplicate: '重复',
  too_small: '文件过小',
  unreadable: '无法读取',
  not_image: '不是图片',
};

type FolderDialogState =
  | { mode: 'create' }
  | { mode: 'rename'; folder: ReviewFolder }
  | null;

function skippedText(skipped: Record<string, number>): string {
  return Object.entries(skipped)
    .filter(([, count]) => count > 0)
    .map(([reason, count]) => `${SKIP_LABEL[reason] || reason} ${count}`)
    .join('、');
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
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
  const selectMany = useStudioStore((state) => state.selectMany);
  const toggleSelection = useStudioStore((state) => state.toggleSelection);
  const clearSelection = useStudioStore((state) => state.clearSelection);
  const storedCropAspect = useStudioStore((state) => state.cropAspect);
  const cropAspect = normalizeCropAspectSetting(storedCropAspect);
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
  const [folderFilter, setFolderFilter] = useState('all');
  const [folderDialog, setFolderDialog] = useState<FolderDialogState>(null);
  const [folderName, setFolderName] = useState('');
  const [folderBusy, setFolderBusy] = useState(false);
  const [folderToDelete, setFolderToDelete] = useState<ReviewFolder | null>(null);
  const [folderDropTarget, setFolderDropTarget] = useState<string | null>(null);
  const [movingItems, setMovingItems] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [exportDir, setExportDir] = useState('~/Downloads');
  const [exportBusy, setExportBusy] = useState<'zip' | 'directory' | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const importInput = useRef<HTMLInputElement>(null);
  const dragDepth = useRef(0);
  const job = jobsQuery.data?.find((entry) => entry.name === name && entry.status === 'review');
  const liveJob = jobsQuery.data?.find((entry) => entry.name === name && ['queued', 'running', 'review'].includes(entry.status));
  // Raw images remain editable even while a fetch/caption job is running and
  // after assembly. A review job keeps its own round controls; everything
  // else uses the durable raw collection.
  const rawMode = !job && Boolean(datasetQuery.data?.has_raw);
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
  const foldersQuery = useQuery({
    queryKey: queryKeys.reviewFolders(name),
    queryFn: () => source.getReviewFolders(name),
    enabled: Boolean(name),
    retry: 0,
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
  const allItems = review?.items ?? rawItems;
  const folderState = foldersQuery.data;
  const folderIds = useMemo(
    () => new Set((folderState?.folders ?? []).map((folder) => folder.id)),
    [folderState?.folders],
  );
  const folderById = useMemo(
    () => new Map((folderState?.folders ?? []).map((folder) => [folder.id, folder])),
    [folderState?.folders],
  );
  const itemFolderId = (file: string): string | null => {
    const folderId = folderState?.assignments[file] || '';
    return folderId && folderIds.has(folderId) ? folderId : null;
  };
  const items = useMemo(() => allItems.filter((item) => {
    if (folderFilter === 'all') return true;
    const assigned = itemFolderId(item.file);
    return folderFilter === 'unfiled' ? assigned === null : assigned === folderFilter;
  }), [allItems, folderFilter, folderState?.assignments, folderIds]);
  const activeItem = items.find((item) => item.file === activeFile) ?? items[0] ?? null;
  const activeIndex = activeItem ? items.findIndex((item) => item.file === activeItem.file) : -1;
  const cropResolution = resolveCropAspect(cropAspect, activeItem?.width ?? 0, activeItem?.height ?? 0);
  const selectableImages = items.filter((item) => item.media === 'image');
  const selectedImages = selection
    .map((file) => allItems.find((item) => item.file === file))
    .filter((item): item is ReviewItem => Boolean(item && item.media === 'image'));
  const allImagesSelected = selectableImages.length > 0
    && selectableImages.every((item) => selection.includes(item.file));
  const rawPreset = rawQuery.data?.preset || '';
  const preset = presetsQuery.data?.presets.find((entry) => entry.id === (review?.preset || rawPreset));
  const rejected = rawMode ? (rawQuery.data?.rejected ?? []) : (review?.rejected ?? []);
  const folderCounts = useMemo(() => {
    const counts = new Map<string, number>();
    let unfiled = 0;
    for (const item of allItems) {
      const assigned = itemFolderId(item.file);
      if (assigned) counts.set(assigned, (counts.get(assigned) ?? 0) + 1);
      else unfiled += 1;
    }
    return { counts, unfiled, total: allItems.length };
  }, [allItems, folderState?.assignments, folderIds]);

  useEffect(() => {
    if (!review && !rawMode) return;
    clearSelection();
    setActiveFile(allItems[0]?.file ?? null);
  }, [clearSelection, job?.id, rawMode, review?.round]);

  useEffect(() => {
    clearSelection();
  }, [clearSelection, folderFilter]);

  useEffect(() => {
    setFolderFilter('all');
    setFolderDialog(null);
    setFolderToDelete(null);
  }, [name]);

  useEffect(() => {
    if (folderState && folderFilter !== 'all' && folderFilter !== 'unfiled'
      && !folderIds.has(folderFilter)) {
      setFolderFilter('all');
    }
  }, [folderFilter, folderIds, folderState]);

  useEffect(() => {
    if (items.length && !items.some((item) => item.file === activeFile)) {
      setActiveFile(items[0].file);
    }
  }, [activeFile, items]);

  useEffect(() => {
    if (!activeItem) return;
    setCropBox(resolveCropAspect(cropAspect, activeItem.width, activeItem.height).box);
  }, [activeItem?.file, activeItem?.width, activeItem?.height, cropAspect]);

  useEffect(() => {
    if (exportOpen && selectedImages.length === 0) setExportOpen(false);
  }, [exportOpen, selectedImages.length]);

  useEffect(() => {
    if ((!review && !rawMode) || mode !== 'grid') return;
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
    const images = filterSupportedImages(files);
    if (!canImport || importing) return;
    if (!images.length) {
      pushToast({ message: NO_SUPPORTED_IMAGE_MESSAGE });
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
          message: `已导入 ${result.imported} 张${skipped ? `，跳过 ${skipped}` : ''}${datasetQuery.data?.built
            ? job
              ? '；本批次确认后会增量并入数据集'
              : '；数据集已组装，可到「组装与导出」页增量并入（无需全量重建）'
            : ''}`,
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

  const pasteRawImages = useCallback((files: File[]) => importRawFiles(files, 'paste'), [importRawFiles]);
  const resolveCuratePasteTarget = useCallback(() => true, []);
  const pasteMenu = useImagePasteMenu({
    label: '粘贴图片',
    onFiles: pasteRawImages,
    disabled: !canImport,
    busy: importing,
  });
  const handleCuratePasteEvent = useCallback(
    (files: File[]) => pasteMenu.acceptPasteFiles(files, 'event'),
    [pasteMenu.acceptPasteFiles],
  );
  useClipboardPasteListener({
    enabled: canImport,
    resolveTarget: resolveCuratePasteTarget,
    onPaste: handleCuratePasteEvent,
  });

  const updateReviewCache = (updater: (current: ReviewSession) => ReviewSession) => {
    if (!job) return;
    client.setQueryData<ReviewSession>(queryKeys.review(job.id), (current) => current ? updater(current) : current);
  };

  const applyFolderState = (next: ReviewFoldersState) => {
    client.setQueryData(queryKeys.reviewFolders(name), next);
  };

  const openCreateFolder = () => {
    setFolderName('');
    setFolderDialog({ mode: 'create' });
  };

  const openRenameFolder = (folder: ReviewFolder) => {
    setFolderName(folder.name);
    setFolderDialog({ mode: 'rename', folder });
  };

  const saveFolder = async () => {
    if (!folderDialog || folderBusy) return;
    const value = folderName.trim();
    if (!value) return;
    setFolderBusy(true);
    try {
      const next = folderDialog.mode === 'create'
        ? await source.createReviewFolder(name, value)
        : await source.renameReviewFolder(name, folderDialog.folder.id, value);
      applyFolderState(next);
      setFolderDialog(null);
      setFolderName('');
      pushToast({
        message: folderDialog.mode === 'create'
          ? `已新建虚拟文件夹「${value}」` : `已重命名为「${value}」`,
        tone: 'success',
      });
    } catch (error) {
      pushToast({
        message: error instanceof Error ? error.message : '无法保存文件夹',
        tone: 'danger',
      });
    } finally {
      setFolderBusy(false);
    }
  };

  const deleteFolder = async () => {
    if (!folderToDelete || folderBusy) return;
    const target = folderToDelete;
    setFolderBusy(true);
    try {
      const next = await source.deleteReviewFolder(name, target.id);
      applyFolderState(next);
      setFolderToDelete(null);
      if (folderFilter === target.id) setFolderFilter('all');
      clearSelection();
      pushToast({
        message: `已删除文件夹「${target.name}」，图片仍在原处并回到未分组`,
        tone: 'success',
      });
    } catch (error) {
      pushToast({
        message: error instanceof Error ? error.message : '无法删除文件夹',
        tone: 'danger',
      });
    } finally {
      setFolderBusy(false);
    }
  };

  const moveItemsToFolder = async (files: string[], folderId: string | null) => {
    if (!files.length || movingItems) return;
    const unique = [...new Set(files)];
    setMovingItems(true);
    try {
      const next = await source.moveReviewItems(name, unique, folderId);
      applyFolderState(next);
      clearSelection();
      const label = folderId && folderId !== 'unfiled'
        ? folderById.get(folderId)?.name
        : null;
      pushToast({
        message: label ? `已将 ${unique.length} 张移入「${label}」`
          : `已将 ${unique.length} 张移出文件夹`,
        tone: 'success',
      });
    } catch (error) {
      pushToast({
        message: error instanceof Error ? error.message : '移动失败',
        tone: 'danger',
      });
    } finally {
      setMovingItems(false);
      setFolderDropTarget(null);
    }
  };

  const batchMove = (folderId: string) => {
    if (!selection.length) return;
    void moveItemsToFolder(selection, folderId === 'unfiled' ? null : folderId);
  };

  const beginItemDrag = (file: string, event: React.DragEvent<HTMLElement>) => {
    const files = selection.includes(file) ? selection : [file];
    event.dataTransfer.setData(REVIEW_DRAG_MIME, JSON.stringify(files));
    event.dataTransfer.effectAllowed = 'move';
  };

  const hasReviewDrag = (event: React.DragEvent<HTMLElement>) => (
    Array.from(event.dataTransfer.types).includes(REVIEW_DRAG_MIME)
  );

  const onFolderDragOver = (folderId: string | null, event: React.DragEvent<HTMLElement>) => {
    if (!hasReviewDrag(event) || movingItems) return;
    event.preventDefault();
    event.stopPropagation();
    event.dataTransfer.dropEffect = 'move';
    setFolderDropTarget(folderId ?? 'unfiled');
  };

  const onFolderDrop = (folderId: string | null, event: React.DragEvent<HTMLElement>) => {
    if (!hasReviewDrag(event) || movingItems) return;
    event.preventDefault();
    event.stopPropagation();
    setFolderDropTarget(null);
    try {
      const files = JSON.parse(event.dataTransfer.getData(REVIEW_DRAG_MIME));
      if (Array.isArray(files) && files.every((file) => typeof file === 'string')) {
        void moveItemsToFolder(files, folderId);
      }
    } catch {
      // Ignore malformed drag payloads from outside the app.
    }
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
      void client.invalidateQueries({ queryKey: queryKeys.reviewFolders(name) });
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

  const invalidateRaw = async () => {
    await Promise.all([
      client.invalidateQueries({ queryKey: queryKeys.raw(name) }),
      client.invalidateQueries({ queryKey: queryKeys.dataset(name) }),
      client.invalidateQueries({ queryKey: queryKeys.datasets }),
    ]);
  };

  const updateRawCache = (updater: (current: RawListing) => RawListing) => {
    client.setQueryData<RawListing>(queryKeys.raw(name), (current) => current ? updater(current) : current);
  };

  const exclude = async (files: string[]) => {
    if (!files.length) return;
    if (rawMode) {
      const unique = [...new Set(files)];
      const snapshot = client.getQueryData<RawListing>(queryKeys.raw(name));
      updateRawCache((current) => ({
        ...current,
        items: current.items.filter((item) => !unique.includes(item.file)),
        rejected: [...new Set([...current.rejected, ...unique])].sort(),
        rejected_count: new Set([...current.rejected, ...unique]).size,
      }));
      clearSelection();
      try {
        const result = await source.rejectRawFiles(name, unique);
        await invalidateRaw();
        const changed = result.changed ?? unique;
        if (changed.length) {
          pushToast({
            message: `已排除 ${changed.length} 张（移入 _rejected/，可撤销；下游需重新裁剪/组装）`,
            action: {
              label: '撤销',
              run: async () => {
                try {
                  await source.restoreRawFiles(name, changed);
                  await invalidateRaw();
                  pushToast({ message: `已恢复 ${changed.length} 张`, tone: 'success' });
                } catch (error) {
                  pushToast({ message: error instanceof Error ? error.message : '恢复失败', tone: 'danger' });
                }
              },
            },
            duration: 8000,
          });
        } else {
          pushToast({ message: `${unique.length} 张已在排除列表中，无需重复移动` });
        }
      } catch (error) {
        if (snapshot) client.setQueryData(queryKeys.raw(name), snapshot);
        pushToast({ message: error instanceof Error ? error.message : '排除失败', tone: 'danger' });
      }
      return;
    }
    if (!job || !review) return;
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
    if (!rejected.length) return;
    try {
      if (rawMode) {
        await source.restoreRawFiles(name, rejected);
        await invalidateRaw();
      } else if (job) {
        await source.restoreFiles(job.id, rejected);
        await client.invalidateQueries({ queryKey: queryKeys.review(job.id) });
      } else {
        return;
      }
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

  const toggleAllImages = () => {
    if (allImagesSelected) {
      clearSelection();
      return;
    }
    selectMany(selectableImages.map((item) => item.file));
    if (selectableImages[0]) setActiveFile(selectableImages[0].file);
  };

  const openExport = () => {
    if (!selectedImages.length) return;
    setExportError(null);
    setExportOpen(true);
  };

  const exportZip = async () => {
    if (!selectedImages.length || exportBusy) return;
    setExportBusy('zip');
    setExportError(null);
    try {
      const result = await source.exportReviewZip(
        name, selectedImages.map((item) => item.file), job?.id,
      );
      downloadBlob(result.blob, result.filename);
      setExportOpen(false);
      pushToast({ message: `已开始下载 ${selectedImages.length} 张图片的 zip`, tone: 'success' });
    } catch (error) {
      const message = error instanceof Error ? error.message : '导出 zip 失败';
      setExportError(message);
      pushToast({ message, tone: 'danger' });
    } finally {
      setExportBusy(null);
    }
  };

  const exportDirectory = async () => {
    const target = exportDir.trim();
    if (!target || !selectedImages.length || exportBusy) return;
    setExportBusy('directory');
    setExportError(null);
    try {
      const result = await source.exportReviewDirectory(
        name, selectedImages.map((item) => item.file), target, job?.id,
      );
      setExportOpen(false);
      pushToast({
        message: `已导出 ${result.count} 张图片到 ${result.path}（含 manifest.json）`,
        tone: 'success',
        duration: 10000,
      });
    } catch (error) {
      const message = error instanceof Error ? error.message : '导出到目录失败';
      setExportError(message);
      pushToast({ message, tone: 'danger' });
    } finally {
      setExportBusy(null);
    }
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
  const allRejected = Boolean(review || rawMode) && items.length === 0 && rejected.length > 0;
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
    const images = imageFilesFromDataTransfer(event.dataTransfer);
    if (images.length) void importRawFiles(images, 'drop');
    else pushToast({ message: DRAG_NO_IMAGE_MESSAGE });
  };

  const inspector = mode === 'crop' && activeItem ? (
    <CropInspector
      item={activeItem}
      presetId={review?.preset || rawPreset}
      presets={presetsQuery.data?.presets ?? []}
      cropAspect={cropAspect}
      autoMatch={cropResolution.mode === 'auto' ? cropResolution.entry : null}
      aspectLocked={Boolean(cropResolution.aspect)}
      projected={cropProjected}
      bucket={cropBucket}
      ratio={cropRatio}
      onAspect={(value) => {
        setCropAspect(value);
        setCropBox(resolveCropAspect(value, activeItem.width, activeItem.height).box);
      }}
      onRefit={() => cropResolution.aspect
        && setCropBox(refitBoxAroundCenter(cropBox, activeItem.width, activeItem.height, cropResolution.aspect))}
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
            center={review ? `第 ${review.round + 1} 轮 · ${liveJob?.stage === 'crop' ? '等待裁剪' : review.crop_done ? '已审核' : '审核中'}${rejected.length ? ` · 已排除 ${rejected.length}` : ''}` : rawMode ? `数据集原图 · ${items.length} 张${rejected.length ? ` · 已排除 ${rejected.length}` : ''}${liveJob ? ` · ${stageLabel(liveJob.stage)}` : ''}` : liveJob ? stageLabel(liveJob.stage) : '暂无审核任务'}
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
                  {selectableImages.length > 0 && (
                    <Button variant="quiet" icon="check" onClick={toggleAllImages} title="全选当前视图中的图片">
                      {allImagesSelected ? '取消全选' : '全选'}
                    </Button>
                  )}
                  {selectedImages.length > 0 && (
                    <Button icon="download" onClick={openExport}>导出所选 ({selectedImages.length})</Button>
                  )}
                  {selection.length > 0 && <Button variant="quiet" onClick={clearSelection}>清空选择</Button>}
                  {selection.length > 0 && <Button variant="danger" icon="reject" onClick={() => void exclude(selection)}>排除 {selection.length}</Button>}
                  {canReview
                    ? <Button variant="primary" icon="restore" onClick={reopenReview} disabled={reopening}>{reopening ? '正在提交…' : '提交人工审核'}</Button>
                    : <Button variant="accent" icon="package" onClick={() => navigate(`/project/${encodeURIComponent(name)}/package`)}>去组装</Button>}
                </>
              ) : review ? (
                <>
                  <Button icon="grid" onClick={() => setMode('grid')}>联系表</Button>
                  {selectableImages.length > 0 && (
                    <Button variant="quiet" icon="check" onClick={toggleAllImages} title="全选当前视图中的图片">
                      {allImagesSelected ? '取消全选' : '全选'}
                    </Button>
                  )}
                  {selectedImages.length > 0 && (
                    <Button icon="download" onClick={openExport}>导出所选 ({selectedImages.length})</Button>
                  )}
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
                  ? '这批采集还没有经过人工审核。可随时排除或恢复图片（移入 _rejected/），再提交人工审核。'
                  : '在联系表里检查、导入、排除或恢复数据集原图；图像变更后下游裁剪/放大/打标与已组装数据集会提示重新处理。'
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
                  {rejected.length > 0 && <span className={styles.rejectedCount}>{rejected.length} 张已排除</span>}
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

          <div className={styles.reviewLayout}>
            <ReviewFolderRail
              folders={folderState?.folders ?? []}
              counts={folderCounts.counts}
              total={folderCounts.total}
              unfiled={folderCounts.unfiled}
              filter={folderFilter}
              selectionCount={selection.length}
              dropTarget={folderDropTarget}
              moving={movingItems}
              loading={foldersQuery.isLoading}
              degraded={Boolean(folderState?.degraded)}
              error={foldersQuery.isError
                ? '分组元数据暂不可用；图片仍会按未分组显示，审核与导出不受影响。'
                : null}
              onFilter={(folderId) => {
                setFolderFilter(folderId);
                setMode('grid');
              }}
              onCreate={openCreateFolder}
              onRename={openRenameFolder}
              onDelete={setFolderToDelete}
              onBatchMove={batchMove}
              onDragOverFolder={onFolderDragOver}
              onDropFolder={onFolderDrop}
              onDragLeaveFolder={() => setFolderDropTarget(null)}
            />

            <div className={styles.reviewMain} data-paste-area="curate" onContextMenu={pasteMenu.openPasteMenu}>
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
              title={rawMode ? '原图已全部排除' : '这一轮没有保留的素材'}
              action={rawMode
                ? <Button variant="accent" icon="restore" onClick={() => void restoreAll()}>恢复全部已排除 ({rejected.length})</Button>
                : <Button variant="accent" icon="refresh" onClick={() => setRefetchOpen(true)}>补抓替换</Button>}
            >
              {rawMode
                ? '被排除的原图仍在 `_rejected/`，可随时恢复；下游数据集不会自动覆盖，需重新组装。'
                : '可以补回已排除的数量，或者放弃本轮任务。被排除的文件仍在 `_rejected/`。'}
            </EmptyState>
          ) : mode === 'crop' && activeItem ? (
            <div className={styles.cropWorkspace}>
              <div className={styles.cropCanvas}>
                <CropCanvas
                  src={activeItem.url}
                  width={activeItem.width}
                  height={activeItem.height}
                  box={cropBox}
                  aspect={cropResolution.aspect}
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
                    onDragStart={(event) => beginItemDrag(item.file, event)}
                    onDragEnd={() => setFolderDropTarget(null)}
                    duplicating={duplicating === item.file}
                    canReject={Boolean(job) || rawMode}
                    canDuplicate={Boolean(job) && item.media === 'image'}
                  />
                ))}
              </div>
              {items.length === 0 && (
                <EmptyState icon="folder" title={folderFilter === 'all' ? '本批素材已清空' : '这个文件夹里没有图片'}>
                  {folderFilter !== 'all' && '可以把选中的图片拖到左侧文件夹，或切换回「全部图片」。'}
                </EmptyState>
              )}
            </div>
          )}
            </div>
          </div>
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
            {previewItem.media === 'video' ? (
              <div className={`${styles.previewMedia} ${styles.previewVideo}`}>
                <video src={previewItem.url} poster={`/api/jobs/${encodeURIComponent(job?.id || '')}/review/${encodeURIComponent(previewItem.file)}/thumb`} controls autoPlay playsInline onLoadedMetadata={previewSize.onVideoMetadata} />
                <span className={styles.previewResolution}>{formatResolution(previewSize.size)}</span>
              </div>
            ) : (
              <MediaViewport
                className={styles.previewMedia}
                imageClassName={styles.previewImage}
                src={previewItem.url}
                copySrc={previewItem.url}
                alt={previewItem.file}
                fit="contain"
                onLoad={previewSize.onLoad}
              >
                <span className={styles.previewResolution}>{formatResolution(previewSize.size)}</span>
              </MediaViewport>
            )}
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

      <Modal
        open={exportOpen}
        title={`导出所选图片 · ${selectedImages.length} 张`}
        onClose={() => { if (!exportBusy) setExportOpen(false); }}
        footer={<Button onClick={() => setExportOpen(false)} disabled={Boolean(exportBusy)}>取消</Button>}
      >
        <div className={styles.exportDialog}>
          <p className={styles.exportLead}>
            只导出当前选中的图片，保持原文件名；虚拟文件夹仅用于审核整理，不会进入导出目录。
          </p>
          <div className={styles.exportOption}>
            <div>
              <strong>压缩包</strong>
              <span>下载一个扁平 `.zip`，不包含视频、caption 或审核分组。</span>
            </div>
            <Button
              variant="primary"
              icon="download"
              onClick={() => void exportZip()}
              disabled={Boolean(exportBusy)}
            >
              {exportBusy === 'zip' ? '打包中…' : '导出压缩包'}
            </Button>
          </div>
          <div className={styles.exportOption}>
            <div>
              <strong>本机目录</strong>
              <span>服务端会在目标下新建带时间戳的子目录，写入图片和 `manifest.json`；已有归档不会覆盖。</span>
            </div>
            <div className={styles.exportDirectoryRow}>
              <Input
                aria-label="导出目录"
                value={exportDir}
                placeholder="例如 ~/Downloads 或 /Volumes/素材/review"
                onChange={(event) => setExportDir(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' && exportDir.trim()) void exportDirectory();
                }}
              />
              <Button
                icon="folder"
                onClick={() => void exportDirectory()}
                disabled={Boolean(exportBusy) || !exportDir.trim()}
              >
                {exportBusy === 'directory' ? '写入中…' : '导出到目录'}
              </Button>
            </div>
          </div>
          {exportError && <p className={styles.exportError} role="alert">{exportError}</p>}
        </div>
      </Modal>

      <Modal
        open={Boolean(folderDialog)}
        title={folderDialog?.mode === 'rename' ? '重命名虚拟文件夹' : '新建虚拟文件夹'}
        onClose={() => { if (!folderBusy) setFolderDialog(null); }}
        footer={(
          <>
            <Button onClick={() => setFolderDialog(null)} disabled={folderBusy}>取消</Button>
            <Button
              variant="primary"
              icon="check"
              onClick={() => void saveFolder()}
              disabled={folderBusy || !folderName.trim()}
            >
              {folderBusy ? '保存中…' : folderDialog?.mode === 'rename' ? '保存名称' : '创建'}
            </Button>
          </>
        )}
      >
        <Field
          label="文件夹名称"
          hint="允许中文和空格；只显示在审核侧，绝不会写入归档路径。"
        >
          <Input
            autoFocus
            maxLength={160}
            value={folderName}
            placeholder="例如：角色近景 / 待复核"
            onChange={(event) => setFolderName(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && folderName.trim()) void saveFolder();
            }}
          />
        </Field>
      </Modal>

      <ConfirmDialog
        open={Boolean(folderToDelete)}
        title={folderToDelete ? `删除文件夹「${folderToDelete.name}」？` : '删除文件夹？'}
        message="只会解除分组，不会删除任何图片或 caption。图片会回到「未分组」。"
        confirmLabel="删除文件夹"
        dangerous
        onClose={() => setFolderToDelete(null)}
        onConfirm={() => void deleteFolder()}
      />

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
        accept={IMAGE_INPUT_ACCEPT}
        onChange={(event) => {
          const { files: images, rejected } = readImageInputFiles(event.currentTarget);
          if (images.length) void importRawFiles(images, 'picker');
          else if (rejected.length) pushToast({ message: NO_SUPPORTED_IMAGE_MESSAGE });
        }}
      />
      {pasteMenu.menu}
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
  onDragStart,
  onDragEnd,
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
  onDragStart: (event: React.DragEvent<HTMLElement>) => void;
  onDragEnd: () => void;
  duplicating?: boolean;
  canReject?: boolean;
  canDuplicate?: boolean;
}) {
  const source = useStudioSource();
  const previewUrl = item.media === 'video'
    ? `/api/jobs/${encodeURIComponent(jobId || '')}/review/${encodeURIComponent(item.file)}/thumb`
    : source.thumbUrl(item.url);
  return (
    <article
      className={`${styles.tile} ${selected ? styles.tileSelected : ''} ${active ? styles.tileActive : ''}`}
      data-testid={`review-tile-${item.file}`}
      data-paste-ignore
      draggable
      onDragStart={onDragStart}
      onDragEnd={onDragEnd}
    >
      <button
        type="button"
        className={styles.tileImage}
        aria-label={selected ? `取消选中 ${item.file}` : `选中 ${item.file}`}
        aria-pressed={selected}
        onClick={onToggle}
      >
        <Thumbnail
          src={item.url}
          thumb={previewUrl}
          copySrc={item.media === 'video' ? previewUrl : item.url}
          alt=""
          fit="cover"
          media={item.media}
          hideOnError={item.media === 'video'}
        />
        {item.media === 'video' && <span className={styles.videoFallback}><Icon name="play" size={24} /></span>}
      </button>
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

function ReviewFolderRail({
  folders,
  counts,
  total,
  unfiled,
  filter,
  selectionCount,
  dropTarget,
  moving = false,
  loading = false,
  degraded = false,
  error = null,
  onFilter,
  onCreate,
  onRename,
  onDelete,
  onBatchMove,
  onDragOverFolder,
  onDropFolder,
  onDragLeaveFolder,
}: {
  folders: ReviewFolder[];
  counts: Map<string, number>;
  total: number;
  unfiled: number;
  filter: string;
  selectionCount: number;
  dropTarget: string | null;
  moving?: boolean;
  loading?: boolean;
  degraded?: boolean;
  error?: string | null;
  onFilter: (folderId: string) => void;
  onCreate: () => void;
  onRename: (folder: ReviewFolder) => void;
  onDelete: (folder: ReviewFolder) => void;
  onBatchMove: (folderId: string) => void;
  onDragOverFolder: (folderId: string | null, event: React.DragEvent<HTMLElement>) => void;
  onDropFolder: (folderId: string | null, event: React.DragEvent<HTMLElement>) => void;
  onDragLeaveFolder: () => void;
}) {
  const folderRow = (folder: ReviewFolder) => {
    const count = counts.get(folder.id) ?? 0;
    return (
      <div
        key={folder.id}
        className={`${styles.folderRow} ${filter === folder.id ? styles.folderRowActive : ''} ${dropTarget === folder.id ? styles.folderRowDrop : ''}`}
        data-testid={`review-folder-${folder.id}`}
        onDragOver={(event) => onDragOverFolder(folder.id, event)}
        onDragLeave={onDragLeaveFolder}
        onDrop={(event) => onDropFolder(folder.id, event)}
      >
        <button
          type="button"
          className={styles.folderFilter}
          aria-pressed={filter === folder.id}
          aria-label={`${folder.name}，${count} 张`}
          onClick={() => onFilter(folder.id)}
        >
          <Icon name="folder" size={14} />
          <span className={styles.folderName}>{folder.name}</span>
          <span className={styles.folderCount}>{count}</span>
        </button>
        <span className={styles.folderActions}>
          <IconButton
            size="sm"
            icon="settings"
            label={`重命名文件夹 ${folder.name}`}
            onClick={() => onRename(folder)}
          />
          <IconButton
            size="sm"
            icon="trash"
            label={`删除文件夹 ${folder.name}`}
            onClick={() => onDelete(folder)}
          />
        </span>
      </div>
    );
  };

  return (
    <aside className={styles.folderRail} aria-label="虚拟文件夹">
      <div className={styles.folderRailHead}>
        <div>
          <span className={styles.folderEyebrow}>VIRTUAL FOLDERS</span>
          <strong>审核分组</strong>
        </div>
        <IconButton icon="plus" label="新建虚拟文件夹" onClick={onCreate} />
      </div>
      <p className={styles.folderHint}>只整理审核视图；导出始终平铺，不创建真实目录。</p>

      <div className={styles.folderList}>
        <button
          type="button"
          className={`${styles.folderAll} ${filter === 'all' ? styles.folderRowActive : ''}`}
          aria-pressed={filter === 'all'}
          onClick={() => onFilter('all')}
        >
          <Icon name="grid" size={14} />
          <span>全部图片</span>
          <span className={styles.folderCount}>{total}</span>
        </button>

        <div
          className={`${styles.folderRow} ${styles.unfiledRow} ${filter === 'unfiled' ? styles.folderRowActive : ''} ${dropTarget === 'unfiled' ? styles.folderRowDrop : ''}`}
          onDragOver={(event) => onDragOverFolder(null, event)}
          onDragLeave={onDragLeaveFolder}
          onDrop={(event) => onDropFolder(null, event)}
        >
          <button
            type="button"
            className={styles.folderFilter}
            aria-pressed={filter === 'unfiled'}
            aria-label={`未分组 (Unfiled)，${unfiled} 张`}
            onClick={() => onFilter('unfiled')}
          >
            <Icon name="folder" size={14} />
            <span className={styles.folderName}>未分组 <small>(Unfiled)</small></span>
            <span className={styles.folderCount}>{unfiled}</span>
          </button>
        </div>

        {loading && <span className={styles.folderLoading}>读取分组…</span>}
        {folders.map(folderRow)}
        {!loading && !folders.length && (
          <span className={styles.folderEmpty}>还没有虚拟文件夹</span>
        )}
      </div>

      {selectionCount > 0 && (
        <label className={styles.batchMove}>
          <span>已选 {selectionCount} 张</span>
          <select
            aria-label="批量移动到文件夹"
            defaultValue=""
            disabled={moving}
            onChange={(event) => {
              const value = event.currentTarget.value;
              if (value) onBatchMove(value);
              event.currentTarget.value = '';
            }}
          >
            <option value="">移动到…</option>
            <option value="unfiled">未分组 (Unfiled)</option>
            {folders.map((folder) => (
              <option key={folder.id} value={folder.id}>{folder.name}</option>
            ))}
          </select>
        </label>
      )}

      {error && <p className={styles.folderWarning}>{error}</p>}
      {degraded && (
        <p className={styles.folderWarning}>分组元数据损坏，已临时按未分组显示；图片审核不受影响。</p>
      )}
    </aside>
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
              {activeItem.media === 'video' ? <Icon name="play" size={22} /> : <Thumbnail src={activeItem.url} thumb={source.thumbUrl(activeItem.url)} copySrc={activeItem.url} alt="" fit="cover" />}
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
            {activeItem.media === 'image' && <Button size="sm" variant="danger" icon="reject" onClick={onReject}>排除</Button>}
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

      {(!rawMode || rejected.length > 0) && <InspectorSection>
        <span className={styles.inspectorLabel}>批次控制</span>
        <div className={styles.stackButtons}>
          {rejected.length > 0 && <Button size="sm" icon="restore" onClick={onRestoreAll}>恢复全部已排除 ({rejected.length})</Button>}
          {!rawMode && canRefetch && <Button size="sm" icon="refresh" onClick={onRefetch}>补抓替换</Button>}
          {!rawMode && <Button size="sm" onClick={onPark}>暂存，稍后处理</Button>}
          {!rawMode && <Button size="sm" variant="danger" icon="trash" onClick={onCancel}>放弃任务</Button>}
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
  autoMatch,
  aspectLocked,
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
  cropAspect: CropAspectSetting;
  autoMatch: CropAspectEntry | null;
  aspectLocked: boolean;
  projected: [number, number];
  bucket: { width: number; height: number; crop: number; upscaled: boolean } | null;
  ratio: number;
  onAspect: (value: CropAspectSetting) => void;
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
          <div className={styles.currentImage}><Thumbnail src={item.url} thumb={source.thumbUrl(item.url)} copySrc={item.url} alt="" fit="cover" /></div>
          <div>
            <strong>{item.file}</strong>
            <span>{item.width} × {item.height}</span>
            {item.src_size && <span>原图 {item.src_size[0]} × {item.src_size[1]}</span>}
          </div>
        </div>
      </InspectorSection>
      <InspectorSection>
        <span className={styles.inspectorLabel}>裁剪比例</span>
        <Select aria-label="裁剪比例" value={cropAspect} onChange={(event) => onAspect(event.target.value as CropAspectSetting)}>
          <option value="auto">自动（最接近比例）</option>
          <option value="free">自由裁剪</option>
          {CROP_ASPECT_GROUPS.map((group) => (
            <optgroup key={group.label} label={group.label}>
              {group.entries.map((entry) => <option key={entry.id} value={entry.id}>{entry.label}</option>)}
            </optgroup>
          ))}
        </Select>
        {autoMatch && <p className={styles.matchHint}>最接近：{autoMatch.id} · {autoMatch.name}</p>}
        <Button size="sm" onClick={onRefit} disabled={!aspectLocked}>以当前中心重新适配</Button>
        <div className={styles.cropReadout}>
          <div><span>裁剪后</span><strong>{projected[0]} × {projected[1]}</strong></div>
          <div><span>画幅</span><strong>{autoMatch ? `自动 · ${autoMatch.id}` : ratio.toFixed(3)}</strong></div>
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
            {item.media === 'video' ? <span><Icon name="play" size={14} /></span> : <Thumbnail src={item.url} thumb={source.thumbUrl(item.url)} copySrc={item.url} alt="" fit="cover" />}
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
