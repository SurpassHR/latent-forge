import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { apiClient } from '../services/apiClient';
import type {
  CollectionItem,
  MediaAsset,
  PairingPairItem,
  PairingSide,
  PairingState,
} from '../types/flow';
import { MaterialIcon } from './MaterialIcon';
import { LazyImage } from './LazyImage';
import { FilterSelect } from './FilterSelect';
import { CascadeMenu, type CascadeMenuItem } from './CascadeMenu';
import { getCollectionSourceTag } from '../utils/sourceTag';

interface PairingViewProps {
  collections: CollectionItem[];
  activeCollectionId: string | null;
  refreshTick: number;
  onSelectCollection: (collectionId: string) => void;
  onOpenCollection?: (collectionId: string) => void;
  onCreateProject: () => Promise<CollectionItem | null>;
  onOpenDatasetConfig: (col: CollectionItem) => void;
  onExportDatasetZip: (col: CollectionItem) => void;
  onOpenPushTrain: (col: CollectionItem) => void;
  onOpenCropModal: (assetId: string) => void;
  onPairsSynced?: (collectionId: string, pairs: PairingPairItem[]) => void;
  onToast: (msg: string) => void;
}

type UndoEntry =
  | {
      kind: 'pair';
      pairId: string;
      startAssetId: string;
      endAssetId: string;
      instruction: string;
    }
  | {
      kind: 'unpair';
      startAssetId: string;
      endAssetId: string;
      instruction: string;
    };

type CompareModalState =
  | null
  | { kind: 'pending'; startAsset: MediaAsset; endAsset: MediaAsset; ratioDiffPct: number }
  | { kind: 'existing'; pairId: string };

const ASPECT_TOLERANCE_PCT = 2.0;

function parseAssetRatio(asset: MediaAsset): number {
  if (asset.dimensions && asset.dimensions.includes('x')) {
    const [wRaw, hRaw] = asset.dimensions.toLowerCase().split('x');
    const w = Number(wRaw);
    const h = Number(hRaw);
    if (w > 0 && h > 0) return w / h;
  }
  return asset.numericRatio > 0 ? asset.numericRatio : 1;
}

function ratioDiffPct(startAsset: MediaAsset, endAsset: MediaAsset): number {
  const rs = parseAssetRatio(startAsset);
  const re = parseAssetRatio(endAsset);
  if (rs <= 0 || re <= 0) return 100;
  return (Math.abs(rs - re) / rs) * 100;
}

function fullMediaUrl(asset: MediaAsset): string {
  const raw = asset.thumbnailUrl || '';
  if (raw.startsWith('/media/')) {
    const qIdx = raw.indexOf('?');
    const qs = qIdx >= 0 ? raw.slice(qIdx) : '';
    return `/media/${asset.id}${qs}`;
  }
  return raw;
}

export const PairingView: React.FC<PairingViewProps> = ({
  collections,
  activeCollectionId,
  refreshTick,
  onSelectCollection,
  onOpenCollection,
  onCreateProject,
  onOpenDatasetConfig,
  onExportDatasetZip,
  onOpenPushTrain,
  onOpenCropModal,
  onPairsSynced,
  onToast,
}) => {
  const i2iCollections = useMemo(
    () => collections.filter((c) => !c.trashed && c.datasetType === 'i2i'),
    [collections]
  );
  const sourceCollections = useMemo(
    () => collections.filter((c) => !c.trashed && c.id !== activeCollectionId),
    [collections, activeCollectionId]
  );
  const findSourceCollection = useCallback(
    (asset: MediaAsset) => {
      const cid = asset.collectionId;
      if (!cid || !activeCollectionId || cid === activeCollectionId) return null;
      const col = collections.find((c) => c.id === cid);
      if (!col || col.trashed) return null;
      return col;
    },
    [activeCollectionId, collections]
  );
  const i2iTreeItems = useMemo<CascadeMenuItem[]>(() => {
    const labelFor = (col: CollectionItem) =>
      `${col.name}${col.triggerWord ? ` (${col.triggerWord})` : ''}`;
    const ids = new Set(i2iCollections.map((c) => c.id));
    const childrenByParent = new Map<string, CollectionItem[]>();
    for (const col of i2iCollections) {
      const key = col.parentId && ids.has(col.parentId) ? col.parentId : '';
      const list = childrenByParent.get(key) || [];
      list.push(col);
      childrenByParent.set(key, list);
    }
    const build = (parentId: string, guard: Set<string>): CascadeMenuItem[] =>
      (childrenByParent.get(parentId) || []).map((col) => {
        const children = build(col.id, new Set(guard).add(col.id));
        return {
          id: col.id,
          label: labelFor(col),
          children: children.length > 0 ? children : undefined,
        };
      });
    return build('', new Set<string>());
  }, [i2iCollections]);
  const activeCollection = useMemo(
    () => i2iCollections.find((c) => c.id === activeCollectionId) || null,
    [i2iCollections, activeCollectionId]
  );
  const sourceTag = activeCollection
    ? getCollectionSourceTag(activeCollection, collections)
    : null;

  const [pairingState, setPairingState] = useState<PairingState | null>(null);
  const activeStateMatches = Boolean(
    pairingState && pairingState.collection.id === activeCollectionId
  );
  const linkedPoolI2i = activeStateMatches
    ? Boolean(pairingState?.linkedPoolI2i)
    : sourceTag?.kind === 'paired';
  const isMergedActive = activeStateMatches
    ? Boolean(pairingState?.isMerged)
    : sourceTag?.kind === 'merged';
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [selectedStartId, setSelectedStartId] = useState<string | null>(null);
  const [hoveredEndId, setHoveredEndId] = useState<string | null>(null);
  const [draggedStartId, setDraggedStartId] = useState<string | null>(null);
  const [dragOverEndId, setDragOverEndId] = useState<string | null>(null);
  const [undoStack, setUndoStack] = useState<UndoEntry[]>([]);

  // Compare modal state
  const [compareModal, setCompareModal] = useState<CompareModalState>(null);
  const [sliderPct, setSliderPct] = useState(50);
  const [flashStart, setFlashStart] = useState(false);
  const [modalInstruction, setModalInstruction] = useState('');

  const compareStageRef = useRef<HTMLDivElement>(null);

  const loadState = useCallback(
    async (colId: string, silent = false) => {
      if (!silent) setLoading(true);
      try {
        const next = await apiClient.getPairingState(colId);
        setPairingState(next);
        onPairsSynced?.(colId, next.pairs);
      } catch (err) {
        onToast(`加载配对工作区失败：${err instanceof Error ? err.message : String(err)}`);
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [onPairsSynced, onToast]
  );

  // Auto-select first available I2I collection if none selected
  useEffect(() => {
    if (!activeCollectionId && i2iCollections.length > 0) {
      onSelectCollection(i2iCollections[0].id);
    }
  }, [activeCollectionId, i2iCollections, onSelectCollection]);

  // Reset undo history when switching projects
  useEffect(() => {
    setUndoStack([]);
    setCompareModal(null);
    setHoveredEndId(null);
    setSelectedStartId(null);
  }, [activeCollectionId]);

  useEffect(() => {
    if (!activeCollectionId) {
      setPairingState(null);
      return;
    }
    loadState(activeCollectionId);
  }, [activeCollectionId, refreshTick, loadState]);

  // Auto-pick first unpaired Start asset when selection becomes invalid
  useEffect(() => {
    const pool = pairingState?.startPool || [];
    if (pool.length === 0) {
      if (selectedStartId !== null) setSelectedStartId(null);
      return;
    }
    if (!selectedStartId || !pool.some((a) => a.id === selectedStartId)) {
      setSelectedStartId(pool[0].id);
    }
  }, [pairingState?.startPool, selectedStartId]);

  const selectedStartAsset = useMemo(
    () => (pairingState?.startPool || []).find((a) => a.id === selectedStartId) || null,
    [pairingState?.startPool, selectedStartId]
  );

  const sortedEndPool = useMemo(() => {
    const pool = [...(pairingState?.endPool || [])];
    if (!selectedStartAsset) return pool;
    return pool.sort((a, b) => {
      const compatA = ratioDiffPct(selectedStartAsset, a) <= ASPECT_TOLERANCE_PCT ? 0 : 1;
      const compatB = ratioDiffPct(selectedStartAsset, b) <= ASPECT_TOLERANCE_PCT ? 0 : 1;
      if (compatA !== compatB) return compatA - compatB;
      return ratioDiffPct(selectedStartAsset, a) - ratioDiffPct(selectedStartAsset, b);
    });
  }, [pairingState?.endPool, selectedStartAsset]);

  const hoveredEndAsset = useMemo(
    () => sortedEndPool.find((a) => a.id === hoveredEndId) || null,
    [sortedEndPool, hoveredEndId]
  );

  const existingComparePair: PairingPairItem | null = useMemo(
    () =>
      compareModal?.kind === 'existing'
        ? (pairingState?.pairs || []).find((p) => p.id === compareModal.pairId) || null
        : null,
    [pairingState?.pairs, compareModal]
  );

  useEffect(() => {
    if (compareModal?.kind === 'existing' && existingComparePair) {
      setModalInstruction(
        existingComparePair.instruction ||
          existingComparePair.endAsset.caption ||
          ''
      );
      setSliderPct(50);
      setFlashStart(false);
    }
  }, [compareModal, existingComparePair]);

  const handleSnapPair = useCallback(
    (startId: string, endId: string) => {
      if (!activeCollectionId || busy) return;
      const startAsset = (pairingState?.startPool || []).find((a) => a.id === startId);
      const endAsset = (pairingState?.endPool || []).find((a) => a.id === endId);
      if (!startAsset || !endAsset) return;

      const diff = ratioDiffPct(startAsset, endAsset);
      if (diff > ASPECT_TOLERANCE_PCT) {
        onToast(
          `长宽比相差 ${diff.toFixed(1)}%（${startAsset.dimensions || startAsset.aspectRatio} vs ${
            endAsset.dimensions || endAsset.aspectRatio
          }），请先裁切到同比例`
        );
        return;
      }

      setDraggedStartId(null);
      setDragOverEndId(null);
      setModalInstruction(
        pairingState?.endInstructions?.[endAsset.id]?.trim() ||
          endAsset.caption ||
          ''
      );
      setSliderPct(50);
      setFlashStart(false);
      setCompareModal({
        kind: 'pending',
        startAsset,
        endAsset,
        ratioDiffPct: Number(diff.toFixed(2)),
      });
    },
    [activeCollectionId, busy, pairingState, onToast]
  );

  const handleConfirmPendingPair = useCallback(async () => {
    if (!activeCollectionId || busy || compareModal?.kind !== 'pending') return;
    const { startAsset, endAsset } = compareModal;
    const inst = modalInstruction.trim();
    const datasetInst = (pairingState?.endInstructions?.[endAsset.id] || '').trim();
    const defaultInst = datasetInst || (endAsset.caption || '').trim();
    const pairInstruction = inst === defaultInst ? '' : inst;
    setBusy(true);
    try {
      const res = await apiClient.createPairingPair(
        activeCollectionId,
        startAsset.id,
        endAsset.id,
        pairInstruction
      );
      setPairingState(res);
      onPairsSynced?.(activeCollectionId, res.pairs);
      setHoveredEndId(null);
      setDraggedStartId(null);
      setDragOverEndId(null);
      setCompareModal(null);
      if (res.createdPairId) {
        setUndoStack((prev) => [
          ...prev,
          {
            kind: 'pair',
            pairId: res.createdPairId!,
            startAssetId: startAsset.id,
            endAssetId: endAsset.id,
            instruction: pairInstruction,
          },
        ]);
      }
      setSelectedStartId(res.startPool[0]?.id || null);
      onToast(`已完成配对：${startAsset.title} ↔ ${endAsset.title}`);
    } catch (err) {
      onToast(`配对失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setBusy(false);
    }
  }, [activeCollectionId, busy, compareModal, modalInstruction, onToast]);

  const handleUnpair = useCallback(
    async (pair: PairingPairItem) => {
      if (!activeCollectionId || busy) return;
      if (pair.isInherited || isMergedActive) {
        onToast(`合并数据集为只读视图，请前往源数据集“${pair.sourceCollectionName || '子数据集'}”拆开`);
        return;
      }
      setBusy(true);
      try {
        const res = await apiClient.deletePairingPair(activeCollectionId, pair.id);
        setPairingState(res);
        onPairsSynced?.(activeCollectionId, res.pairs);
        setSelectedStartId(pair.startAsset.id);
        if (compareModal?.kind === 'existing' && compareModal.pairId === pair.id) {
          setCompareModal(null);
        }
        setUndoStack((prev) => [
          ...prev,
          {
            kind: 'unpair',
            startAssetId: pair.startAsset.id,
            endAssetId: pair.endAsset.id,
            instruction: pair.instruction,
          },
        ]);
        onToast(`已拆开 #${pair.pairNumber}`);
      } catch (err) {
        onToast(`拆开失败：${err instanceof Error ? err.message : String(err)}`);
      } finally {
        setBusy(false);
      }
    },
    [activeCollectionId, busy, compareModal, onToast]
  );

  const handleUndo = useCallback(async () => {
    if (!activeCollectionId || busy || undoStack.length === 0) return;
    const last = undoStack[undoStack.length - 1];
    setBusy(true);
    try {
      if (last.kind === 'pair') {
        const res = await apiClient.deletePairingPair(activeCollectionId, last.pairId);
        setPairingState(res);
        onPairsSynced?.(activeCollectionId, res.pairs);
        setSelectedStartId(last.startAssetId);
        onToast('已撤销上一步配对');
      } else {
        const res = await apiClient.createPairingPair(
          activeCollectionId,
          last.startAssetId,
          last.endAssetId,
          last.instruction
        );
        setPairingState(res);
        onPairsSynced?.(activeCollectionId, res.pairs);
        onToast('已恢复拆开的配对');
      }
      setUndoStack((prev) => prev.slice(0, -1));
    } catch (err) {
      onToast(`撤销失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setBusy(false);
    }
  }, [activeCollectionId, busy, undoStack, onToast]);

  const handleLoadFromCollection = useCallback(
    async (side: PairingSide, sourceCollectionId: string) => {
      if (!activeCollectionId || !sourceCollectionId) return;
      if (linkedPoolI2i) {
        onToast('图片由关联的普通数据集管理，请到对应源集合管理');
        return;
      }
      setBusy(true);
      try {
        const res = await apiClient.addPairingPoolFromCollection(
          activeCollectionId,
          side,
          sourceCollectionId
        );
        setPairingState(res);
        const srcName =
          collections.find((c) => c.id === sourceCollectionId)?.name || sourceCollectionId;
        onToast(
          `已从“${srcName}”装入到 ${side === 'start' ? 'Start 原图池' : 'End 目标池'}`
        );
      } catch (err) {
        onToast(`装入失败：${err instanceof Error ? err.message : String(err)}`);
      } finally {
        setBusy(false);
      }
    },
    [activeCollectionId, collections, linkedPoolI2i, onToast]
  );

  const handleRemoveFromPool = useCallback(
    async (side: PairingSide, assetId: string) => {
      if (!activeCollectionId || busy) return;
      if (linkedPoolI2i) {
        onToast('图片由关联的普通数据集管理，请到对应源集合中添加或移除');
        return;
      }
      setBusy(true);
      try {
        const res = await apiClient.removePairingPoolAsset(activeCollectionId, side, assetId);
        setPairingState(res);
        onToast('已从配对池移出（原图保留在库中）');
      } catch (err) {
        onToast(`移出失败：${err instanceof Error ? err.message : String(err)}`);
      } finally {
        setBusy(false);
      }
    },
    [activeCollectionId, busy, linkedPoolI2i, onToast]
  );

  const handleSaveInstruction = useCallback(
    async (pairId: string, instruction: string) => {
      if (!activeCollectionId) return;
      const targetPair = pairingState?.pairs.find((p) => p.id === pairId);
      const ownerCollectionId = targetPair?.sourceCollectionId || activeCollectionId;
      try {
        const res = await apiClient.updatePairingPair(ownerCollectionId, pairId, instruction);
        if (ownerCollectionId === activeCollectionId) {
          setPairingState(res);
          onPairsSynced?.(activeCollectionId, res.pairs);
        } else {
          onPairsSynced?.(ownerCollectionId, res.pairs);
          const refreshed = await apiClient.getPairingState(activeCollectionId);
          setPairingState(refreshed);
        }
        onToast(
          ownerCollectionId === activeCollectionId
            ? '已保存编辑指令'
            : `已同步更新源数据集“${targetPair?.sourceCollectionName || ''}”的指令`
        );
      } catch (err) {
        onToast(`保存指令失败：${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [activeCollectionId, onPairsSynced, onToast, pairingState?.pairs]
  );

  useEffect(() => {
    if (!compareModal) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      setCompareModal(null);
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [compareModal]);

  // Keyboard shortcuts: Ctrl/Cmd+Z undo, Space flash in modal, Enter confirm pending
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName;
      const isEditing =
        tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target?.isContentEditable;
      if (isEditing) return;

      if (e.code === 'Space' && compareModal) {
        e.preventDefault();
        setFlashStart(true);
        return;
      }

      if (e.key === 'Enter' && compareModal?.kind === 'pending') {
        e.preventDefault();
        handleConfirmPendingPair();
        return;
      }

      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z' && !compareModal) {
        if (undoStack.length > 0) {
          e.preventDefault();
          handleUndo();
        }
      }
    };

    const onKeyUp = (e: KeyboardEvent) => {
      if (e.code === 'Space' && compareModal) {
        setFlashStart(false);
      }
    };

    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('keyup', onKeyUp);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
    };
  }, [compareModal, undoStack.length, handleUndo, handleConfirmPendingPair]);

  const updateSliderFromPointer = (clientX: number) => {
    const el = compareStageRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0) return;
    const pct = Math.max(0, Math.min(100, ((clientX - rect.left) / rect.width) * 100));
    setSliderPct(pct);
  };

  if (i2iCollections.length === 0) {
    return (
      <div className="pairing-view">
        <div className="pairing-empty-state">
          <MaterialIcon name="compare" size={44} style={{ color: 'var(--mat-sys-primary)' }} />
          <h2 className="pairing-empty-title">还没有 I2I 图像配对数据集</h2>
          <p className="pairing-empty-desc">
            新建一个 I2I 配对数据集，或在「库」中右键任意集合选择「发送到图像配对」，即可用零按钮快配台成对整理 Start / End 素材。
          </p>
          <button
            type="button"
            className="editor-primary-pill"
            onClick={() => onCreateProject()}
          >
            <MaterialIcon name="add" size={18} />
            <span>新建 I2I 配对数据集</span>
          </button>
        </div>
      </div>
    );
  }

  const pairs = pairingState?.pairs || [];
  const startPool = pairingState?.startPool || [];
  const counts = pairingState?.counts;

  return (
    <div className="pairing-view">
      {/* Project & Export Action Bar */}
      <div className="pairing-topbar">
        <div className="pairing-topbar-left">
          <CascadeMenu
            className="pairing-project-select"
            ariaLabel="选择 I2I 配对数据集"
            value={activeCollectionId || ''}
            onChange={(value) => onSelectCollection(value)}
            items={i2iTreeItems}
            placeholder="选择配对数据集"
          />

          <button
            type="button"
            className="pairing-btn"
            onClick={() => onCreateProject()}
          >
            <MaterialIcon name="add" size={16} />
            <span>新建配对</span>
          </button>

          {counts && (
            <span className="pairing-stats-pill">
              已配对 {counts.paired} 对 · Start 可配 {counts.startUnpaired} · End 可复用{' '}
              {counts.endAvailable}（已用 {counts.endUsed}）
            </span>
          )}
        </div>

        {activeCollection && (
          <div className="pairing-topbar-actions">
            <button
              type="button"
              className="pairing-btn"
              onClick={() => onOpenDatasetConfig(activeCollection)}
            >
              <MaterialIcon name="tune" size={16} />
              <span>数据集配置</span>
            </button>
            <button
              type="button"
              className="pairing-btn"
              disabled={pairs.length === 0}
              onClick={() => onExportDatasetZip(activeCollection)}
            >
              <MaterialIcon name="archive" size={16} />
              <span>导出 start/end ZIP</span>
            </button>
            <button
              type="button"
              className="editor-primary-pill"
              style={{ height: 34, padding: '0 14px', fontSize: 12.5 }}
              disabled={pairs.length === 0}
              onClick={() => onOpenPushTrain(activeCollection)}
            >
              <MaterialIcon name="rocket_launch" size={16} />
              <span>推送训练</span>
            </button>
          </div>
        )}
      </div>

      {linkedPoolI2i && activeCollection && (
        <div className="merged-sources-bar" style={{ marginBottom: 12 }}>
          <div className="merged-sources-lead">
            <MaterialIcon name="compare" size={15} style={{ color: '#34d399' }} />
            <span>配对模式 · 使用关联的 Start / End 普通数据集</span>
            <span className="merged-sources-hint">
              （图片保留在源集合，确认配对后 Pair 写入当前 I2I 数据集）
            </span>
          </div>
          <div className="merged-sources-chips">
            {(activeCollection.sourceCollectionIds || []).map((sid, idx) => {
              const srcCol = collections.find((c) => c.id === sid);
              return (
                <button
                  key={sid}
                  type="button"
                  className={`merged-source-chip ${srcCol && !srcCol.trashed && onOpenCollection ? '' : 'trashed'}`}
                  disabled={!srcCol || srcCol.trashed || !onOpenCollection}
                  title={
                    srcCol?.trashed
                      ? '源数据集已移入归档'
                      : `跳转到${idx === 0 ? ' Start 原图池' : ' End 目标池'}数据集“${srcCol?.name || sid}”`
                  }
                  onClick={() => {
                    if (srcCol && !srcCol.trashed) onOpenCollection?.(srcCol.id);
                  }}
                >
                  <span>
                    {idx === 0 ? 'Start' : 'End'} · {srcCol?.name || sid}
                  </span>
                  <MaterialIcon name="open_in_new" size={11} />
                </button>
              );
            })}
          </div>
        </div>
      )}

      {isMergedActive && activeCollection && (
        <div className="merged-sources-bar" style={{ marginBottom: 12 }}>
          <div className="merged-sources-lead">
            <MaterialIcon name="lock" size={15} style={{ color: '#a8c7fa' }} />
            <span>
              动态关联 · 只读 · {activeCollection.sourceCollectionIds?.length || 0} 个子数据集
            </span>
            <span className="merged-sources-hint">
              （合并数据集不允许直接修改或配对，点击子数据集跳转编辑）
            </span>
          </div>
          <div className="merged-sources-chips">
            {(activeCollection.sourceCollectionIds || []).map((sid) => {
              const srcCol = collections.find((c) => c.id === sid);
              const isTrashed = !srcCol || srcCol.trashed;
              return (
                <button
                  key={sid}
                  type="button"
                  className={`merged-source-chip ${isTrashed ? 'trashed' : ''}`}
                  disabled={isTrashed}
                  onClick={() => {
                    if (!isTrashed) onSelectCollection(sid);
                  }}
                >
                  <span>{srcCol?.name || sid}</span>
                  {isTrashed && <span className="merged-source-count">归档</span>}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {loading && !pairingState ? (
        <div className="pairing-empty-state">
          <span className="pairing-empty-desc">正在加载配对工作区…</span>
        </div>
      ) : (
        <>
          {/* Paired Strip */}
          <section className="pairing-panel">
            <div className="pairing-panel-head">
              <div className="pairing-panel-title-wrap">
                <h2 className="pairing-panel-title">已配对条带 ({pairs.length})</h2>
                <span className="pairing-panel-hint">
                  点选或拖拽右侧目标图后弹出对比与指令确认，确定后加入已配对条带
                </span>
              </div>
              {!isMergedActive && (
                <button
                  type="button"
                  className="pairing-btn"
                  disabled={undoStack.length === 0 || busy}
                  onClick={handleUndo}
                >
                  <MaterialIcon name="undo" size={15} />
                  <span>撤销 (Ctrl/⌘Z)</span>
                </button>
              )}
            </div>

            {pairs.length === 0 ? (
              <div className="pairing-strip-empty">
                {linkedPoolI2i
                  ? '还没有已配对图像 —— 从关联的 Start / End 普通数据集中点选左图再点右图并在弹窗中确认配对'
                  : '还没有已配对图像 —— 在下方左右池上传或装入图片后，点选左图再点右图并在弹窗中确认配对'}
              </div>
            ) : (
              <div className="pairing-strip-scroll">
                {pairs.map((pair) => {
                  const inheritedSourceCol =
                    pair.isInherited && pair.sourceCollectionId
                      ? collections.find((c) => c.id === pair.sourceCollectionId)
                      : undefined;
                  const canJumpInherited = Boolean(
                    inheritedSourceCol && !inheritedSourceCol.trashed && onOpenCollection
                  );
                  const startSourceCol = !pair.isInherited
                    ? findSourceCollection(pair.startAsset)
                    : null;
                  const endSourceCol = !pair.isInherited
                    ? findSourceCollection(pair.endAsset)
                    : null;
                  return (
                  <div key={pair.id} className="pairing-pair-card">
                    <div className="pairing-pair-meta">
                      <span className="pairing-pair-num">#{pair.pairNumber}</span>
                      <span className="pairing-pair-ratio">{pair.startAsset.aspectRatio}</span>
                    </div>
                    <div className="pairing-pair-thumbs">
                      <LazyImage
                        src={pair.startAsset.thumbnailUrl}
                        alt={pair.startAsset.title}
                        className="pairing-pair-thumb"
                      />
                      <LazyImage
                        src={pair.endAsset.thumbnailUrl}
                        alt={pair.endAsset.title}
                        className="pairing-pair-thumb"
                      />
                    </div>
                    {pair.isInherited && (inheritedSourceCol || pair.sourceCollectionName) && (
                      <div className="pair-link-row">
                        <MaterialIcon name="hub" size={12} style={{ color: 'rgba(168,199,250,0.9)' }} />
                        <button
                          type="button"
                          className="pair-link-chip"
                          disabled={!canJumpInherited}
                          title={
                            canJumpInherited
                              ? `跳转到源数据集“${inheritedSourceCol?.name || pair.sourceCollectionName || '子数据集'}”`
                              : `动态关联自“${pair.sourceCollectionName || '子数据集'}”`
                          }
                          onClick={() => {
                            if (canJumpInherited && pair.sourceCollectionId) {
                              onOpenCollection?.(pair.sourceCollectionId);
                            }
                          }}
                        >
                          <span>来源</span>
                          <strong>{inheritedSourceCol?.name || pair.sourceCollectionName || '关联'}</strong>
                          {canJumpInherited && <MaterialIcon name="open_in_new" size={10} />}
                        </button>
                      </div>
                    )}
                    {!pair.isInherited && (startSourceCol || endSourceCol) && (
                      <div className="pair-link-row">
                        <MaterialIcon name="hub" size={12} style={{ color: 'rgba(168,199,250,0.9)' }} />
                        {startSourceCol && (
                          <button
                            type="button"
                            className="pair-link-chip start"
                            title={`跳转到 Start 来源数据集“${startSourceCol.name}”`}
                            onClick={() => onOpenCollection?.(startSourceCol.id)}
                          >
                            <span>Start</span>
                            <strong>{startSourceCol.name}</strong>
                            <MaterialIcon name="open_in_new" size={10} />
                          </button>
                        )}
                        {startSourceCol && endSourceCol && (
                          <MaterialIcon
                            name="arrow_forward"
                            size={11}
                            style={{ color: 'rgba(255,255,255,0.35)' }}
                          />
                        )}
                        {endSourceCol && (
                          <button
                            type="button"
                            className="pair-link-chip end"
                            title={`跳转到 End 来源数据集“${endSourceCol.name}”`}
                            onClick={() => onOpenCollection?.(endSourceCol.id)}
                          >
                            <span>End</span>
                            <strong>{endSourceCol.name}</strong>
                            <MaterialIcon name="open_in_new" size={10} />
                          </button>
                        )}
                      </div>
                    )}
                    <div
                      className="pairing-pair-inst"
                      title={
                        pair.instruction ||
                        pair.endAsset.caption ||
                        '未填写编辑指令'
                      }
                    >
                      {pair.instruction ||
                        pair.endAsset.caption ||
                        '点击对比填写编辑指令…'}
                    </div>
                    <div className="pairing-pair-actions">
                      <button
                        type="button"
                        className="pairing-mini-btn"
                        onClick={() => setCompareModal({ kind: 'existing', pairId: pair.id })}
                      >
                        {isMergedActive ? '只读查看' : '对比 / 指令'}
                      </button>
                      {!isMergedActive && (
                        <button
                          type="button"
                          className="pairing-mini-btn danger"
                          disabled={busy || Boolean(pair.isInherited)}
                          title={
                            pair.isInherited
                              ? `来自“${pair.sourceCollectionName || '子数据集'}”，请在源数据集中拆开`
                              : '拆开此配对'
                          }
                          onClick={() => handleUnpair(pair)}
                        >
                          {pair.isInherited ? '关联' : '拆开'}
                        </button>
                      )}
                    </div>
                  </div>
                  );
                })}
              </div>
            )}
          </section>

          {/* Fixed-Height Hover Preview Bar (always mounted so pools never jump on hover) */}
          {!isMergedActive && (() => {
            if (selectedStartAsset && hoveredEndAsset) {
              const diff = ratioDiffPct(selectedStartAsset, hoveredEndAsset);
              const ok = diff <= ASPECT_TOLERANCE_PCT;
              const endUsage = pairingState?.endPairCounts?.[hoveredEndAsset.id] ?? 0;
              return (
                <div className={`pairing-hover-preview ${ok ? 'ok' : 'bad'}`}>
                  <div className="pairing-hover-imgs">
                    <LazyImage src={selectedStartAsset.thumbnailUrl} alt="" eager />
                    <MaterialIcon name="sync_alt" size={16} style={{ color: 'var(--mat-sys-primary)' }} />
                    <LazyImage src={hoveredEndAsset.thumbnailUrl} alt="" eager />
                    <div className="pairing-hover-info">
                      <div className="pairing-hover-names">
                        {selectedStartAsset.title} → {hoveredEndAsset.title}
                      </div>
                      <div className={`pairing-hover-status ${ok ? 'ok' : 'bad'}`}>
                        {ok
                          ? `✓ 长宽比一致 (${selectedStartAsset.dimensions || selectedStartAsset.aspectRatio})${
                              endUsage > 0 ? ` · 该 End 已用 ${endUsage} 次，可复用` : ''
                            }，点击弹出对比与指令确认`
                          : `⚠ 比例相差 ${diff.toFixed(1)}%（${selectedStartAsset.dimensions || ''} vs ${hoveredEndAsset.dimensions || ''}），需先裁切`}
                      </div>
                    </div>
                  </div>
                  {!ok && (
                    <button
                      type="button"
                      className="pairing-btn"
                      onClick={() => onOpenCropModal(hoveredEndAsset.id)}
                    >
                      <MaterialIcon name="crop" size={15} />
                      <span>裁切目标图</span>
                    </button>
                  )}
                </div>
              );
            }
            if (selectedStartAsset) {
              return (
                <div className="pairing-hover-preview idle">
                  <div className="pairing-hover-imgs">
                    <LazyImage src={selectedStartAsset.thumbnailUrl} alt="" eager />
                    <div className="pairing-hover-info">
                      <div className="pairing-hover-names">
                        已选中原图：{selectedStartAsset.title}
                      </div>
                      <div className="pairing-hover-status muted">
                        {selectedStartAsset.dimensions || selectedStartAsset.aspectRatio} · 悬停右侧目标图预览，点击弹出对比确认并填写指令
                      </div>
                    </div>
                  </div>
                </div>
              );
            }
            return (
              <div className="pairing-hover-preview idle">
                <div className="pairing-hover-info">
                  <div className="pairing-hover-status muted">
                    {linkedPoolI2i
                      ? '请先在左侧 Start 原图池点选一张原图'
                      : '请先在左侧 Start 原图池上传、装入或点选一张原图'}
                  </div>
                </div>
              </div>
            );
          })()}

          {/* Dual Pool Split Workspace */}
          {!isMergedActive && <div className="pairing-pools-grid">
            {/* Start Pool */}
            <section className="pairing-panel pairing-pool-panel">
              <div className="pairing-panel-head">
                <div className="pairing-panel-title-wrap">
                  <h2 className="pairing-panel-title">Start 原图池 ({startPool.length})</h2>
                </div>
                <div className="pairing-pool-controls">
                  {!linkedPoolI2i && sourceCollections.length > 0 && (
                    <FilterSelect
                      className="pairing-source-select"
                      ariaLabel="从集合装入 Start 池"
                      value="__load_source__"
                      placeholder="从集合装入…"
                      onChange={(val) => {
                        if (val && val !== '__load_source__') {
                          handleLoadFromCollection('start', val);
                        }
                      }}
                      options={sourceCollections.map((c) => ({ value: c.id, label: c.name }))}
                    />
                  )}
                </div>
              </div>

              {startPool.length === 0 ? (
                <div className="pairing-pool-empty">
                  {linkedPoolI2i
                    ? pairs.length > 0
                      ? '✓ 关联的 Start 原图已全部配对完成！可到源集合继续添加新图。'
                      : '关联的 Start 普通数据集暂无图片，请到源集合添加'
                    : pairs.length > 0
                      ? '✓ 所有 Start 原图已全部配对完成！可继续从普通数据集装入新图。'
                      : '请到关联的普通数据集中添加图片，再使用上方「从集合装入」'}
                </div>
              ) : (
                <div className="pairing-cards-grid">
                  {startPool.map((asset) => {
                    const active = selectedStartId === asset.id;
                    return (
                      <div
                        key={asset.id}
                        draggable
                        className={`pairing-asset-card ${active ? 'selected' : ''}`}
                        onClick={() => setSelectedStartId(asset.id)}
                        onDragStart={(e) => {
                          setDraggedStartId(asset.id);
                          setSelectedStartId(asset.id);
                          e.dataTransfer.effectAllowed = 'move';
                          e.dataTransfer.setData('application/x-lf-start', asset.id);
                        }}
                        onDragEnd={() => {
                          setDraggedStartId(null);
                          setDragOverEndId(null);
                        }}
                      >
                        <div className="pairing-asset-thumb-wrap">
                          <LazyImage
                            src={asset.thumbnailUrl}
                            alt={asset.title}
                            className="pairing-asset-thumb"
                            draggable={false}
                          />
                          {active && <span className="pairing-badge primary">当前选中</span>}
                          <div className="pairing-card-overlay-actions">
                            <button
                              type="button"
                              className="pairing-overlay-icon-btn"
                              title="裁切"
                              onClick={(e) => {
                                e.stopPropagation();
                                onOpenCropModal(asset.id);
                              }}
                            >
                              <MaterialIcon name="crop" size={14} />
                            </button>
                            {!linkedPoolI2i && (
                              <button
                                type="button"
                                className="pairing-overlay-icon-btn"
                                title="移出池子"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleRemoveFromPool('start', asset.id);
                                }}
                              >
                                <MaterialIcon name="close" size={14} />
                              </button>
                            )}
                          </div>
                        </div>
                        <div className="pairing-asset-name" title={asset.title}>
                          {asset.title}
                        </div>
                        <div className="pairing-asset-meta">
                          {asset.dimensions || asset.aspectRatio} · {asset.aspectRatio}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>

            {/* End Pool */}
            <section className="pairing-panel pairing-pool-panel">
              <div className="pairing-panel-head">
                <div className="pairing-panel-title-wrap">
                  <h2 className="pairing-panel-title">End 目标池 ({sortedEndPool.length})</h2>
                  <span className="pairing-panel-hint">
                    {selectedStartAsset
                      ? '已配对的 End 仍保留并可复用；同比例候选排在前面'
                      : '已配对的 End 仍保留并可复用；等待左侧选择原图'}
                  </span>
                </div>
                <div className="pairing-pool-controls">
                  {!linkedPoolI2i && sourceCollections.length > 0 && (
                    <FilterSelect
                      className="pairing-source-select"
                      ariaLabel="从集合装入 End 池"
                      value="__load_source__"
                      placeholder="从集合装入…"
                      onChange={(val) => {
                        if (val && val !== '__load_source__') {
                          handleLoadFromCollection('end', val);
                        }
                      }}
                      options={sourceCollections.map((c) => ({ value: c.id, label: c.name }))}
                    />
                  )}
                </div>
              </div>

              {sortedEndPool.length === 0 ? (
                <div className="pairing-pool-empty">
                  {linkedPoolI2i
                    ? '关联的 End 普通数据集暂无图片，请到源集合添加'
                    : '请到关联的普通数据集中添加图片，再使用上方「从集合装入」'}
                </div>
              ) : (
                <div className="pairing-cards-grid">
                  {sortedEndPool.map((asset) => {
                    const diff = selectedStartAsset ? ratioDiffPct(selectedStartAsset, asset) : 0;
                    const compat = selectedStartAsset ? diff <= ASPECT_TOLERANCE_PCT : true;
                    const isDragTarget = dragOverEndId === asset.id;
                    const usageCount = pairingState?.endPairCounts?.[asset.id] ?? 0;
                    return (
                      <div
                        key={asset.id}
                        data-asset-id={asset.id}
                        data-usage-count={usageCount}
                        className={`pairing-asset-card ${!compat ? 'dimmed' : ''} ${
                          isDragTarget ? 'drag-target' : ''
                        }`}
                        title={
                          usageCount > 0
                            ? `该 End 已用于 ${usageCount} 个配对，仍可继续选择复用`
                            : undefined
                        }
                        onMouseEnter={() => setHoveredEndId(asset.id)}
                        onMouseLeave={() => {
                          if (hoveredEndId === asset.id) setHoveredEndId(null);
                        }}
                        onClick={() => {
                          if (!selectedStartAsset) {
                            onToast('请先在左侧选择 Start 原图');
                            return;
                          }
                          handleSnapPair(selectedStartAsset.id, asset.id);
                        }}
                        onDragOver={(e) => {
                          if (
                            draggedStartId ||
                            e.dataTransfer.types.includes('application/x-lf-start')
                          ) {
                            e.preventDefault();
                            e.stopPropagation();
                            setDragOverEndId(asset.id);
                          }
                        }}
                        onDragLeave={() => {
                          if (dragOverEndId === asset.id) setDragOverEndId(null);
                        }}
                        onDrop={(e) => {
                          const startId =
                            draggedStartId || e.dataTransfer.getData('application/x-lf-start');
                          if (startId) {
                            e.preventDefault();
                            e.stopPropagation();
                            setDragOverEndId(null);
                            handleSnapPair(startId, asset.id);
                          }
                        }}
                      >
                        <div className="pairing-asset-thumb-wrap">
                          <LazyImage
                            src={asset.thumbnailUrl}
                            alt={asset.title}
                            className="pairing-asset-thumb"
                            draggable={false}
                          />
                          {selectedStartAsset && (
                            <span className={`pairing-badge ${compat ? 'ok' : 'bad'}`}>
                              {compat ? '比例匹配' : `相差 ${diff.toFixed(0)}%`}
                            </span>
                          )}
                          {usageCount > 0 && (
                            <span className="pairing-badge usage">
                              可复用 · 已用 {usageCount} 次
                            </span>
                          )}
                          <div className="pairing-card-overlay-actions">
                            <button
                              type="button"
                              className="pairing-overlay-icon-btn"
                              title="裁切"
                              onClick={(e) => {
                                e.stopPropagation();
                                onOpenCropModal(asset.id);
                              }}
                            >
                              <MaterialIcon name="crop" size={14} />
                            </button>
                            {!linkedPoolI2i && (
                              <button
                                type="button"
                                className="pairing-overlay-icon-btn"
                                title="移出池子"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleRemoveFromPool('end', asset.id);
                                }}
                              >
                                <MaterialIcon name="close" size={14} />
                              </button>
                            )}
                          </div>
                        </div>
                        <div className="pairing-asset-name" title={asset.title}>
                          {asset.title}
                        </div>
                        <div className="pairing-asset-meta">
                          {asset.dimensions || asset.aspectRatio} · {asset.aspectRatio}
                          {usageCount > 0 ? ` · 已用 ${usageCount} 次` : ''}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          </div>}
        </>
      )}

      {/* Before / After Compare & Edit Instruction Modal (pending confirm or existing edit) */}
      {(() => {
        const modalView =
          compareModal?.kind === 'pending'
            ? {
                isPending: true,
                startAsset: compareModal.startAsset,
                endAsset: compareModal.endAsset,
                ratioDiffPct: compareModal.ratioDiffPct,
                pair: null as PairingPairItem | null,
              }
            : compareModal?.kind === 'existing' && existingComparePair
              ? {
                  isPending: false,
                  startAsset: existingComparePair.startAsset,
                  endAsset: existingComparePair.endAsset,
                  ratioDiffPct: existingComparePair.ratioDiffPct,
                  pair: existingComparePair,
                }
              : null;

        if (!modalView) return null;

        return (
          <div className="flow-modal-backdrop" onClick={() => setCompareModal(null)}>
            <div
              className="flow-modal-card pairing-compare-modal"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="pairing-compare-head">
                <div>
                  <div className="pairing-compare-title">
                    {modalView.isPending
                      ? '确认配对 · 对比与指令'
                      : `配对对比 · #${modalView.pair!.pairNumber}`}
                  </div>
                  <div className="pairing-compare-sub">
                    {modalView.startAsset.title} → {modalView.endAsset.title}
                  </div>
                </div>
                <div className="pairing-compare-head-actions">
                  <button
                    type="button"
                    className="pairing-btn"
                    onPointerDown={(e) => {
                      e.preventDefault();
                      setFlashStart(true);
                    }}
                    onPointerUp={() => setFlashStart(false)}
                    onPointerLeave={() => setFlashStart(false)}
                    onPointerCancel={() => setFlashStart(false)}
                  >
                    按住看原图 (Space)
                  </button>
                  {!modalView.isPending && modalView.pair && !modalView.pair.isInherited && (
                    <button
                      type="button"
                      className="pairing-btn"
                      onClick={() => handleUnpair(modalView.pair!)}
                    >
                      拆开此对
                    </button>
                  )}
                  <button
                    type="button"
                    className="mini-icon-btn"
                    aria-label="关闭"
                    onClick={() => setCompareModal(null)}
                  >
                    <MaterialIcon name="close" size={18} />
                  </button>
                </div>
              </div>

              <div
                ref={compareStageRef}
                className="pairing-compare-stage"
                onPointerDown={(e) => {
                  e.currentTarget.setPointerCapture(e.pointerId);
                  updateSliderFromPointer(e.clientX);
                }}
                onPointerMove={(e) => {
                  if (e.buttons === 1) updateSliderFromPointer(e.clientX);
                }}
              >
                <LazyImage
                  src={fullMediaUrl(modalView.endAsset)}
                  alt={modalView.endAsset.title}
                  className="pairing-compare-img"
                  draggable={false}
                  eager
                />
                <div
                  className="pairing-compare-start-layer"
                  style={{
                    clipPath: `inset(0 ${100 - (flashStart ? 100 : sliderPct)}% 0 0)`,
                  }}
                >
                  <LazyImage
                    src={fullMediaUrl(modalView.startAsset)}
                    alt={modalView.startAsset.title}
                    className="pairing-compare-img"
                    draggable={false}
                    eager
                  />
                </div>
                <span className="pairing-compare-pill left">
                  {flashStart ? 'Start 原图（闪切中）' : 'Start 原图'}
                </span>
                <span className="pairing-compare-pill right">End 目标</span>
                {!flashStart && (
                  <div className="pairing-compare-divider" style={{ left: `${sliderPct}%` }}>
                    <div className="pairing-compare-knob">↔</div>
                  </div>
                )}
              </div>

              <div className="pairing-compare-footer">
                <div className="pairing-compare-hint">
                  <span>
                    {modalView.isPending
                      ? '拖动滑块或按住 Space 对比，确认无误后点「确认配对」；直接关闭不会配对'
                      : '拖动滑块或按住 Space 原地闪切对比'}
                  </span>
                  <span>
                    比例差 {modalView.ratioDiffPct}% · {modalView.startAsset.dimensions || ''} /{' '}
                    {modalView.endAsset.dimensions || ''}
                  </span>
                </div>
                <div className="pairing-compare-inst-row">
                  <input
                    type="text"
                    autoFocus={modalView.isPending}
                    readOnly={!modalView.isPending && (isMergedActive || Boolean(modalView.pair?.isInherited))}
                    className="pairing-compare-input"
                    value={modalInstruction}
                    onChange={(e) => {
                      if (!modalView.isPending && (isMergedActive || Boolean(modalView.pair?.isInherited))) {
                        return;
                      }
                      setModalInstruction(e.target.value);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        if (modalView.isPending) {
                          handleConfirmPendingPair();
                        } else if (modalView.pair && !isMergedActive && !modalView.pair.isInherited) {
                          handleSaveInstruction(modalView.pair.id, modalInstruction);
                        }
                      }
                    }}
                    placeholder={
                      !modalView.isPending && (isMergedActive || modalView.pair?.isInherited)
                        ? '只读视图，请前往对应源子数据集修改指令'
                        : '输入编辑指令（保存为该 End 图的指令性打标）…'
                    }
                  />
                  {modalView.isPending && (
                    <button
                      type="button"
                      className="pairing-btn"
                      style={{ height: 36 }}
                      onClick={() => setCompareModal(null)}
                    >
                      取消
                    </button>
                  )}
                  {!modalView.isPending && (isMergedActive || modalView.pair?.isInherited) ? (
                    <button
                      type="button"
                      className="editor-primary-pill"
                      style={{ height: 36, padding: '0 16px', fontSize: 12.5 }}
                      onClick={() => {
                        const targetId = modalView.pair?.sourceCollectionId;
                        setCompareModal(null);
                        if (targetId) onSelectCollection(targetId);
                      }}
                    >
                      前往源数据集
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="editor-primary-pill"
                      style={{ height: 36, padding: '0 16px', fontSize: 12.5 }}
                      disabled={busy}
                      onClick={() => {
                        if (modalView.isPending) {
                          handleConfirmPendingPair();
                        } else if (modalView.pair) {
                          handleSaveInstruction(modalView.pair.id, modalInstruction);
                        }
                      }}
                    >
                      {modalView.isPending ? '确认配对' : '保存指令'}
                    </button>
                  )}
                </div>
              </div>
            </div>
          </div>
        );
      })()}
    </div>
  );
};
