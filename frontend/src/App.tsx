import React, { useCallback, useEffect, useRef, useState } from 'react';
import { CollectionTransferModal, RenameModal } from './components/ActionModals';
import { AgentSidebar } from './components/AgentSidebar';
import { AssetEditor } from './components/AssetEditor';
import { CaptionModal } from './components/CaptionModal';
import { ContextMenu, type I2iCopySelection } from './components/ContextMenu';
import { CropModal } from './components/CropModal';
import {
  DatasetConfigModal,
  MergeDatasetModal,
  PushTrainModal,
} from './components/ForgeModals';
import { HeaderBar } from './components/HeaderBar';
import { HomePage, type WorkspaceCardData } from './components/HomePage';
import { ImportView } from './components/ImportView';
import { LeftSidebar } from './components/LeftSidebar';
import { MaterialIcon } from './components/MaterialIcon';
import { PairCompareModal } from './components/PairCompareModal';
import { PairingView } from './components/PairingView';
import { MaskDeskPage } from './components/mask-desk/MaskDeskPage';
import { PrivacyDetectionPage } from './components/PrivacyDetectionPage';
import { PromptComposer } from './components/PromptComposer';
import { PromptTemplatesView } from './components/PromptTemplatesView';
import { ServersView } from './components/ServersView';
import { ArchiveView } from './components/ToolsAndTrashViews';
import { TrainingQueueView } from './components/TrainingQueueView';
import { TrainingTemplatesView } from './components/TrainingTemplatesView';
import { WorkspaceCanvas } from './components/WorkspaceCanvas';
import { useFlowStore } from './hooks/useFlowStore';
import { apiClient } from './services/apiClient';
import { getDatasetTypeMeta, type CollectionItem, type ContextMenuState, type DragState, type MediaAsset, type TrainingTemplate } from './types/flow';
import { partitionSelection } from './utils/selection';
import { getCollectionSourceTag } from './utils/sourceTag';

const MIME_EXT_MAP: Record<string, string> = {
  'image/jpeg': 'jpg',
  'image/jpg': 'jpg',
  'image/webp': 'webp',
  'image/gif': 'gif',
  'image/bmp': 'bmp',
  'image/avif': 'avif',
  'image/png': 'png',
};

function formatPasteStamp(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(
    d.getMinutes()
  )}${pad(d.getSeconds())}`;
}

function extensionForMime(mime: string): string {
  return MIME_EXT_MAP[(mime || '').toLowerCase()] || 'png';
}

function normalizePastedImageFile(file: File, index: number, stamp: string): File {
  const rawName = (file.name || '').trim();
  const isGeneric = !rawName || /^image(\.[a-z0-9]+)?$/i.test(rawName);
  if (!isGeneric) return file;
  const ext = extensionForMime(file.type);
  const suffix = index > 0 ? `_${index + 1}` : '';
  return new File([file], `paste_${stamp}${suffix}.${ext}`, {
    type: file.type || `image/${ext === 'jpg' ? 'jpeg' : ext}`,
    lastModified: Date.now(),
  });
}

function extractClipboardImageFiles(dt: DataTransfer | null): File[] {
  if (!dt) return [];
  const raw: File[] = [];
  if (dt.items && dt.items.length > 0) {
    for (const item of Array.from(dt.items)) {
      if (item.kind === 'file' && item.type.startsWith('image/')) {
        const f = item.getAsFile();
        if (f) raw.push(f);
      }
    }
  }
  if (raw.length === 0 && dt.files && dt.files.length > 0) {
    for (const f of Array.from(dt.files)) {
      if (f.type.startsWith('image/')) raw.push(f);
    }
  }
  const stamp = formatPasteStamp();
  return raw.map((f, idx) => normalizePastedImageFile(f, idx, stamp));
}

function isEditableElement(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  const tag = el.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el.isContentEditable;
}

type InternalClipboard =
  | { kind: 'items'; ids: string[]; mode: 'copy' | 'cut' }
  | {
      kind: 'i2i-pairs';
      pairs: Array<{
        startAssetId: string;
        endAssetId: string;
        instruction: string;
      }>;
      mode: 'copy';
    };

export function App() {
  const store = useFlowStore();
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [contextMenu, setContextMenu] = useState<ContextMenuState>({
    open: false,
    x: 0,
    y: 0,
    targetType: 'canvas',
  });

  const [dragState, setDragState] = useState<DragState>({
    active: false,
    assetIds: [],
    startX: 0,
    startY: 0,
    currentX: 0,
    currentY: 0,
    dropTargetType: null,
    dropTargetId: null,
  });

  const [renameTarget, setRenameTarget] = useState<
    | null
    | { kind: 'asset'; id: string; value: string }
    | { kind: 'collection'; id: string; value: string }
    | { kind: 'workspace'; id: string; value: string }
  >(null);
  const [pendingCreateCollection, setPendingCreateCollection] = useState<
    | null
    | { kind: 'empty'; parentId: string | null }
    | { kind: 'fromSelection'; assetIds: string[] }
    | { kind: 'pairing' }
  >(null);
  const [mergeModal, setMergeModal] = useState<null | {
    initialMode: 't2i' | 'i2i';
    initialSourceIds: string[];
  }>(null);
  const [transferModal, setTransferModal] = useState<
    | null
    | { kind: 'assets'; assetIds: string[] }
    | { kind: 'collection-push'; collection: CollectionItem }
    | { kind: 'collection-pull'; collection: CollectionItem }
  >(null);
  const [datasetConfigColId, setDatasetConfigColId] = useState<string | null>(null);
  const [pushTrainTarget, setPushTrainTarget] = useState<{
    colId: string;
    locked: boolean;
    template?: TrainingTemplate | null;
  } | null>(null);
  const [cropModalAssetId, setCropModalAssetId] = useState<string | null>(null);
  const [captionModalAssetId, setCaptionModalAssetId] = useState<string | null>(null);
  const [comparingPair, setComparingPair] = useState<{
    collectionId: string;
    pairId: string;
  } | null>(null);
  const [comparingBusy, setComparingBusy] = useState(false);

  const internalClipboard = useRef<InternalClipboard | null>(null);
  const undoStackRef = useRef<Array<() => void>>([]);
  // [FIX] Latest store snapshot for the capture-phase select-all handler, so
  // the listener never depends on a stale closure.
  const storeRef = useRef(store);
  storeRef.current = store;

  // [FIX] Register select-all in the CAPTURE phase. HMR/double-mount leftovers
  // can leave stale bubble-phase keydown listeners that call preventDefault
  // before the live handler ever runs; a capture-phase listener on window
  // runs before every bubble listener, so the shortcut can no longer be
  // swallowed by a stale sibling.
  useEffect(() => {
    const onKeyDownCapture = (e: KeyboardEvent) => {
      if (e.isComposing || e.keyCode === 229) return;
      const mod = e.metaKey || e.ctrlKey;
      if (!mod || e.key.toLowerCase() !== 'a') return;
      const current = storeRef.current;
      const route = current.route;
      if (route !== 'library' && route !== 'collection') return;
      const activeEl = document.activeElement as HTMLElement | null;
      if (activeEl?.closest?.('.flow-modal-card')) return;
      if (
        (isEditableElement(e.target) || isEditableElement(document.activeElement)) &&
        document.activeElement === e.target
      ) {
        // A focused text field keeps its native select-text behavior.
        return;
      }
      e.preventDefault();
      e.stopImmediatePropagation();
      const allIds = Array.from(
        new Set([
          ...current.visibleCollections.map((c) => c.id),
          ...current.activeCollectionPairs.flatMap((p) => [p.startAsset.id, p.endAsset.id]),
          // Library root shows only collection cards; selecting every asset
          // buried inside collections flooded the prompt composer. Select the
          // visible cards only; opening a collection still selects its assets.
          ...(route === 'collection'
            ? current.visibleAssets.map((a) => a.id)
            : []),
        ])
      );
      current.syncSelectionAndAttachments(allIds);
    };
    window.addEventListener('keydown', onKeyDownCapture, true);
    return () => window.removeEventListener('keydown', onKeyDownCapture, true);
  }, []);

  const hasOpenModal = Boolean(
    renameTarget ||
      pendingCreateCollection ||
      mergeModal ||
      transferModal ||
      datasetConfigColId ||
      pushTrainTarget ||
      cropModalAssetId ||
      captionModalAssetId ||
      comparingPair
  );
  const activeCollectionForGuard =
    (store.route === 'collection' || store.route === 'edit') && store.activeCollectionId
      ? store.collections.find((c) => c.id === store.activeCollectionId) || null
      : null;
  const isActiveMergedReadOnly = Boolean(
    activeCollectionForGuard &&
      getCollectionSourceTag(activeCollectionForGuard, store.collections)?.kind === 'merged'
  );
  const isDirectMergedAsset = useCallback(
    (assetId: string) => {
      if (!isActiveMergedReadOnly || !activeCollectionForGuard) return false;
      const asset = store.allActiveAssets.find((a) => a.id === assetId);
      return Boolean(asset && asset.collectionId === activeCollectionForGuard.id);
    },
    [activeCollectionForGuard, isActiveMergedReadOnly, store.allActiveAssets]
  );
  const canTrashMergedAssets = useCallback(
    (assetIds: string[], collectionIds: string[] = []) =>
      isActiveMergedReadOnly &&
      collectionIds.length === 0 &&
      assetIds.length > 0 &&
      assetIds.every(isDirectMergedAsset),
    [isActiveMergedReadOnly, isDirectMergedAsset]
  );
  const blockMergedMutation = useCallback(
    (actionLabel = '修改') => {
      store.showToast(`合并数据集为只读视图，不允许直接${actionLabel}，请前往对应的源子数据集操作`);
    },
    [store]
  );

  const canPasteToWorkspace =
    !hasOpenModal &&
    !isActiveMergedReadOnly &&
    (store.route === 'library' || store.route === 'collection');

  const trashSelection = useCallback(
    (ids: string[]) => {
      const { assetIds, collectionIds } = partitionSelection(
        ids,
        store.allActiveAssets,
        store.collections
      );
      if (assetIds.length === 0 && collectionIds.length === 0) return;
      if (isActiveMergedReadOnly && !canTrashMergedAssets(assetIds, collectionIds)) {
        blockMergedMutation('删除内容');
        return;
      }
      if (assetIds.length > 0) store.trashAssets(assetIds);
      collectionIds.forEach((collectionId) => store.trashCollection(collectionId));
      undoStackRef.current.push(() => {
        if (assetIds.length > 0) store.restoreAssets(assetIds);
        collectionIds.forEach((cid) => store.restoreCollection(cid));
      });
    },
    [blockMergedMutation, canTrashMergedAssets, isActiveMergedReadOnly, store]
  );

  // Collection ids and asset ids need different destination semantics: a
  // collection is reparented, an asset is moved/copied into a collection.
  // Paste handler shared by Cmd/Ctrl+V and the selection action bar.
  // `target` picks the destination: the internal clipboard target is the
  // current collection (or root library when none is open).
  const pasteSelection = useCallback(
    (
      target: 'clipboard' | 'collection' | 'root' = 'clipboard'
    ) => {
      const targetParentId =
        target === 'root'
          ? null
          : target === 'collection'
            ? store.activeCollectionId || null
            : store.route === 'collection'
              ? store.activeCollectionId || null
              : null;
      const clip = internalClipboard.current;
      if (!clip) return false;
      if (clip.kind === 'i2i-pairs') {
        const targetId =
          target === 'root'
            ? null
            : target === 'collection'
              ? store.activeCollectionId || null
              : store.route === 'collection'
                ? store.activeCollectionId || null
                : null;
        const targetCol = targetId
          ? store.collections.find((c) => c.id === targetId && !c.trashed) || null
          : null;
        if (!targetCol || targetCol.datasetType !== 'i2i') {
          store.showToast('只有 I2I 数据集可以粘贴 Pair');
          return true;
        }
        if (getCollectionSourceTag(targetCol, store.collections)?.kind === 'merged') {
          store.showToast('合并数据集为只读视图，不能粘贴 Pair');
          return true;
        }
        void store.pastePairingPairs(targetCol.id, clip.pairs);
        if (target === 'clipboard') internalClipboard.current = null;
        return true;
      }
      if (clip.ids.length === 0) return false;
      const { assetIds, collectionIds } = partitionSelection(
        clip.ids,
        store.allActiveAssets,
        store.collections
      );
      if (assetIds.length === 0 && collectionIds.length === 0) return false;
      if (assetIds.length > 0 && targetParentId) {
        const targetCol = store.collections.find(
          (c) => c.id === targetParentId && !c.trashed
        );
        if (targetCol?.datasetType === 'i2i') {
          store.showToast(
            'I2I 数据集不允许直接放入单张图像，请通过图像配对添加或拆开（删除）Pair'
          );
          return true;
        }
      }
      const mode = clip.mode === 'copy' ? 'copy' : 'move';
      if (assetIds.length > 0) {
        if (mode === 'copy') void store.copyAssetsToCollection(assetIds, targetParentId);
        else store.moveAssetsToCollection(assetIds, targetParentId);
      }
      if (collectionIds.length > 0) {
        if (mode === 'copy') {
          void store.duplicateCollections(collectionIds, targetParentId);
        } else {
          void store.moveCollectionsToParent(collectionIds, targetParentId);
        }
      }
      if (target === 'clipboard') internalClipboard.current = null;
      return true;
    },
    [store]
  );

  // Reparent collections straight from the selection action bar. Merged
  // datasets are read-only views, so refuse them like drag-and-drop does.
  const moveCollectionsToSelection = useCallback(
    (collectionIds: string[], targetParentId: string | null = store.activeCollectionId || null) => {
      if (collectionIds.length === 0) return;
      if (isActiveMergedReadOnly) {
        blockMergedMutation('移动集合');
        return;
      }
      void store.moveCollectionsToParent(collectionIds, targetParentId);
    },
    [blockMergedMutation, isActiveMergedReadOnly, store]
  );

  // Duplicate collections in place (under the directory currently being viewed).
  const duplicateCollectionsInPlace = useCallback(
    (collectionIds: string[]) => {
      if (collectionIds.length === 0) return;
      if (isActiveMergedReadOnly) {
        blockMergedMutation('复制集合');
        return;
      }
      const targetParentId =
        store.route === 'collection' ? store.activeCollectionId || null : null;
      void store.duplicateCollections(collectionIds, targetParentId);
    },
    [blockMergedMutation, isActiveMergedReadOnly, store]
  );


  // Keyboard shortcuts (Escape, Cmd/Ctrl+Z, C/X/V, Backspace/Delete, paste)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.isComposing || e.keyCode === 229) return;
      const isEditingText = isEditableElement(e.target) || isEditableElement(document.activeElement);

      if (e.key === 'Escape') {
        if (e.defaultPrevented) return;
        if (contextMenu.open) {
          e.preventDefault();
          setContextMenu((prev) => ({ ...prev, open: false }));
          return;
        }
        if (renameTarget) {
          e.preventDefault();
          setRenameTarget(null);
          return;
        }
        if (pendingCreateCollection) {
          e.preventDefault();
          setPendingCreateCollection(null);
          return;
        }
        if (mergeModal) {
          e.preventDefault();
          setMergeModal(null);
          return;
        }
        if (comparingPair) {
          e.preventDefault();
          setComparingPair(null);
          return;
        }
        if (captionModalAssetId) {
          e.preventDefault();
          setCaptionModalAssetId(null);
          return;
        }
        if (cropModalAssetId) {
          e.preventDefault();
          setCropModalAssetId(null);
          return;
        }
        if (transferModal) {
          e.preventDefault();
          setTransferModal(null);
          return;
        }
        if (pushTrainTarget) {
          e.preventDefault();
          setPushTrainTarget(null);
          return;
        }
        if (datasetConfigColId) {
          e.preventDefault();
          setDatasetConfigColId(null);
          return;
        }
        if (isEditingText) {
          e.preventDefault();
          (document.activeElement as HTMLElement | null)?.blur?.();
          return;
        }
        if (store.route === 'edit') {
          e.preventDefault();
          store.navigateBack();
          return;
        }
        if (store.route === 'home') {
          // Home is the top of the hierarchy; Escape simply clears any focus.
          return;
        }
        if (
          (store.route === 'library' || store.route === 'collection') &&
          (store.selectedIds.length > 0 || store.promptAttachments.length > 0)
        ) {
          e.preventDefault();
          store.clearSelection();
          return;
        }
        if (store.route !== 'library') {
          e.preventDefault();
          store.navigateBack();
        }
        return;
      }

      if (isEditingText) return;

      // Modifier-key shortcuts work even inside text fields when the field
      // is not the active element, and always work outside text fields.
      const mod = e.metaKey || e.ctrlKey;
      if (isEditingText && !mod) return;

      // Cmd/Ctrl+H opens the workspace home from anywhere.
      if (mod && e.key.toLowerCase() === 'h') {
        e.preventDefault();
        store.setRoute('home');
        return;
      }

      // Modal cards stop pointer/click propagation; if focus is still inside
      // one (its input auto-focus failed), skip global shortcuts so the modal
      // keeps ownership instead of the app swallowing them silently.
      const activeEl = document.activeElement as HTMLElement | null;
      const modalOwner = activeEl?.closest?.('.flow-modal-card') ?? null;
      if (modalOwner) return;

      // Mask Desk owns its own undo/redo, paste, add-file, and tool shortcuts.
      // Do not reinterpret them as workspace selection/clipboard actions.
      if (store.route === 'mask') return;

      if (mod && e.key.toLowerCase() === 'a') {
        // Handled by the capture-phase select-all effect above.
        return;
      } else if (mod && e.key.toLowerCase() === 'z') {
        e.preventDefault();
        const undoFn = undoStackRef.current.pop();
        if (undoFn) {
          undoFn();
          store.showToast('已撤销');
        }
      } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'c') {
        if (store.selectedIds.length > 0) {
          e.preventDefault();
          internalClipboard.current = { kind: 'items', ids: [...store.selectedIds], mode: 'copy' };
          store.showToast(`已复制 ${store.selectedIds.length} 项`);
        }
      } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'x') {
        if (store.selectedIds.length > 0) {
          e.preventDefault();
          internalClipboard.current = { kind: 'items', ids: [...store.selectedIds], mode: 'cut' };
          store.showToast(`已剪切 ${store.selectedIds.length} 项`);
        }
      } else if (
        canPasteToWorkspace &&
        e.key.toLowerCase() === 'v' &&
        mod
      ) {
        e.preventDefault();
        if (pasteSelection('clipboard')) return;
        if (typeof navigator.clipboard?.read === 'function') {
          navigator.clipboard
            .read()
            .then(async (items) => {
              const stamp = formatPasteStamp();
              const files: File[] = [];
              for (const item of items) {
                const imgMime = item.types.find((t) => t.startsWith('image/'));
                if (!imgMime) continue;
                const blob = await item.getType(imgMime);
                const ext = extensionForMime(imgMime);
                const rawFile = new File([blob], `image.${ext}`, { type: imgMime });
                files.push(normalizePastedImageFile(rawFile, files.length, stamp));
              }
              if (files.length > 0) {
                await store.addUploadedFiles(files);
              }
            })
            .catch(() => {});
        }
      } else if (
        (e.key === 'Backspace' || e.key === 'Delete') &&
        store.selectedIds.length > 0 &&
        (store.route === 'library' || store.route === 'collection')
      ) {
        e.preventDefault();
        trashSelection(store.selectedIds);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    canPasteToWorkspace,
    captionModalAssetId,
    comparingPair,
    contextMenu.open,
    cropModalAssetId,
    datasetConfigColId,
    mergeModal,
    pendingCreateCollection,
    pasteSelection,
    pushTrainTarget,
    renameTarget,
    store,
    trashSelection,
    transferModal,
  ]);

  // Global clipboard paste listener (Ctrl+V on Win/Linux, Cmd+V on macOS)
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      if (!canPasteToWorkspace) return;
      if (isEditableElement(e.target) || isEditableElement(document.activeElement)) return;
      const images = extractClipboardImageFiles(e.clipboardData);
      if (images.length === 0) return;
      e.preventDefault();
      void store.addUploadedFiles(images);
    };
    window.addEventListener('paste', onPaste);
    return () => window.removeEventListener('paste', onPaste);
  }, [canPasteToWorkspace, store]);

  // Global Pointer Drag-and-Drop tracking
  const handleStartDrag = useCallback(
    (assetIds: string[], startX: number, startY: number) => {
      if (!store.libraryTreeExpanded) {
        store.setLibraryTreeExpanded(true);
      }
      setDragState({
        active: true,
        assetIds,
        startX,
        startY,
        currentX: startX,
        currentY: startY,
        dropTargetType: null,
        dropTargetId: null,
        copyMode: false,
      });

      const detectTarget = (x: number, y: number) => {
        const els = document.elementsFromPoint(x, y);
        for (const el of els) {
          const colEl = (el as HTMLElement).closest?.('[data-drop-collection-id]') as HTMLElement | null;
          if (colEl?.dataset.dropCollectionId && !assetIds.includes(colEl.dataset.dropCollectionId)) {
            return { type: 'collection' as const, id: colEl.dataset.dropCollectionId };
          }
          const promptEl = (el as HTMLElement).closest?.('[data-drop-prompt="true"]');
          if (promptEl) {
            return { type: 'prompt' as const, id: 'prompt' };
          }
        }
        return { type: null, id: null };
      };

      const onMove = (ev: PointerEvent) => {
        const hit = detectTarget(ev.clientX, ev.clientY);
        setDragState((prev) => ({
          ...prev,
          currentX: ev.clientX,
          currentY: ev.clientY,
          dropTargetType: hit.type,
          dropTargetId: hit.id,
          copyMode: ev.altKey,
        }));
      };

      const onUp = (ev: PointerEvent) => {
        const hit = detectTarget(ev.clientX, ev.clientY);
        const colIdSet = new Set(store.collections.map((c) => c.id));
        const dragCollectionIds = assetIds.filter((id) => colIdSet.has(id));
        const dragAssetIds = assetIds.filter((id) => !colIdSet.has(id));
        if (hit.type === 'collection' && hit.id) {
          const targetId = hit.id === '__root__' ? null : hit.id;
          const targetColObj = targetId
            ? store.collections.find((c) => c.id === targetId)
            : null;
          if (
            targetColObj &&
            getCollectionSourceTag(targetColObj, store.collections)?.kind === 'merged'
          ) {
            store.showToast('合并数据集为只读视图，不能拖入素材或子集合');
          } else if (
            targetColObj?.datasetType === 'i2i' &&
            dragAssetIds.length > 0
          ) {
            store.showToast(
              'I2I 数据集不允许直接放入单张图像，请通过图像配对添加或拆开（删除）Pair'
            );
          } else {
            if (dragAssetIds.length > 0) {
              if (ev.altKey) {
                store.copyAssetsToCollection(dragAssetIds, targetId);
              } else {
                store.moveAssetsToCollection(dragAssetIds, targetId);
              }
            }
            if (dragCollectionIds.length > 0) {
              store.moveCollectionsToParent(dragCollectionIds, targetId);
            }
          }
        } else if (hit.type === 'prompt' && dragAssetIds.length > 0) {
          store.addAssetToPrompt(dragAssetIds);
        }
        setDragState({
          active: false,
          assetIds: [],
          startX: 0,
          startY: 0,
          currentX: 0,
          currentY: 0,
          dropTargetType: null,
          dropTargetId: null,
          copyMode: false,
        });
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
      };

      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
    },
    [store]
  );

  const downloadAssetMock = (asset: MediaAsset, format = 'PNG (原始)') => {
    const link = document.createElement('a');
    link.href = asset.thumbnailUrl.startsWith('/media/') ? `/media/${asset.id}` : asset.thumbnailUrl;
    const ext = format.toLowerCase().includes('jpg') ? 'jpg' : 'png';
    link.download = `${asset.title.replace(/[^\w.-]+/g, '_')}.${ext}`;
    link.click();
    store.showToast(`开始下载“${asset.title}” (${format})`);
  };

  const activeCollection = store.collections.find((c) => c.id === store.activeCollectionId) || null;
  // When a non-primary workspace is open, the header shows that workspace's
  // name instead of the primary project title.
  const activeWorkspaceName =
    store.workspaces.find((w) => w.id === store.activeWorkspaceId)?.name || null;
  const headerTitle =
    store.route === 'mask'
      ? '遮一下'
      : store.route === 'privacy'
        ? '隐私检测'
        : store.route === 'prompt-templates'
          ? '提示词模板'
          : store.route === 'templates'
          ? '训练模板'
          : store.route === 'home'
            ? '潜像工坊'
            : store.route === 'collection' && activeCollection
              ? activeCollection.name
              : activeWorkspaceName || store.projectTitle;

  // The editable header title shows whatever the current view represents, so
  // editing it must write back to THAT object: a collection rename, the active
  // workspace rename, or the project title. It used to always call
  // setProjectTitle, which only writes the project-title preference — the
  // workspace registry kept the old name, so the header snapped right back.
  const handleHeaderTitleChange = (val: string) => {
    if (store.route === 'privacy' || store.route === 'mask') return;
    const trimmed = val.trim();
    if (!trimmed) return;
    if (store.route === 'collection' && activeCollection) {
      store.renameCollection(activeCollection.id, trimmed);
    } else if (store.activeWorkspaceId) {
      void store.renameWorkspace(store.activeWorkspaceId, trimmed);
    } else {
      store.setProjectTitle(trimmed);
    }
  };

  const attachmentAssets = store.promptAttachments
    .map((id) => store.allActiveAssets.find((a) => a.id === id))
    .filter(Boolean) as MediaAsset[];

  const startFrameAsset =
    store.allActiveAssets.find((a) => a.id === store.startFrameId) || null;
  const endFrameAsset =
    store.allActiveAssets.find((a) => a.id === store.endFrameId) || null;

  const editingAsset =
    store.route === 'edit' && store.editingAssetId
      ? store.allActiveAssets.find((a) => a.id === store.editingAssetId) || null
      : null;

  const cropModalAsset = cropModalAssetId
    ? store.allActiveAssets.find((a) => a.id === cropModalAssetId) || null
    : null;

  const captionModalAsset = captionModalAssetId
    ? store.allActiveAssets.find((a) => a.id === captionModalAssetId) || null
    : null;

  const captionCollection = captionModalAsset?.collectionId
    ? store.collections.find((c) => c.id === captionModalAsset.collectionId) || null
    : activeCollection;

  const cropSiblingAssets = (
    store.visibleAssets.length > 0 ? store.visibleAssets : store.allActiveAssets
  ).filter((a) => !a.trashed && a.kind === 'image');

  const menuAsset =
    contextMenu.targetType === 'asset' && contextMenu.targetId
      ? store.allActiveAssets.find((a) => a.id === contextMenu.targetId)
      : undefined;

  const menuCollection =
    (contextMenu.targetType === 'collection' || contextMenu.targetType === 'sidebar-collection') &&
    contextMenu.targetId
      ? store.collections.find((c) => c.id === contextMenu.targetId)
      : undefined;

  // The archive page keeps its own selection; App mirrors it so the shared
  // right-click menu can restore/delete exactly what is selected there.
  const [archiveSelection, setArchiveSelection] = useState<string[]>([]);

  // The archive page owns its own selection state, so App re-expands the archived units
  // it knows about: every trashed collection plus the trashed assets inside it.
  const resolveArchiveSelection = useCallback(() => {
    const picked = new Set(archiveSelection);
    const assets = store.trashedAssets
      .filter((a) => picked.has(a.id) || (a.collectionId ? picked.has(a.collectionId) : false))
      .map((a) => a.id);
    const collections = store.trashedCollections
      .filter((c) => picked.has(c.id))
      .map((c) => c.id);
    return { assets, collections };
  }, [archiveSelection, store.trashedAssets, store.trashedCollections]);

  const dragPreviewAssets = dragState.assetIds
    .map((id) => store.allActiveAssets.find((a) => a.id === id))
    .filter(Boolean) as MediaAsset[];
  const dragPreviewCollections = dragState.assetIds
    .map((id) => store.collections.find((c) => !c.trashed && c.id === id))
    .filter(Boolean) as CollectionItem[];

  return (
    <div
      className="flow-shell"
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes('Files')) e.preventDefault();
      }}
      onDrop={(e) => {
        if (
          e.defaultPrevented ||
          store.route === 'pairing' ||
          store.route === 'privacy' ||
          store.route === 'mask' ||
          store.route === 'home' ||
          store.route === 'prompt-templates'
        ) {
          return;
        }
        if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
          e.preventDefault();
          if (isActiveMergedReadOnly) {
            blockMergedMutation('上传素材');
            return;
          }
          store.addUploadedFiles(e.dataTransfer.files);
        }
      }}
    >
      {/* Hidden File Upload Input */}
      <input
        ref={fileInputRef}
        type="file"
        accept="image/*,video/*"
        multiple
        hidden
        onChange={(e) => {
          if (e.target.files && e.target.files.length > 0) {
            if (isActiveMergedReadOnly) {
              blockMergedMutation('上传素材');
            } else {
              store.addUploadedFiles(e.target.files);
            }
            e.target.value = '';
          }
        }}
      />

      {/* Top Header */}
      <HeaderBar
        route={store.route}
        title={headerTitle}
        isCollectionView={store.route === 'collection'}
        appSettings={store.appSettings}
        workspaces={store.workspaces}
        activeWorkspaceId={store.activeWorkspaceId}
        canGoBack={store.navHistory.length > 1}
        onGoBack={() => store.navigateBack()}
        onGoHome={() => {
          store.setRoute('home');
          void store.refreshWorkspace();
        }}
        onSwitchWorkspace={(workspaceId) => {
          void store.switchWorkspace(workspaceId).then(() => store.openLibraryRoot());
        }}
        onTitleChange={handleHeaderTitleChange}
        onAppSettingsChange={store.setAppSettings}
        onOpenTrash={() => store.setRoute('trash')}
        onOpenServers={() => store.setRoute('servers')}
        onOpenImport={() => store.setRoute('import')}
        onTriggerUpload={() => fileInputRef.current?.click()}
        onCreateCollection={() =>
          setPendingCreateCollection({
            kind: 'empty',
            parentId: store.route === 'collection' ? store.activeCollectionId : null,
          })
        }
        onCreatePairingProject={() => {
          setPendingCreateCollection({ kind: 'pairing' });
        }}
        onCreateMergedDataset={() => {
          setMergeModal({
            initialMode: activeCollection?.datasetType === 'i2i' ? 'i2i' : 't2i',
            initialSourceIds: [],
          });
        }}
        onToast={store.showToast}
        onResetDemo={store.resetDemo}
      />

      {/* Main Split Workspace */}
      <div className="flow-body">
        {/* 主页 / 训练队列 / 服务在线 sit ABOVE any workspace, so they reuse the
            same sidebar chrome with only the global entries (训练队列 / 服务在线
            / 收起). The workspace-level entries appear once a workspace is open. */}
        <LeftSidebar
          route={store.route}
          globalOnly={
            store.route === 'home' ||
            store.route === 'prompt-templates' ||
            store.route === 'templates' ||
            store.route === 'training' ||
            store.route === 'servers'
          }
          activeCollectionId={store.activeCollectionId}
          collections={store.collections}
          collapsed={store.sidebarCollapsed}
          libraryTreeExpanded={store.libraryTreeExpanded}
          libraryTreeHeight={store.libraryTreeHeight}
          libraryTreeAutoFit={store.libraryTreeAutoFit}
          sidebarWidth={store.sidebarWidth}
          trashCount={store.trashedAssets.length}
          i2iProjectCount={
            store.collections.filter((c) => !c.trashed && c.datasetType === 'i2i').length
          }
          activeTrainingCount={
            store.trainingJobs.filter(
              (j) => j.phase !== 'completed' && j.phase !== 'stopped'
            ).length + store.visibleRemoteTrainingRuns.length
          }
          servers={store.servers}
          sidebarOrder={store.sidebarOrder}
          draggingActive={dragState.active}
          dropTargetCollectionId={
            dragState.active && dragState.dropTargetType === 'collection'
              ? dragState.dropTargetId
              : null
          }
          onToggleCollapse={() => store.setSidebarCollapsed((v) => !v)}
          onToggleLibraryTree={() => store.setLibraryTreeExpanded((v) => !v)}
          onResizeLibraryTree={store.setLibraryTreeHeight}
          onResizeSidebar={store.setSidebarWidth}
          onOpenLibraryRoot={store.openLibraryRoot}
          onOpenCollection={store.openCollection}
          onToggleCollectionExpanded={store.toggleCollectionExpanded}
          onCreateCollection={(pid) =>
            setPendingCreateCollection({ kind: 'empty', parentId: pid ?? null })
          }
          onOpenPairing={() => store.openPairing()}
          onOpenPromptTemplates={() => store.setRoute('prompt-templates')}
          onOpenTemplates={() => store.setRoute('templates')}
          onOpenTraining={() => store.setRoute('training')}
          onOpenServers={() => store.setRoute('servers')}
          onOpenPrivacy={() => store.setRoute('privacy')}
          onOpenMaskDesk={() => store.openMaskDesk()}
          onReorderSidebar={store.setSidebarOrder}
          onOpenTrash={() => store.setRoute('trash')}
          onCollectionContextMenu={(e, colId) =>
            setContextMenu({
              open: true,
              x: e.clientX,
              y: e.clientY,
              targetType: 'sidebar-collection',
              targetId: colId,
            })
          }
          getCollectionCoverUrl={store.getCollectionCoverUrl}
          collectionSort={store.collectionSort}
          onCollectionSortChange={store.setCollectionSort}
          sortCollections={store.sortCollections}
        />

        <main className="workspace-main">
          {store.route === 'home' ? (
            <HomePage
              workspaces={store.workspaces}
              activeWorkspaceId={store.activeWorkspaceId}
              workspaceSummaries={store.workspaceSummaries}
              projectTitle={store.projectTitle}
              collections={store.collections}
              allActiveAssets={store.allActiveAssets}
              getCollectionAssetCount={store.getCollectionAssetCount}
              getCollectionCoverUrl={store.getCollectionCoverUrl}
              onOpenWorkspace={(workspace: WorkspaceCardData) => {
                // Opening a workspace scopes every request to that data domain
                // and re-fetches the snapshot, then opens the library. The id is
                // always explicit (including the primary) so "no workspace
                // selected" is never confused with "the primary workspace".
                void store.switchWorkspace(workspace.id);
                store.openLibraryRoot();
              }}
              onCreateWorkspace={(name) => {
                void store.createWorkspace(name);
              }}
              onRenameWorkspace={(ws) =>
                setRenameTarget({ kind: 'workspace', id: ws.id, value: ws.name })
              }
              onDeleteWorkspace={(workspaceIds) =>
                void store.deleteWorkspace(workspaceIds)
              }
              onTogglePin={(workspaceId) => void store.toggleWorkspacePin(workspaceId)}
              onOpenPromptTemplates={() => store.setRoute('prompt-templates')}
              onOpenTemplates={() => store.setRoute('templates')}
              onOpenTraining={() => store.setRoute('training')}
              onOpenServers={() => store.setRoute('servers')}
            />
          ) : store.route === 'mask' ? (
            <MaskDeskPage
              collections={store.collections}
              assets={store.allActiveAssets}
              activeWorkspaceId={store.activeWorkspaceId}
              getResolvedCollectionAssets={store.getResolvedCollectionAssets}
              createCollection={(name, parentId, datasetType) =>
                store.createCollection(name, parentId, datasetType)
              }
              onAssetsUploaded={store.appendUploadedAssets}
              onRefreshWorkspace={store.refreshWorkspace}
              maskDeskSeed={store.maskDeskSeed}
            />
          ) : store.route === 'privacy' ? (
            <PrivacyDetectionPage
              collections={store.collections}
              assets={store.allActiveAssets}
              getResolvedCollectionAssets={store.getResolvedCollectionAssets}
              onAssetsUploaded={store.appendUploadedAssets}
              onRefreshWorkspace={store.refreshWorkspace}
              onOpenCollection={store.openCollection}
              onToast={store.showToast}
            />
          ) : store.route === 'pairing' ? (
            <PairingView
              collections={store.collections}
              activeCollectionId={store.activePairingCollectionId}
              refreshTick={store.pairingRefreshTick}
              onSelectCollection={(id) => store.setActivePairingCollectionId(id)}
              onOpenCollection={store.openCollection}
              onCreateProject={() => {
                setPendingCreateCollection({ kind: 'pairing' });
                return Promise.resolve(null);
              }}
              onOpenDatasetConfig={(col) => setDatasetConfigColId(col.id)}
              onExportDatasetZip={(col) => store.exportCollectionDataset(col.id, true)}
              onOpenPushTrain={(col) => setPushTrainTarget({ colId: col.id, locked: true })}
              onOpenCropModal={(id) => setCropModalAssetId(id)}
              onPairsSynced={store.syncCollectionI2IPairs}
              onToast={store.showToast}
            />
          ) : store.route === 'prompt-templates' ? (
            <PromptTemplatesView
              assets={store.allActiveAssets}
              onToast={store.showToast}
            />
          ) : store.route === 'templates' ? (
            <TrainingTemplatesView
              servers={store.servers}
              onToast={store.showToast}
              onUseTemplate={(template) => {
                const isTrainCol = (c: CollectionItem) =>
                  !c.trashed && getDatasetTypeMeta(c.datasetType).isTrainable;
                const defaultCol =
                  store.collections.find(
                    (c) => isTrainCol(c) && c.id === store.activeCollectionId
                  ) ||
                  store.collections.find((c) => isTrainCol(c) && c.datasetType === 'i2i') ||
                  store.collections.find((c) => isTrainCol(c) && c.parentId === null) ||
                  store.collections.find((c) => isTrainCol(c));
                if (defaultCol) {
                  setPushTrainTarget({ colId: defaultCol.id, locked: false, template });
                } else {
                  store.showToast('请先在素材库创建一个训练集集合，再使用训练模板');
                }
              }}
            />
          ) : store.route === 'training' ? (
            <TrainingQueueView
              jobs={store.trainingJobs}
              viewedWorkspaceId={store.activeWorkspaceId}
              servers={store.servers}
              remoteActiveRuns={store.visibleRemoteTrainingRuns}
              remoteHistoryRuns={store.remoteHistoryRuns}
              remoteLoading={store.remoteTrainingLoading}
              onRefreshRemoteRuns={store.refreshRemoteTrainingRuns}
              onStopRemoteRun={store.stopRemoteTrainingRun}
              onDeleteRemoteRun={store.deleteRemoteTrainingRun}
              onUploadToHf={store.uploadTrainingJobToHf}
              onContinue={store.continueTrainingJob}
              onResume={store.resumeTrainingJob}
              onPause={store.pauseTrainingJob}
              onStop={store.stopTrainingJob}
              onRetry={store.retryTrainingJob}
              onDelete={store.deleteTrainingJob}
              onOpenPushNew={() => {
                const isTrainCol = (c: CollectionItem) =>
                  !c.trashed && getDatasetTypeMeta(c.datasetType).isTrainable;
                const defaultCol =
                  store.collections.find((c) => isTrainCol(c) && c.id === store.activeCollectionId) ||
                  store.collections.find((c) => isTrainCol(c) && c.datasetType === 'i2i') ||
                  store.collections.find((c) => isTrainCol(c) && c.parentId === null) ||
                  store.collections.find((c) => isTrainCol(c));
                if (defaultCol) {
                  setPushTrainTarget({ colId: defaultCol.id, locked: false });
                } else {
                  store.showToast('请先在素材库创建一个训练集集合，再推送训练');
                }
              }}
              onOpenServers={() => store.setRoute('servers')}
              onToast={store.showToast}
            />
          ) : store.route === 'servers' ? (
            <ServersView
              servers={store.servers}
              onTest={store.testServerInstance}
              onTogglePower={store.toggleServerPower}
              onRelease={store.releaseServerInstance}
              onConfirmDriveAuth={store.confirmColabDriveAuth}
              onSelect={store.selectServerInstance}
              onUpdate={store.updateServerInstance}
              onAdd={store.addServerInstance}
              onDelete={store.deleteServerInstance}
            />
          ) : store.route === 'import' ? (
            <ImportView
              onExecuteImport={store.executeImport}
              onToast={store.showToast}
            />
          ) : store.route === 'trash' ? (
            <ArchiveView
              trashedAssets={store.trashedAssets}
              trashedCollections={store.trashedCollections}
              collections={store.collections}
              selectedIds={archiveSelection}
              onSelectedIdsChange={setArchiveSelection}
              onRestoreAll={store.restoreAllTrash}
              onEmptyTrash={store.emptyTrash}
              onRestoreAssets={(ids) => store.restoreAssets(ids)}
              onRestoreCollection={store.restoreCollection}
              onRestoreSelected={store.restoreFromArchive}
              onDeleteSelected={store.deleteFromArchive}
              onOpenContextMenu={(e, unit) => {
                // Right-clicking an archived unit keeps the current selection when the unit
                // is already part of it, so batch actions still apply to the whole selection.
                const unitIds = [unit.id, ...unit.members.map((m) => m.id)];
                const inSelection = unitIds.some((id) => archiveSelection.includes(id));
                if (!inSelection) setArchiveSelection(unitIds);
                setContextMenu({
                  open: true,
                  x: e.clientX,
                  y: e.clientY,
                  targetType: 'archive',
                  targetId: unit.id,
                });
              }}
              onContextMenuEmpty={(e) => {
                setArchiveSelection([]);
                store.clearSelection();
                setContextMenu({
                  open: true,
                  x: e.clientX,
                  y: e.clientY,
                  targetType: 'canvas',
                });
              }}
            />
          ) : (
            <>
              <WorkspaceCanvas
                route={store.route === 'collection' ? 'collection' : 'library'}
                assets={store.visibleAssets}
                allActiveAssets={store.allActiveAssets}
                collections={store.visibleCanvasCollections}
                allCollections={store.collections}
                appSettings={store.appSettings}
                selectedIds={store.selectedIds}
                dragState={dragState}
                onSelectIds={store.syncSelectionAndAttachments}
                onStartDrag={handleStartDrag}
                onOpenAsset={(id, mode) => {
                  if (mode === 'crop') {
                    if (isActiveMergedReadOnly) {
                      blockMergedMutation('裁剪');
                      return;
                    }
                    setCropModalAssetId(id);
                  } else {
                    store.openAssetEditor(id, isActiveMergedReadOnly ? 'view' : mode || 'view');
                  }
                }}
                onOpenCollection={store.openCollection}
                onToggleFavoriteAsset={store.toggleFavoriteAsset}
                onToggleFavoriteCollection={store.toggleFavoriteCollection}
                onReusePrompt={store.reusePromptFromAsset}
                onAddToPrompt={store.addAssetToPrompt}
                onDownloadAsset={(a) => downloadAssetMock(a)}
                onDownloadCollection={(c) => store.showToast(`已打包下载集合“${c.name}”`)}
                onTrashAssets={(ids) => {
                  if (isActiveMergedReadOnly && !ids.every(isDirectMergedAsset)) {
                    blockMergedMutation('删除内容');
                    return;
                  }
                  store.trashAssets(ids);
                }}
                onUpscaleAssets={(ids) => {
                  if (isActiveMergedReadOnly) {
                    blockMergedMutation('放大');
                    return;
                  }
                  store.upscaleAssets(ids);
                }}
                onCaptionAssets={(ids) => {
                  if (isActiveMergedReadOnly) {
                    blockMergedMutation('打标');
                    return;
                  }
                  store.captionAssets(ids);
                }}
                onOpenCaptionModal={(id) => {
                  if (isActiveMergedReadOnly) {
                    blockMergedMutation('编辑描述');
                    return;
                  }
                  setCaptionModalAssetId(id);
                }}
                onAssetContextMenu={(e, id) => {
                  const activeSel = store.selectedIds.includes(id) ? store.selectedIds : [id];
                  setContextMenu({
                    open: true,
                    x: e.clientX,
                    y: e.clientY,
                    targetType: activeSel.length >= 2 ? 'multi' : 'asset',
                    targetId: id,
                  });
                }}
                onPairContextMenu={(e, pair) => {
                  const pairIds = [pair.startAsset.id, pair.endAsset.id];
                  const hasOverlap = pairIds.some((pid) => store.selectedIds.includes(pid));
                  const activeSel = hasOverlap ? store.selectedIds : pairIds;
                  setContextMenu({
                    open: true,
                    x: e.clientX,
                    y: e.clientY,
                    targetType: activeSel.length >= 2 ? 'multi' : 'asset',
                    targetId: pair.startAsset.id,
                  });
                }}
                onCollectionContextMenu={(e, id) => {
                  const activeSel = store.selectedIds.includes(id) ? store.selectedIds : [id];
                  setContextMenu({
                    open: true,
                    x: e.clientX,
                    y: e.clientY,
                    targetType: activeSel.length >= 2 ? 'multi' : 'collection',
                    targetId: id,
                  });
                }}
                onCanvasContextMenu={(e) =>
                  setContextMenu({
                    open: true,
                    x: e.clientX,
                    y: e.clientY,
                    targetType: 'canvas',
                  })
                }
                onOpenImport={() => store.setRoute('import')}
                activeCollection={activeCollection}
                i2iPairs={store.activeCollectionPairs}
                onOpenPairing={(colId) => store.openPairing(colId)}
                onOpenDatasetConfig={(col) => setDatasetConfigColId(col.id)}
                onOpenPushTrain={(col) => setPushTrainTarget({ colId: col.id, locked: true })}
                onOpenPairCompare={(pair) => {
                  if (activeCollection) {
                    setComparingPair({ collectionId: activeCollection.id, pairId: pair.id });
                  }
                }}
                onOpenTransferCollection={(col) =>
                  setTransferModal({ kind: 'collection-push', collection: col })
                }
                onOpenPullFromCollection={(col) =>
                  setTransferModal({ kind: 'collection-pull', collection: col })
                }
                onUpdateAssetCaption={(id, cap) => {
                  if (isActiveMergedReadOnly) {
                    blockMergedMutation('编辑描述');
                    return;
                  }
                  store.updateAssetCaption(id, cap);
                }}
                getCollectionAssetCount={store.getCollectionAssetCount}
                getCollectionCoverUrl={store.getCollectionCoverUrl}
                collectionSort={store.canvasCollectionSort}
                onCollectionSortChange={store.setCanvasCollectionSort}
              />

              {(() => {
                const { assetIds, collectionIds } = partitionSelection(
                  store.selectedIds,
                  store.allActiveAssets,
                  store.collections
                );
                if (assetIds.length === 0 && collectionIds.length === 0) return null;
                const total = assetIds.length + collectionIds.length;
                return (
                  <div
                    className="selection-action-bar"
                    onPointerDown={(e) => e.stopPropagation()}
                  >
                    <span className="selection-action-count">
                      {assetIds.length > 0 && collectionIds.length > 0
                        ? `已选 ${total} 项（${assetIds.length} 素材 · ${collectionIds.length} 集合）`
                        : assetIds.length > 0
                          ? `已选 ${assetIds.length} 项素材`
                          : `已选 ${collectionIds.length} 个集合`}
                    </span>
                    <div className="selection-action-btns">
                      {assetIds.length > 0 && (
                        <button
                          type="button"
                          className="pairing-btn"
                          onClick={() =>
                            setTransferModal({ kind: 'assets', assetIds: [...assetIds] })
                          }
                        >
                          <MaterialIcon
                            name="drive_file_move"
                            size={15}
                            style={{ color: '#a8c7fa' }}
                          />
                          <span>加入 / 移动到集合…</span>
                        </button>
                      )}
                      {collectionIds.length > 0 && (
                        <>
                          <button
                            type="button"
                            className="pairing-btn"
                            title="原地复制一份相同的集合"
                            onClick={() => duplicateCollectionsInPlace(collectionIds)}
                          >
                            <MaterialIcon name="content_copy" size={15} />
                            <span>创建副本</span>
                          </button>
                          {store.route === 'collection' && (
                            <button
                              type="button"
                              className="pairing-btn"
                              onClick={() => moveCollectionsToSelection(collectionIds)}
                            >
                              <MaterialIcon name="drive_file_move" size={15} />
                              <span>移到当前集合</span>
                            </button>
                          )}
                          <button
                            type="button"
                            className="pairing-btn"
                            onClick={() => moveCollectionsToSelection(collectionIds, null)}
                          >
                            <MaterialIcon name="drive_folder_upload" size={15} />
                            <span>移到根目录</span>
                          </button>
                        </>
                      )}
                      {assetIds.length > 0 && (
                        <button
                          type="button"
                          className="pairing-btn"
                          onClick={() =>
                            setPendingCreateCollection({
                              kind: 'fromSelection',
                              assetIds: [...assetIds],
                            })
                          }
                        >
                          <MaterialIcon name="create_new_folder" size={15} />
                          <span>新建集合</span>
                        </button>
                      )}
                      <button
                        type="button"
                        className="pairing-btn"
                        onClick={store.clearSelection}
                      >
                        <MaterialIcon name="deselect" size={15} />
                        <span>取消选择</span>
                      </button>
                    </div>
                  </div>
                );
              })()}

              {store.appSettings.showPromptComposer && (
              <PromptComposer
                promptText={store.promptText}
                onPromptTextChange={store.setPromptText}
                attachments={attachmentAssets}
                allAssets={store.allActiveAssets}
                startFrame={startFrameAsset}
                endFrame={endFrameAsset}
                onSetStartFrame={store.setStartFrameId}
                onSetEndFrame={store.setEndFrameId}
                onRemoveAttachment={(id) => {
                  store.setPromptAttachments((prev) => prev.filter((x) => x !== id));
                  if (store.selectedIds.includes(id)) {
                    store.syncSelectionAndAttachments(store.selectedIds.filter((x) => x !== id));
                  }
                }}
                onClearAllAttachments={store.clearSelection}
                onAddAttachments={store.addAssetToPrompt}
                promptSettings={store.promptSettings}
                onPromptSettingsChange={store.setPromptSettings}
                agentConfig={store.agentConfig}
                onAgentConfigChange={store.setAgentConfig}
                isDragOverPrompt={dragState.active && dragState.dropTargetType === 'prompt'}
                dragCount={dragState.assetIds.length}
                onSubmit={() => {
                  const text = store.promptText.trim();
                  if (store.agentConfig.enabled && text) {
                    store.setAgentConfig((prev) => ({ ...prev, sidebarOpen: true }));
                    store.sendAgentMessage(store.activeAgentSessionId, text).catch(() => {});
                    store.setPromptText('');
                    return;
                  }
                  store.submitPrompt();
                }}
                onTriggerUpload={() => fileInputRef.current?.click()}
              />
              )}
            </>
          )}
        </main>

        {/* Right Docked Agent Sidebar */}
        {store.route !== 'trash' && store.route !== 'privacy' && store.route !== 'mask' && (
          <AgentSidebar
            config={store.agentConfig}
            sessions={store.agentSessions}
            activeSessionId={store.activeAgentSessionId}
            selectedIds={store.selectedIds}
            allAssets={store.allActiveAssets}
            servers={store.servers}
            trainingJobs={store.trainingJobs}
            onChange={store.setAgentConfig}
            onSelectSession={store.setActiveAgentSessionId}
            onCreateSession={() => store.createAgentSession()}
            onUpdateModel={store.updateAgentSessionModel}
            onAppendMessage={store.appendAgentMessage}
            onUpdateMessage={store.updateAgentMessage}
            onSendMessage={store.sendAgentMessage}
            onRunAgentPrompt={(goal) =>
              store.submitPrompt(goal, store.agentConfig.defaultMode)
            }
            onAgentUpscale={(ids) => {
              store.upscaleAssets(ids);
              return ids.length;
            }}
            onAgentCaption={(ids) => {
              store.captionAssets(ids);
              return ids.length;
            }}
            onAgentToggleModal={() => {
              const modalSrv = store.servers.find((s) => s.kind === 'modal');
              if (!modalSrv) return '未找到 Modal 实例';
              store.toggleServerPower(modalSrv.id);
              return modalSrv.status === 'offline'
                ? `正在唤醒 ${modalSrv.name} (${modalSrv.gpu || 'L40S'})`
                : `正在停止并释放 ${modalSrv.name}`;
            }}
            onAgentOpenPushTrain={() => {
              const targetCol =
                store.collections.find((c) => !c.trashed && c.id === store.activeCollectionId) ||
                store.collections.find((c) => !c.trashed && c.parentId === null);
              if (targetCol) setPushTrainTarget({ colId: targetCol.id, locked: true });
            }}
          />
        )}
      </div>

      {/* Fullscreen Asset Editor Overlay (/edit/<id>) */}
      {editingAsset && (
        <AssetEditor
          asset={editingAsset}
          allAssets={store.allActiveAssets}
          subMode={store.editorSubMode}
          onSubModeChange={store.setEditorSubMode}
          onSelectAsset={(id) => store.openAssetEditor(id, 'view')}
          onBack={store.navigateBack}
          onRename={(id, nextTitle) => {
            if (isActiveMergedReadOnly) {
              blockMergedMutation('重命名');
              return;
            }
            store.renameAsset(id, nextTitle);
          }}
          onToggleFavorite={store.toggleFavoriteAsset}
          onDownload={(a) => downloadAssetMock(a)}
          onTrash={(id) => {
            if (isActiveMergedReadOnly && !isDirectMergedAsset(id)) {
              blockMergedMutation('删除内容');
              return;
            }
            store.trashAssets([id]);
          }}
          onRunEdit={(prompt) => {
            if (isActiveMergedReadOnly) {
              blockMergedMutation('生成内容');
              return;
            }
            store.submitPrompt(prompt, 'image');
          }}
          onUpscaleAsset={(id) => {
            if (isActiveMergedReadOnly) {
              blockMergedMutation('放大');
              return;
            }
            store.upscaleAssets([id]);
          }}
          onApplyCrop={(id, box) => {
            if (isActiveMergedReadOnly) {
              blockMergedMutation('裁剪');
              return;
            }
            store.applyAssetCrop(id, box);
          }}
          onRestoreCrop={(id) => {
            if (isActiveMergedReadOnly) {
              blockMergedMutation('恢复裁剪');
              return;
            }
            store.restoreAssetCrop(id);
          }}
          onOpenCropModal={(id) => {
            if (isActiveMergedReadOnly) {
              blockMergedMutation('裁剪');
              return;
            }
            setCropModalAssetId(id);
          }}
          onOpenCaptionModal={(id) => {
            if (isActiveMergedReadOnly) {
              blockMergedMutation('编辑描述');
              return;
            }
            setCaptionModalAssetId(id);
          }}
          onSaveDescription={store.updateAssetDescription}
          onLoadI2iInstructions={store.loadAssetI2iInstructions}
          onSaveI2iInstruction={store.saveAssetI2iInstruction}
          onGenerateCaption={async (id, modelName, mode) => {
            await store.captionAssets([id], modelName, mode);
          }}
          onApplyAssetMask={(id, file, maskData, maskBase) => {
            // Merged datasets may edit the mask of existing images in place,
            // but still cannot add or remove images.
            return store.applyAssetMask(id, file, maskData, maskBase);
          }}
          onCreateMaskedAsset={(collectionId, file, maskData, maskBase) => {
            if (isActiveMergedReadOnly) {
              store.showToast('合并数据集不能新增或删除图像，仅可修改现有图像的打码');
              return Promise.resolve(null);
            }
            return store.createMaskedAsset(collectionId, file, maskData, maskBase);
          }}
        />
      )}

      {/* Drag Preview Ghost + "添加到集合" Pill */}
      {dragState.active && (dragPreviewAssets.length > 0 || dragPreviewCollections.length > 0) && (
        <div
          className="drag-preview"
          style={{ left: `${dragState.currentX}px`, top: `${dragState.currentY}px` }}
        >
          <div className="drag-preview-stack">
            {dragPreviewAssets.slice(0, 2).map((item, idx) => (
              <img
                key={item.id}
                src={item.thumbnailUrl}
                alt=""
                className="drag-preview-img"
                style={{
                  transform: idx === 1 ? 'rotate(6deg) translate(6px, 4px)' : 'rotate(-3deg)',
                }}
              />
            ))}
            {dragPreviewAssets.length < 2 &&
              dragPreviewCollections.slice(0, 2 - dragPreviewAssets.length).map((col, idx) => {
                const cover = store.getCollectionCoverUrl(col.id);
                const stackIdx = dragPreviewAssets.length + idx;
                const transform =
                  stackIdx === 1 ? 'rotate(6deg) translate(6px, 4px)' : 'rotate(-3deg)';
                return cover ? (
                  <img
                    key={col.id}
                    src={cover}
                    alt=""
                    className="drag-preview-img"
                    style={{ transform }}
                  />
                ) : (
                  <div
                    key={col.id}
                    className="drag-preview-img"
                    style={{
                      transform,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      background: '#202124',
                      color: 'rgba(255,255,255,0.65)',
                    }}
                  >
                    <MaterialIcon name="folder" size={22} />
                  </div>
                );
              })}
            {dragState.assetIds.length > 1 && (
              <span className="drag-preview-count">{dragState.assetIds.length}</span>
            )}
          </div>
          {dragState.dropTargetType === 'collection' && (
            <div className="drop-action-label">
              {dragState.dropTargetId === '__root__'
                ? dragPreviewAssets.length > 0 && dragState.copyMode
                  ? '复制到库根目录'
                  : '移回库根目录'
                : dragPreviewAssets.length > 0 && dragState.copyMode
                  ? '复制到集合'
                  : dragPreviewAssets.length > 0
                    ? '移动到集合（按住 Option/Alt 复制）'
                    : '移动到集合'}
            </div>
          )}
        </div>
      )}

      {/* Right-Click Context Menu */}
      <ContextMenu
        menu={contextMenu}
        asset={menuAsset}
        collection={menuCollection}
        selectedCount={store.selectedIds.length}
        pairUpscaleTargets={(() => {
          if (
            store.route !== 'collection' ||
            store.activeCollectionPairs.length === 0 ||
            store.selectedIds.length <= 1
          ) {
            return null;
          }
          const selSet = new Set(store.selectedIds);
          const touched = store.activeCollectionPairs.filter(
            (p) => selSet.has(p.startAsset.id) || selSet.has(p.endAsset.id)
          );
          if (touched.length === 0) return null;
          const startIds = Array.from(new Set(touched.map((p) => p.startAsset.id)));
          const endIds = Array.from(new Set(touched.map((p) => p.endAsset.id)));
          const bothIds = Array.from(new Set([...startIds, ...endIds]));
          return { startIds, endIds, bothIds };
        })()}
        i2iCopySelection={(() => {
          if (
            store.route !== 'collection' ||
            activeCollection?.datasetType !== 'i2i' ||
            store.selectedIds.length <= 1
          ) {
            return null;
          }
          const selSet = new Set(store.selectedIds);
          const touched = store.activeCollectionPairs.filter(
            (p) => selSet.has(p.startAsset.id) || selSet.has(p.endAsset.id)
          );
          const startIds = Array.from(new Set(touched.map((p) => p.startAsset.id)));
          const endIds = Array.from(new Set(touched.map((p) => p.endAsset.id)));
          const allIds = Array.from(new Set([...store.selectedIds, ...startIds, ...endIds]));
          const selection: I2iCopySelection = {
            startIds,
            endIds,
            allIds,
            pairs: touched.map((p) => ({
              startAssetId: p.startAsset.id,
              endAssetId: p.endAsset.id,
              instruction: p.instruction || '',
            })),
          };
          return selection;
        })()}
        onCopyI2iSelection={(kind, selection) => {
          if (kind === 'pair') {
            internalClipboard.current = {
              kind: 'i2i-pairs',
              pairs: selection.pairs,
              mode: 'copy',
            };
            store.showToast(`已复制 ${selection.pairs.length} 对 Pair`);
            return;
          }
          const ids =
            kind === 'start'
              ? selection.startIds
              : kind === 'end'
                ? selection.endIds
                : selection.allIds;
          internalClipboard.current = {
            kind: 'items',
            ids: [...ids],
            mode: 'copy',
          };
          const label =
            kind === 'start' ? 'Start' : kind === 'end' ? 'End' : '单张图片';
          store.showToast(`已复制 ${ids.length} 张${label}`);
        }}
        onClose={() => setContextMenu((prev) => ({ ...prev, open: false }))}
        onFavoriteAsset={store.toggleFavoriteAsset}
        onFavoriteCollection={store.toggleFavoriteCollection}
        onReusePrompt={store.reusePromptFromAsset}
        onUpscaleAssets={(ids) => {
          if (isActiveMergedReadOnly) {
            blockMergedMutation('放大');
            return;
          }
          const batch = ids.length > 0 ? ids : store.selectedIds;
          store.upscaleAssets(batch);
        }}
        onCaptionAssets={(ids) => {
          if (isActiveMergedReadOnly) {
            blockMergedMutation('打标');
            return;
          }
          const batch = store.selectedIds.length > 1 ? store.selectedIds : ids;
          store.captionAssets(batch);
        }}
        onOpenCaptionAsset={(id) => {
          if (isActiveMergedReadOnly) {
            blockMergedMutation('编辑描述');
            return;
          }
          setCaptionModalAssetId(id);
        }}
        onCropAsset={(id) => {
          if (isActiveMergedReadOnly) {
            blockMergedMutation('裁剪');
            return;
          }
          setCropModalAssetId(id);
        }}
        onAutoCropAssets={(ids) => {
          if (isActiveMergedReadOnly) {
            blockMergedMutation('裁剪');
            return;
          }
          const batch = store.selectedIds.length > 1 ? store.selectedIds : ids;
          store.autoCropAssets(batch);
        }}
        onRestoreCropAsset={(id) => {
          if (isActiveMergedReadOnly) {
            blockMergedMutation('恢复裁剪');
            return;
          }
          store.restoreAssetCrop(id);
        }}
        onAddToPrompt={(ids) => {
          const batch = store.selectedIds.length > 1 ? store.selectedIds : ids;
          store.addAssetToPrompt(batch);
        }}
        onDownloadAsset={downloadAssetMock}
        onDownloadCollection={(col) => store.showToast(`已打包下载集合“${col.name}”`)}
        onOpenDatasetConfig={(col) => setDatasetConfigColId(col.id)}
        onOpenPushTrain={(col) => setPushTrainTarget({ colId: col.id, locked: true })}
        onExportDatasetZip={(col) => store.exportCollectionDataset(col.id, true)}
        onOpenTransferAssets={(ids) => {
          const batch = store.selectedIds.length > 1 ? store.selectedIds : ids;
          const assetBatch = batch.filter((id) =>
            store.allActiveAssets.some((a) => a.id === id)
          );
          if (assetBatch.length > 0) {
            setTransferModal({ kind: 'assets', assetIds: assetBatch });
          }
        }}
        onOpenTransferCollection={(col) =>
          setTransferModal({ kind: 'collection-push', collection: col })
        }
        onDuplicateCollection={(col) => {
          void store.duplicateCollections([col.id]);
        }}
        onOpenMaskDeskAsset={(id) => store.openMaskDesk({ assetIds: [id] })}
        onOpenMaskDeskCollection={(col) => store.openMaskDesk({ collectionId: col.id })}
        onOpenMaskDeskAssets={(ids) => {
          const batch = store.selectedIds.length > 1 ? store.selectedIds : ids;
          if (batch.length > 0) store.openMaskDesk({ assetIds: batch });
        }}
        onOpenPairing={(colId) => store.openPairing(colId)}
        onSendCollectionToPairing={(colId, side) => store.sendCollectionToPairing(colId, side)}
        onSendAssetsToPairing={(ids, side) => {
          const batch = store.selectedIds.length > 1 ? store.selectedIds : ids;
          store.sendAssetsToPairing(batch, side);
        }}
        onDuplicateAsset={(id) => {
          if (isActiveMergedReadOnly) {
            blockMergedMutation('复制素材');
            return;
          }
          store.duplicateAsset(id);
        }}
        onRenameAsset={(a) => {
          if (isActiveMergedReadOnly) {
            blockMergedMutation('重命名');
            return;
          }
          setRenameTarget({ kind: 'asset', id: a.id, value: a.title });
        }}
        onRenameCollection={(c: CollectionItem) =>
          setRenameTarget({ kind: 'collection', id: c.id, value: c.name })
        }
        onTrashAssets={(ids) => {
          const batch =
            store.selectedIds.length > 1
              ? store.selectedIds
              : ids.length > 0
                ? ids
                : store.selectedIds;
          trashSelection(batch);
        }}
        onTrashCollection={(id) => trashSelection([id])}
        onCreateCollection={() =>
          setPendingCreateCollection({
            kind: 'empty',
            parentId: store.route === 'collection' ? store.activeCollectionId : null,
          })
        }
        onCreateMergedDataset={() =>
          setMergeModal({
            initialMode: activeCollection?.datasetType === 'i2i' ? 'i2i' : 't2i',
            initialSourceIds: [],
          })
        }
        canMergeSelectedCollections={(() => {
          const selectedCols = store.selectedIds
            .map((id) => store.collections.find((c) => !c.trashed && c.id === id))
            .filter(Boolean) as CollectionItem[];
          if (selectedCols.length < 2) return false;
          const allI2i = selectedCols.every((c) => c.datasetType === 'i2i');
          const allT2iCompat = selectedCols.every(
            (c) => (c.datasetType || 'normal') === 'normal' || c.datasetType === 't2i'
          );
          return allI2i || allT2iCompat;
        })()}
        onCreateMergedFromSelection={() => {
          const selectedCols = store.selectedIds
            .map((id) => store.collections.find((c) => !c.trashed && c.id === id))
            .filter(Boolean) as CollectionItem[];
          const allI2i = selectedCols.length > 0 && selectedCols.every((c) => c.datasetType === 'i2i');
          setMergeModal({
            initialMode: allI2i ? 'i2i' : 't2i',
            initialSourceIds: selectedCols.map((c) => c.id),
          });
        }}
        onTriggerUpload={() => fileInputRef.current?.click()}
        onCreateCollectionFromSelection={() => {
          setPendingCreateCollection({
            kind: 'fromSelection',
            assetIds: [...store.selectedIds],
          });
        }}
        onBatchDownloadSelection={() => {
          const count = store.selectedIds.length;
          store.showToast(`已打包下载所选 ${count} 项内容`);
        }}
        onBatchDuplicateSelection={() => {
          store.duplicateAssets(store.selectedIds);
        }}
        onClearSelection={() => {
          store.clearSelection();
          setArchiveSelection([]);
        }}
        resolveArchiveSelection={resolveArchiveSelection}
        onRestoreSelected={store.restoreFromArchive}
        onDeleteSelected={store.deleteFromArchive}
      />

      {/* Popup Image Crop Modal */}
      <CropModal
        asset={cropModalAsset}
        siblingAssets={cropSiblingAssets}
        onClose={() => setCropModalAssetId(null)}
        onSelectAsset={(id) => setCropModalAssetId(id)}
        onApplyCrop={store.applyAssetCrop}
        onAutoCrop={async (id) => {
          await store.autoCropAssets([id]);
        }}
        onRestoreCrop={store.restoreAssetCrop}
      />

      {/* Popup Image Caption Modal */}
      <CaptionModal
        asset={captionModalAsset}
        siblingAssets={cropSiblingAssets}
        triggerWord={captionCollection?.triggerWord || ''}
        defaultMode={captionCollection?.captionMode || 'long'}
        field={
          captionCollection?.datasetType === 'i2i_val'
            ? 'caption'
            : 'description'
        }
        onClose={() => setCaptionModalAssetId(null)}
        onSelectAsset={(id) => setCaptionModalAssetId(id)}
        onSaveCaption={(id, value) =>
          captionCollection?.datasetType === 'i2i_val'
            ? store.updateAssetCaption(id, value)
            : store.updateAssetDescription(id, value)
        }
        onGenerateCaption={async (id, modelName, mode) => {
          await store.captionAssets([id], modelName, mode);
        }}
      />

      {/* Modals */}
      <CollectionTransferModal
        open={!!transferModal}
        direction={transferModal?.kind === 'collection-pull' ? 'pull' : 'push'}
        title={
          transferModal?.kind === 'assets'
            ? `将所选 ${transferModal.assetIds.length} 项加入集合`
            : transferModal?.kind === 'collection-push'
              ? `将“${transferModal.collection.name}”的图像加入其他集合`
              : transferModal?.kind === 'collection-pull'
                ? `从其他集合导入图像到“${transferModal.collection.name}”`
                : ''
        }
        subtitle={
          transferModal?.kind === 'collection-pull'
            ? '默认采用复制导入（自动跳过 SHA-256 相同的重复图像），不会破坏源集合'
            : '默认采用复制加入（自动跳过目标内已有的相同图像），也可切换为移动'
        }
        collections={store.collections}
        excludeCollectionId={
          transferModal?.kind === 'collection-push' || transferModal?.kind === 'collection-pull'
            ? transferModal.collection.id
            : null
        }
        allowRootLibrary={transferModal?.kind !== 'collection-pull'}
        defaultMode="copy"
        getCollectionAssetCount={store.getCollectionAssetCount}
        getCollectionCoverUrl={store.getCollectionCoverUrl}
        onClose={() => setTransferModal(null)}
        onConfirm={async (chosenColId, mode) => {
          if (!transferModal) return;
          if (transferModal.kind === 'assets') {
            if (mode === 'copy') {
              await store.copyAssetsToCollection(transferModal.assetIds, chosenColId);
            } else {
              store.moveAssetsToCollection(transferModal.assetIds, chosenColId);
            }
            store.clearSelection();
          } else if (transferModal.kind === 'collection-push') {
            await store.transferCollectionAssets(
              transferModal.collection.id,
              chosenColId,
              mode
            );
          } else if (transferModal.kind === 'collection-pull' && chosenColId) {
            await store.transferCollectionAssets(
              chosenColId,
              transferModal.collection.id,
              mode
            );
          }
        }}
        onCreateAndConfirm={
          transferModal?.kind === 'collection-pull'
            ? undefined
            : async (newName, mode) => {
                if (!transferModal) return;
                const created = await store.createCollection(newName, null);
                if (!created) return;
                if (transferModal.kind === 'assets') {
                  if (mode === 'copy') {
                    await store.copyAssetsToCollection(transferModal.assetIds, created.id);
                  } else {
                    store.moveAssetsToCollection(transferModal.assetIds, created.id);
                  }
                  store.clearSelection();
                } else if (transferModal.kind === 'collection-push') {
                  await store.transferCollectionAssets(
                    transferModal.collection.id,
                    created.id,
                    mode
                  );
                }
              }
        }
      />

      <RenameModal
        open={!!renameTarget}
        label={
          renameTarget?.kind === 'collection'
            ? '重命名集合'
            : renameTarget?.kind === 'workspace'
              ? '重命名工作区'
              : '重命名媒体'
        }
        initialValue={renameTarget?.value || ''}
        onClose={() => setRenameTarget(null)}
        onConfirm={(val) => {
          if (!renameTarget) return;
          if (renameTarget.kind === 'asset') store.renameAsset(renameTarget.id, val);
          else if (renameTarget.kind === 'workspace') store.renameWorkspace(renameTarget.id, val);
          else store.renameCollection(renameTarget.id, val);
        }}
      />

      <RenameModal
        open={!!pendingCreateCollection}
        label={
          pendingCreateCollection?.kind === 'pairing'
            ? '新建 I2I 配对数据集'
            : pendingCreateCollection?.kind === 'fromSelection'
              ? `用所选 ${pendingCreateCollection.assetIds.length} 项新建集合`
              : pendingCreateCollection?.parentId
                ? '新建子集合'
                : '新建集合'
        }
        initialValue={
          pendingCreateCollection?.kind === 'pairing' ? '新建 I2I 配对' : '未命名的集合'
        }
        placeholder="输入集合名称"
        confirmLabel="创建"
        onClose={() => setPendingCreateCollection(null)}
        onConfirm={(val) => {
          if (!pendingCreateCollection) return;
          if (pendingCreateCollection.kind === 'empty') {
            void store.createCollection(val, pendingCreateCollection.parentId);
          } else if (pendingCreateCollection.kind === 'fromSelection') {
            void store.createCollectionFromSelection(pendingCreateCollection.assetIds, val);
          } else {
            void store.createPairingProject(val);
          }
        }}
      />

      <MergeDatasetModal
        open={!!mergeModal}
        initialMode={mergeModal?.initialMode || 't2i'}
        initialSourceIds={mergeModal?.initialSourceIds || []}
        allCollections={store.collections}
        getCollectionAssetCount={store.getCollectionAssetCount}
        getResolvedCollectionAssets={store.getResolvedCollectionAssets}
        getResolvedCollectionPairs={store.getResolvedCollectionPairs}
        onClose={() => setMergeModal(null)}
        onCreate={async ({ name, datasetType, triggerWord, sourceCollectionIds }) => {
          const created = await store.createCollection(
            name,
            null,
            datasetType,
            sourceCollectionIds
          );
          if (created && triggerWord) {
            store.updateCollectionDatasetConfig(created.id, { triggerWord });
          }
          if (created) {
            store.clearSelection();
            store.openCollection(created.id);
          }
        }}
      />

      {(() => {
        const cfgCol = store.collections.find((c) => c.id === datasetConfigColId) || null;
        const cfgResolvedAssets = cfgCol ? store.getResolvedCollectionAssets(cfgCol.id) : [];
        const cfgPairs =
          cfgCol?.datasetType === 'i2i' ? store.getResolvedCollectionPairs(cfgCol.id) : [];
        const isI2iMode = cfgCol?.datasetType === 'i2i';
        const itemCount = isI2iMode ? cfgPairs.length : cfgResolvedAssets.length;
        const upscaledCount = isI2iMode
          ? cfgPairs.filter((p) => p.endAsset.upscaled).length
          : cfgResolvedAssets.filter((a) => a.upscaled).length;
        const captionedCount = isI2iMode
          ? cfgPairs.filter(
              (p) =>
                Boolean(p.instruction.trim()) ||
                Boolean((p.endAsset.description || '').trim())
            ).length
          : cfgResolvedAssets.filter((a) =>
              Boolean((a.description || '').trim())
            ).length;
        return (
          <DatasetConfigModal
            open={!!datasetConfigColId}
            collection={cfgCol}
            allCollections={store.collections}
            itemCount={itemCount}
            upscaledCount={upscaledCount}
            captionedCount={captionedCount}
            getCollectionAssetCount={store.getCollectionAssetCount}
            onClose={() => setDatasetConfigColId(null)}
            onSave={store.updateCollectionDatasetConfig}
            onExportZip={store.exportCollectionDataset}
            onOpenPairing={(colId) => store.openPairing(colId)}
            onOpenPushTrain={(col) => {
              setDatasetConfigColId(null);
              setPushTrainTarget({ colId: col.id, locked: true });
            }}
          />
        );
      })()}

      {(() => {
        const pushCol = pushTrainTarget
          ? store.collections.find((c) => c.id === pushTrainTarget.colId) || null
          : null;
        return (
          <PushTrainModal
            open={!!pushTrainTarget}
            collection={pushCol}
            lockDataset={Boolean(pushTrainTarget?.locked)}
            template={pushTrainTarget?.template || null}
            collections={store.collections}
            allActiveAssets={store.allActiveAssets}
            getDescendantCollectionIds={store.getDescendantCollectionIds}
            getResolvedCollectionAssets={store.getResolvedCollectionAssets}
            getResolvedCollectionPairs={store.getResolvedCollectionPairs}
            servers={store.servers}
            onOpenCollection={(colId) => {
              setPushTrainTarget(null);
              store.openCollection(colId);
            }}
            onCreateValidationCollection={async (name, datasetType) => {
              const created = await store.createCollection(name, null, datasetType);
              if (created) {
                setPushTrainTarget(null);
                store.openCollection(created.id);
              }
              return created;
            }}
            onClose={() => setPushTrainTarget(null)}
            onSubmit={(input) => {
              store.enqueueTrainingJob(input);
              store.setRoute('training');
            }}
          />
        );
      })()}

      {(() => {
        if (!comparingPair) return null;
        const pair = store
          .getResolvedCollectionPairs(comparingPair.collectionId)
          .find((item) => item.id === comparingPair.pairId);
        if (!pair) return null;
        const compareCol = store.collections.find(
          (c) => c.id === comparingPair.collectionId
        );
        const isMergedCompare =
          Boolean(pair.isInherited) ||
          Boolean(
            compareCol &&
              getCollectionSourceTag(compareCol, store.collections)?.kind === 'merged'
          );
        const ownerColId = pair.sourceCollectionId || comparingPair.collectionId;
        const navPairs = store.getResolvedCollectionPairs(comparingPair.collectionId);
        const navIndex = navPairs.findIndex((item) => item.id === pair.id);
        const totalPairs = navPairs.length;
        const canNavigate = totalPairs > 1 && navIndex >= 0;
        const goPrev = () => {
          if (!canNavigate) return;
          const prev = navPairs[(navIndex - 1 + totalPairs) % totalPairs];
          setComparingPair({ collectionId: comparingPair.collectionId, pairId: prev.id });
        };
        const goNext = () => {
          if (!canNavigate) return;
          const nxt = navPairs[(navIndex + 1) % totalPairs];
          setComparingPair({ collectionId: comparingPair.collectionId, pairId: nxt.id });
        };
        return (
          <PairCompareModal
            pairNumber={pair.pairNumber}
            counterLabel={canNavigate ? `${navIndex + 1} / ${totalPairs}` : undefined}
            onPrev={canNavigate ? goPrev : undefined}
            onNext={canNavigate ? goNext : undefined}
            subtitle={
              isMergedCompare
                ? `来自源子数据集“${pair.sourceCollectionName || '子数据集'}” · 指令可在此修改并同步回源，增减图像请前往源数据集`
                : undefined
            }
            startAsset={pair.startAsset}
            endAsset={pair.endAsset}
            instruction={pair.instruction}
            busy={comparingBusy}
            onClose={() => setComparingPair(null)}
            onSave={async (nextInst) => {
              setComparingBusy(true);
              try {
                const res = await apiClient.updatePairingPair(
                  ownerColId,
                  pair.id,
                  nextInst
                );
                store.syncCollectionI2IPairs(ownerColId, res.pairs);
                store.showToast(
                  isMergedCompare
                    ? `已同步更新源数据集“${pair.sourceCollectionName || ''}”的指令`
                    : '已保存编辑指令'
                );
              } catch (err) {
                store.showToast(`保存指令失败：${err instanceof Error ? err.message : String(err)}`);
              } finally {
                setComparingBusy(false);
              }
            }}
            onUnpair={
              isMergedCompare
                ? undefined
                : async () => {
                    setComparingBusy(true);
                    try {
                      const res = await apiClient.deletePairingPair(
                        ownerColId,
                        pair.id
                      );
                      store.syncCollectionI2IPairs(ownerColId, res.pairs);
                      setComparingPair(null);
                      store.showToast('已拆开该配对');
                    } catch (err) {
                      store.showToast(`拆开配对失败：${err instanceof Error ? err.message : String(err)}`);
                    } finally {
                      setComparingBusy(false);
                    }
                  }
            }
          />
        );
      })()}

      {/* Floating Batch Upscale Progress Pill (zero layout shift) */}
      {store.upscaleJob && (() => {
        const job = store.upscaleJob;
        const isActive = job.status === 'running' || job.status === 'canceling';
        const isPartial =
          job.status === 'partial' || (!isActive && job.failed > 0 && job.completed > 0);
        const isFailed = job.status === 'failed';
        const doneTotal = job.completed + job.failed;
        const overallPct =
          job.total > 0
            ? isActive
              ? Math.min(
                  100,
                  Math.round(
                    ((doneTotal + (job.currentAssetId ? job.currentPercent / 100 : 0)) /
                      job.total) *
                      100
                  )
                )
              : Math.min(100, Math.round((job.completed / job.total) * 100))
            : 0;
        const pillClass = `upscale-progress-pill${
          isPartial ? ' partial' : isFailed ? ' failed' : ''
        }`;
        const iconName = isActive
          ? 'progress_activity'
          : isFailed
            ? 'error_outline'
            : isPartial
              ? 'warning_amber'
              : 'check_circle';
        const iconColor = isFailed ? '#f87171' : isPartial ? '#fdd663' : '#34d399';
        const titleText = isActive
          ? `SeedVR2 放大中 ${doneTotal}/${job.total}`
          : job.status === 'canceled'
            ? `已停止放大 (${job.completed}/${job.total})`
            : isFailed
              ? `放大失败 (${job.failed}/${job.total})`
              : isPartial
                ? `部分失败 · 成功 ${job.completed}/${job.total}（失败 ${job.failed}）`
                : `放大完成 (${job.completed}/${job.total})`;
        return (
          <div className={pillClass} role="status" aria-live="polite">
            <div className="upscale-progress-head">
              <div className="upscale-progress-title">
                <MaterialIcon
                  name={iconName}
                  size={16}
                  className={isActive ? 'spin' : undefined}
                  style={{ color: iconColor }}
                />
                <span>{titleText}</span>
              </div>
              {isActive ? (
                <button
                  type="button"
                  className="upscale-progress-action danger"
                  disabled={job.status === 'canceling'}
                  onClick={() => store.cancelUpscaleJob()}
                >
                  {job.status === 'canceling' ? '停止中…' : '停止'}
                </button>
              ) : (
                <div className="upscale-progress-actions">
                  {job.failedIds && job.failedIds.length > 0 && (
                    <button
                      type="button"
                      className="upscale-progress-action warn"
                      onClick={() => store.upscaleAssets(job.failedIds, job.scale)}
                    >
                      重试失败 ({job.failedIds.length})
                    </button>
                  )}
                  <button
                    type="button"
                    className="upscale-progress-action"
                    onClick={store.dismissUpscaleJob}
                  >
                    关闭
                  </button>
                </div>
              )}
            </div>
            <div className="upscale-progress-sub" title={job.error || job.currentStage}>
              {isActive && job.currentAssetTitle
                ? `${job.currentAssetTitle} · ${job.currentStage} (${job.currentPercent}%)`
                : job.currentStage || job.error}
            </div>
            <div className="upscale-progress-track">
              <div className="upscale-progress-fill" style={{ width: `${overallPct}%` }} />
            </div>
          </div>
        );
      })()}

      {/* Toast Stack */}
      <div className="flow-toast-stack" aria-live="polite">
        {store.toasts.map((t) => (
          <div key={t.id} className="flow-toast">
            <span>{t.message}</span>
            {t.undo && (
              <button
                type="button"
                style={{ color: '#a8c7fa', fontWeight: 600 }}
                onClick={() => {
                  t.undo?.();
                  store.dismissToast(t.id);
                }}
              >
                撤销
              </button>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

export default App;
