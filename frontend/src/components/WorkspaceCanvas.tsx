import React, { useEffect, useRef, useState } from 'react';
import { AnnotationEditorModal } from './AnnotationEditorModal';
import { LazyImage } from './LazyImage';
import { MaterialIcon } from './MaterialIcon';
import {
  getDatasetTypeMeta,
  type AppSettings,
  type CollectionItem,
  type CollectionSortConfig,
  type CollectionSortField,
  type DragState,
  type MediaAsset,
  type ResolvedI2IPair,
} from '../types/flow';
import { useMarqueeSelection } from '../hooks/useMarqueeSelection';
import { getCollectionSourceTag } from '../utils/sourceTag';
import { groupCollectionsByType, useCollapsedTypeGroups } from '../utils/typeGroups';

const COLLECTION_SORT_OPTIONS: Array<{ field: CollectionSortField; label: string }> = [
  { field: 'updated', label: '修改日期' },
  { field: 'created', label: '创建日期' },
  { field: 'name', label: '名称' },
  { field: 'type', label: '数据集类型' },
  { field: 'count', label: '素材数量' },
];

function formatShortDateTime(ts?: number): string {
  if (!ts) return '';
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function annotationAvailabilityLabel(asset: MediaAsset): string {
  if (asset.availability === 'trashed') return '已移入归档';
  if (asset.availability === 'missing') return '源文件缺失';
  if (asset.availability === 'deleted') return '源资产已删除';
  return '源图不可用';
}

interface WorkspaceCanvasProps {
  route: 'library' | 'collection';
  assets: MediaAsset[];
  allActiveAssets: MediaAsset[];
  collections: CollectionItem[];
  allCollections?: CollectionItem[];
  appSettings: AppSettings;
  selectedIds: string[];
  dragState: DragState;
  onSelectIds: (ids: string[]) => void;
  onStartDrag: (assetIds: string[], startX: number, startY: number) => void;
  onOpenAsset: (id: string, mode?: 'view' | 'edit' | 'crop') => void;
  onOpenCollection: (id: string) => void;
  onToggleFavoriteAsset: (id: string) => void;
  onToggleFavoriteCollection: (id: string) => void;
  onReusePrompt: (asset: MediaAsset) => void;
  onAddToPrompt: (ids: string[]) => void;
  onDownloadAsset: (asset: MediaAsset) => void;
  onDownloadCollection: (col: CollectionItem) => void;
  onTrashAssets: (ids: string[]) => void;
  onUpscaleAssets: (ids: string[]) => void;
  onCaptionAssets: (ids: string[]) => void;
  onOpenCaptionModal?: (id: string) => void;
  onAssetContextMenu: (e: React.MouseEvent, id: string) => void;
  onPairContextMenu?: (e: React.MouseEvent, pair: ResolvedI2IPair) => void;
  onCollectionContextMenu: (e: React.MouseEvent, id: string) => void;
  onCanvasContextMenu: (e: React.MouseEvent) => void;
  onOpenImport?: () => void;
  activeCollection?: CollectionItem | null;
  i2iPairs?: ResolvedI2IPair[];
  onOpenPairing?: (collectionId: string) => void;
  onOpenPairCompare?: (pair: ResolvedI2IPair) => void;
  onOpenDatasetConfig?: (col: CollectionItem) => void;
  onOpenPushTrain?: (col: CollectionItem) => void;
  onOpenTransferCollection?: (col: CollectionItem) => void;
  onOpenPullFromCollection?: (targetCol: CollectionItem) => void;
  onUpdateAssetCaption?: (id: string, caption: string) => void;
  getCollectionAssetCount: (id: string) => number;
  getCollectionCoverUrl: (id: string) => string | undefined;
  collectionSort?: CollectionSortConfig;
  onCollectionSortChange?: (next: CollectionSortConfig) => void;
}

const GRID_HEIGHTS = {
  small: 150,
  medium: 250,
  large: 416,
} as const;

interface ValAssetCardProps {
  index: number;
  asset: MediaAsset;
  selected: boolean;
  onPointerDownAsset: (e: React.PointerEvent, id: string) => void;
  onClickAsset: (e: React.MouseEvent, id: string) => void;
  onContextMenuAsset: (e: React.MouseEvent, id: string) => void;
  onOpenCaptionModal?: (id: string) => void;
  onCaptionAssets: (ids: string[]) => void;
  onUpscaleAssets: (ids: string[]) => void;
  onTrashAssets: (ids: string[]) => void;
  onSavePrompt?: (id: string, prompt: string) => void;
}

const ValAssetCard: React.FC<ValAssetCardProps> = ({
  index,
  asset,
  selected,
  onPointerDownAsset,
  onClickAsset,
  onContextMenuAsset,
  onOpenCaptionModal,
  onCaptionAssets,
  onUpscaleAssets,
  onTrashAssets,
  onSavePrompt,
}) => {
  const savedCaption = asset.caption || '';
  const [draft, setDraft] = useState(savedCaption);

  useEffect(() => {
    setDraft(savedCaption);
  }, [savedCaption]);

  const trimmedDraft = draft.trim();
  const isDirty = trimmedDraft !== savedCaption.trim();
  const isConfigured = Boolean(trimmedDraft);

  const commitDraft = () => {
    if (!onSavePrompt || !isDirty) return;
    onSavePrompt(asset.id, trimmedDraft);
  };

  return (
    <div
      data-tile-root
      data-selectable-id={asset.id}
      className={`val-asset-card ${selected ? 'selected' : ''}`}
      onPointerDown={(e) => onPointerDownAsset(e, asset.id)}
      onContextMenu={(e) => {
        e.preventDefault();
        e.stopPropagation();
        onContextMenuAsset(e, asset.id);
      }}
    >
      <div className="val-asset-card-head">
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
          <span className="pairing-pair-num">#{String(index + 1).padStart(4, '0')}</span>
          <span className="pairing-pair-ratio">{asset.dimensions || asset.aspectRatio}</span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <span className={`val-status-chip ${isConfigured ? 'done' : 'missing'}`}>
            {isConfigured ? '已配词' : '待配词'}
          </span>
          <button
            type="button"
            className="mini-icon-btn"
            title="AI 生成 / 弹窗编辑提示词"
            onClick={(e) => {
              e.stopPropagation();
              if (onOpenCaptionModal) onOpenCaptionModal(asset.id);
              else onCaptionAssets([asset.id]);
            }}
          >
            <MaterialIcon name="subtitles" size={15} style={{ color: '#a8c7fa' }} />
          </button>
          <button
            type="button"
            className="mini-icon-btn"
            title="SeedVR2 放大"
            onClick={(e) => {
              e.stopPropagation();
              onUpscaleAssets([asset.id]);
            }}
          >
            <MaterialIcon name="hd" size={15} style={{ color: '#81e6d9' }} />
          </button>
          <button
            type="button"
            className="mini-icon-btn"
            title="移至归档"
            onClick={(e) => {
              e.stopPropagation();
              onTrashAssets([asset.id]);
            }}
          >
            <MaterialIcon name="archive" size={15} />
          </button>
        </div>
      </div>

      <div
        className="val-asset-thumb-wrap"
        title={`点击查看大图：${asset.title}`}
        onClick={(e) => {
          e.stopPropagation();
          onClickAsset(e, asset.id);
        }}
      >
        <LazyImage src={asset.thumbnailUrl} alt={asset.title} draggable={false} />
        {asset.upscaled && !asset.upscaling && <span className="library-i2i-hr-tag">HR</span>}
        {selected && (
          <span className="library-i2i-check" aria-hidden="true">
            <MaterialIcon name="check" size={12} />
          </span>
        )}
      </div>

      <div
        className="val-asset-prompt-box"
        data-no-marquee
        onPointerDown={(e) => e.stopPropagation()}
        onClick={(e) => e.stopPropagation()}
      >
        <textarea
          rows={3}
          className="val-asset-prompt-input"
          aria-label={`验证图 ${asset.title} 的提示词`}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commitDraft}
          onKeyDown={(e) => {
            if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
              e.preventDefault();
              commitDraft();
              (e.currentTarget as HTMLTextAreaElement).blur();
            }
          }}
          placeholder="输入此参考图的编辑指令（训练采样时与此图一一对应）…"
        />
        <div className="val-asset-prompt-foot">
          <span className="val-asset-filename" title={asset.title}>
            {asset.title}
          </span>
          {isDirty ? (
            <button
              type="button"
              className="val-save-chip"
              onMouseDown={(e) => {
                e.preventDefault();
                commitDraft();
              }}
            >
              保存提示词
            </button>
          ) : (
            <span className="val-asset-autosave-hint">
              失焦 / ⌘Enter 自动保存
            </span>
          )}
        </div>
      </div>
    </div>
  );
};

export const WorkspaceCanvas: React.FC<WorkspaceCanvasProps> = ({
  route,
  assets,
  allActiveAssets,
  collections,
  allCollections,
  appSettings,
  selectedIds,
  dragState,
  onSelectIds,
  onStartDrag,
  onOpenAsset,
  onOpenCollection,
  onToggleFavoriteAsset,
  onToggleFavoriteCollection,
  onReusePrompt,
  onAddToPrompt,
  onDownloadAsset,
  onDownloadCollection,
  onTrashAssets,
  onUpscaleAssets,
  onCaptionAssets,
  onOpenCaptionModal,
  onAssetContextMenu,
  onPairContextMenu,
  onCollectionContextMenu,
  onCanvasContextMenu,
  onOpenImport,
  activeCollection,
  i2iPairs = [],
  onOpenPairing,
  onOpenPairCompare,
  onOpenDatasetConfig,
  onOpenPushTrain,
  onOpenTransferCollection,
  onOpenPullFromCollection,
  onUpdateAssetCaption,
  getCollectionAssetCount,
  getCollectionCoverUrl,
  collectionSort,
  onCollectionSortChange,
}) => {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [batchValPrompt, setBatchValPrompt] = useState('');
  const [detailAssetId, setDetailAssetId] = useState<string | null>(null);
  const [annotationEditorAsset, setAnnotationEditorAsset] = useState<MediaAsset | null>(null);
  const [sortMenuOpen, setSortMenuOpen] = useState(false);
  const { collapsedGroups, toggleGroupCollapse } = useCollapsedTypeGroups();
  const sortMenuRef = useRef<HTMLDivElement>(null);
  const lastClickedIdRef = useRef<string | null>(null);
  const { marquee, onPointerDown: handleMarqueePointerDown, suppressNextClickRef } =
    useMarqueeSelection({
      containerRef: scrollRef,
      selectedIds,
      onSelect: onSelectIds,
      ignoreSelectors: [
        'button',
        'input',
        'textarea',
        '[data-no-marquee]',
        '[data-detail-popover]',
      ],
      moveThreshold: 4,
      autoScroll: true,
      suppressClickAfterMarquee: true,
    });

  const rowHeight = GRID_HEIGHTS[appSettings.gridSize];
  const isSmallGrid = appSettings.gridSize === 'small';
  const isAnnotationView =
    route === 'collection' && activeCollection?.datasetType === 'annotation';

  useEffect(() => {
    if (!isAnnotationView) setAnnotationEditorAsset(null);
  }, [isAnnotationView]);

  const openAssetOrAnnotation = (
    assetId: string,
    mode: 'view' | 'edit' | 'crop' = 'view'
  ) => {
    if (isAnnotationView) {
      const target =
        assets.find((asset) => asset.id === assetId) ||
        allActiveAssets.find((asset) => asset.id === assetId);
      if (target) setAnnotationEditorAsset(target);
      return;
    }
    onOpenAsset(assetId, mode);
  };

  useEffect(() => {
    if (!sortMenuOpen) return;
    const onDown = (e: PointerEvent) => {
      if (sortMenuRef.current && !sortMenuRef.current.contains(e.target as Node)) {
        setSortMenuOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      setSortMenuOpen(false);
    };
    window.addEventListener('pointerdown', onDown);
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('pointerdown', onDown);
      window.removeEventListener('keydown', onKey, true);
    };
  }, [sortMenuOpen]);

  useEffect(() => {
    if (!detailAssetId) return;
    const onDown = (e: PointerEvent) => {
      const target = e.target as HTMLElement;
      if (!target.closest('[data-detail-popover]') && !target.closest('[data-detail-trigger]')) {
        setDetailAssetId(null);
      }
    };
    window.addEventListener('pointerdown', onDown);
    return () => window.removeEventListener('pointerdown', onDown);
  }, [detailAssetId]);

  const handleCanvasPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    handleMarqueePointerDown(e);
  };

  const handleAssetPointerDown = (e: React.PointerEvent, assetId: string) => {
    if (e.button !== 0) return;
    const target = e.target as HTMLElement;
    if (target.closest('button, textarea, input, [data-no-marquee]')) return;

    const startX = e.clientX;
    const startY = e.clientY;
    let startedDrag = false;

    const onMove = (ev: PointerEvent) => {
      if (!startedDrag && Math.hypot(ev.clientX - startX, ev.clientY - startY) > 6) {
        startedDrag = true;
        suppressNextClickRef.current = true;
        const dragIds = selectedIds.includes(assetId) ? selectedIds : [assetId];
        onStartDrag(dragIds, ev.clientX, ev.clientY);
        window.removeEventListener('pointermove', onMove);
      }
    };

    const onUp = () => {
      if (startedDrag) {
        window.setTimeout(() => {
          suppressNextClickRef.current = false;
        }, 0);
      }
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };

    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  };

  const handleAssetClick = (e: React.MouseEvent, assetId: string) => {
    if (dragState.active) return;
    if (e.metaKey || e.ctrlKey) {
      e.stopPropagation();
      const next = selectedIds.includes(assetId)
        ? selectedIds.filter((id) => id !== assetId)
        : [...selectedIds, assetId];
      onSelectIds(next);
      lastClickedIdRef.current = assetId;
      return;
    }
    if (e.shiftKey) {
      e.stopPropagation();
      const allIds = Array.from(
        new Set([
          ...i2iPairs.flatMap((p) => [p.startAsset.id, p.endAsset.id]),
          ...assets.map((a) => a.id),
        ])
      );
      const anchor = lastClickedIdRef.current || allIds[0];
      const idxA = allIds.indexOf(anchor);
      const idxB = allIds.indexOf(assetId);
      if (idxA !== -1 && idxB !== -1) {
        const [start, end] = idxA < idxB ? [idxA, idxB] : [idxB, idxA];
        const rangeIds = allIds.slice(start, end + 1);
        onSelectIds(Array.from(new Set([...selectedIds, ...rangeIds])));
      } else {
        onSelectIds(Array.from(new Set([...selectedIds, assetId])));
      }
      return;
    }
    lastClickedIdRef.current = assetId;
    openAssetOrAnnotation(assetId, 'view');
  };

  // Interleave root/nested collections and assets in Flow's exact visual order
  type RenderEntry =
    | { kind: 'asset'; item: MediaAsset }
    | { kind: 'collection'; item: CollectionItem };

  const activeColMeta = activeCollection
    ? getDatasetTypeMeta(activeCollection.datasetType)
    : null;
  const isValidationView = route === 'collection' && Boolean(activeColMeta?.isValidation);
  const validationImages = isValidationView
    ? assets.filter((a) => a.kind === 'image')
    : [];
  const validationImageIds = new Set(validationImages.map((a) => a.id));

  const pairedAssetIds = new Set<string>();
  if (route === 'collection' && activeCollection?.datasetType === 'i2i') {
    i2iPairs.forEach((p) => {
      pairedAssetIds.add(p.startAsset.id);
      pairedAssetIds.add(p.endAsset.id);
    });
  }

  const entries: RenderEntry[] = [];
  if (route === 'collection') {
    collections.forEach((c) => entries.push({ kind: 'collection', item: c }));
    assets.forEach((a) => {
      if (!pairedAssetIds.has(a.id) && !validationImageIds.has(a.id)) {
        entries.push({ kind: 'asset', item: a });
      }
    });
  } else {
    // Keep sorted collections grouped cleanly together so sort order is immediately visible
    collections.forEach((c) => entries.push({ kind: 'collection', item: c }));
    assets.forEach((a) => entries.push({ kind: 'asset', item: a }));
  }

  type DisplayEntry =
    | RenderEntry
    | { kind: 'group'; key: string; label: string; count: number };
  const displayEntries: DisplayEntry[] = [];
  for (const group of groupCollectionsByType(collections, (c) => c.datasetType, { preserveInputOrder: true })) {
    displayEntries.push({
      kind: 'group',
      key: group.key,
      label: group.label,
      count: group.entries.length,
    });
    if (!collapsedGroups.has(group.key)) {
      group.entries.forEach((c) => displayEntries.push({ kind: 'collection', item: c }));
    }
  }
  entries.forEach((entry) => {
    if (entry.kind === 'asset') displayEntries.push(entry);
  });

  const detailAsset =
    assets.find((a) => a.id === detailAssetId) ||
    allActiveAssets.find((a) => a.id === detailAssetId) ||
    null;

  return (
    <div
      ref={scrollRef}
      className="workspace-scroll"
      onPointerDown={handleCanvasPointerDown}
      onContextMenu={(e) => {
        if (!(e.target as HTMLElement).closest('[data-tile-root]')) {
          e.preventDefault();
          onCanvasContextMenu(e);
        }
      }}
    >
      <div className="section-header-row">
        <h2 className="section-date-heading">今天</h2>
        <div className="section-divider-line" />
        {collections.length > 0 && collectionSort && onCollectionSortChange && (
          <div
            ref={sortMenuRef}
            className={`dataset-sort-control ${sortMenuOpen ? 'open' : ''}`}
            data-no-marquee
            onPointerDown={(e) => e.stopPropagation()}
          >
            <button
              type="button"
              className="dataset-sort-trigger"
              aria-haspopup="menu"
              aria-expanded={sortMenuOpen}
              aria-label="数据集排序字段"
              onClick={() => setSortMenuOpen((v) => !v)}
            >
              <MaterialIcon name="sort" size={15} style={{ color: 'rgba(255,255,255,0.62)' }} />
              <span>
                {COLLECTION_SORT_OPTIONS.find((o) => o.field === collectionSort.field)?.label ||
                  '修改日期'}
              </span>
              <MaterialIcon
                name="expand_more"
                size={15}
                className={`dataset-sort-caret ${sortMenuOpen ? 'open' : ''}`}
              />
            </button>
            <span className="dataset-sort-divider" aria-hidden="true" />
            <button
              type="button"
              className="dataset-sort-dir-btn"
              title={collectionSort.direction === 'asc' ? '当前升序，点击切换降序' : '当前降序，点击切换升序'}
              aria-label={collectionSort.direction === 'asc' ? '切换为降序' : '切换为升序'}
              onClick={() =>
                onCollectionSortChange({
                  ...collectionSort,
                  direction: collectionSort.direction === 'asc' ? 'desc' : 'asc',
                })
              }
            >
              <MaterialIcon
                name={collectionSort.direction === 'asc' ? 'arrow_upward' : 'arrow_downward'}
                size={15}
              />
            </button>
            {sortMenuOpen && (
              <div className="dataset-sort-popover" role="menu" aria-label="数据集排序选项">
                {COLLECTION_SORT_OPTIONS.map((opt) => {
                  const active = collectionSort.field === opt.field;
                  return (
                    <button
                      key={opt.field}
                      type="button"
                      role="menuitemradio"
                      aria-checked={active}
                      className={`sidebar-sort-item ${active ? 'active' : ''}`}
                      onClick={() => {
                        if (active) {
                          onCollectionSortChange({
                            field: opt.field,
                            direction: collectionSort.direction === 'asc' ? 'desc' : 'asc',
                          });
                        } else {
                          const defaultDir =
                            opt.field === 'name' || opt.field === 'type' ? 'asc' : 'desc';
                          onCollectionSortChange({ field: opt.field, direction: defaultDir });
                        }
                        setSortMenuOpen(false);
                      }}
                    >
                      <span>{opt.label}</span>
                      {active && (
                        <MaterialIcon
                          name={collectionSort.direction === 'asc' ? 'arrow_upward' : 'arrow_downward'}
                          size={13}
                        />
                      )}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        )}
        {route === 'collection' && activeCollection && (
          <div className="section-header-actions">
            {onOpenPullFromCollection &&
              activeCollection.datasetType !== 'annotation' &&
              activeCollection.datasetType !== 'i2i' &&
              (activeCollection.sourceCollectionIds?.length ?? 0) === 0 && (
              <button
                type="button"
                className="pairing-btn"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenPullFromCollection(activeCollection);
                }}
              >
                <MaterialIcon name="library_add" size={16} style={{ color: '#a8c7fa' }} />
                <span>从其他集合加入</span>
              </button>
            )}
            {onOpenTransferCollection && activeCollection.datasetType !== 'annotation' && (
              <button
                type="button"
                className="pairing-btn"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenTransferCollection(activeCollection);
                }}
              >
                <MaterialIcon name="drive_file_move" size={16} />
                <span>加入其他集合</span>
              </button>
            )}
            {activeCollection.datasetType === 'i2i' && onOpenPairing && (
              <button
                type="button"
                className="pairing-btn"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenPairing(activeCollection.id);
                }}
              >
                <MaterialIcon name="compare" size={16} style={{ color: '#34d399' }} />
                <span>进入配对工作台</span>
              </button>
            )}
            {onOpenDatasetConfig && (
              <button
                type="button"
                className="pairing-btn"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenDatasetConfig(activeCollection);
                }}
              >
                <MaterialIcon name="tune" size={16} style={{ color: '#a8c7fa' }} />
                <span>数据集配置</span>
              </button>
            )}
            {activeColMeta && (
              <span className={`collection-type-badge inline type-${activeColMeta.type}`}>
                {activeColMeta.label}
              </span>
            )}
            {onOpenPushTrain &&
              !activeColMeta?.isValidation &&
              activeColMeta?.type !== 'annotation' && (
              <button
                type="button"
                className="editor-primary-pill"
                style={{ height: 32, padding: '0 13px', fontSize: 12.5 }}
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenPushTrain(activeCollection);
                }}
              >
                <MaterialIcon name="rocket_launch" size={15} />
                <span>推送训练</span>
              </button>
            )}
          </div>
        )}
      </div>

      {route === 'collection' && activeCollection?.datasetType === 'annotation' && (
        <div
          className="merged-sources-bar"
          data-no-marquee
          style={{ borderColor: 'rgba(251,191,36,0.22)' }}
        >
          <div className="merged-sources-lead">
            <MaterialIcon name="label" size={15} style={{ color: '#fcd34d' }} />
            <span>标注数据集</span>
            <span className="merged-sources-hint">
              仅用于保存隐私检测与人工确认结果，不参与 T2I/I2I 训练，也不能作为合并来源
            </span>
          </div>
        </div>
      )}

      {route === 'collection' &&
        activeCollection &&
        getCollectionSourceTag(activeCollection, allCollections || collections)?.kind === 'merged' && (() => {
          const colMap = new Map((allCollections || collections).map((c) => [c.id, c]));
          const sourceIds = activeCollection.sourceCollectionIds || [];
          return (
            <div className="merged-sources-bar" data-no-marquee>
              <div className="merged-sources-lead">
                <MaterialIcon name="lock" size={15} style={{ color: '#a8c7fa' }} />
                <span>动态关联 · 只读 · {sourceIds.length} 个子数据集</span>
                <span className="merged-sources-hint">（不允许直接修改内容，请前往对应子数据集操作）</span>
              </div>
              <div className="merged-sources-chips">
                {sourceIds.map((sid) => {
                  const srcCol = colMap.get(sid);
                  const isTrashed = !srcCol || srcCol.trashed;
                  return (
                    <button
                      key={sid}
                      type="button"
                      className={`merged-source-chip ${isTrashed ? 'trashed' : ''}`}
                      disabled={isTrashed}
                      title={isTrashed ? '源子数据集已移至归档' : `跳转到子数据集“${srcCol.name}”`}
                      onPointerDown={(e) => e.stopPropagation()}
                      onClick={(e) => {
                        e.stopPropagation();
                        if (!isTrashed) onOpenCollection(sid);
                      }}
                    >
                      <span>{srcCol?.name || sid}</span>
                      {isTrashed ? (
                        <span className="merged-source-count">归档</span>
                      ) : (
                        <span className="merged-source-count">
                          {getCollectionAssetCount(sid)}
                        </span>
                      )}
                    </button>
                  );
                })}
                {onOpenDatasetConfig && (
                  <button
                    type="button"
                    className="merged-source-manage-btn"
                    onPointerDown={(e) => e.stopPropagation()}
                    onClick={(e) => {
                      e.stopPropagation();
                      onOpenDatasetConfig(activeCollection);
                    }}
                  >
                    <MaterialIcon name="tune" size={13} />
                    <span>管理关联</span>
                  </button>
                )}
              </div>
            </div>
          );
        })()}

      {isValidationView && activeCollection && (
        <section className="val-dataset-section">
          <div className="val-dataset-head">
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              <span className="library-i2i-title">
                I2I 验证集 · 单图编辑指令配置
              </span>
              <span className="forge-micro-badge captioned">
                已配指令 {validationImages.filter((a) => Boolean((a.caption || '').trim())).length}/
                {validationImages.length}
              </span>
            </div>
            {validationImages.length > 0 && onUpdateAssetCaption && (
              <div
                className="val-batch-prompt-bar"
                data-no-marquee
                onPointerDown={(e) => e.stopPropagation()}
              >
                <input
                  type="text"
                  value={batchValPrompt}
                  onChange={(e) => setBatchValPrompt(e.target.value)}
                  placeholder="批量编辑指令（填入空白项或覆盖全部）…"
                />
                <button
                  type="button"
                  className="pairing-btn"
                  style={{ height: 30, fontSize: 11.5 }}
                  disabled={!batchValPrompt.trim()}
                  onClick={() => {
                    const text = batchValPrompt.trim();
                    if (!text) return;
                    validationImages.forEach((img) => {
                      if (!(img.caption || '').trim()) {
                        onUpdateAssetCaption(img.id, text);
                      }
                    });
                  }}
                >
                  仅填充空白
                </button>
                <button
                  type="button"
                  className="pairing-btn"
                  style={{ height: 30, fontSize: 11.5 }}
                  disabled={!batchValPrompt.trim()}
                  onClick={() => {
                    const text = batchValPrompt.trim();
                    if (!text) return;
                    validationImages.forEach((img) => {
                      onUpdateAssetCaption(img.id, text);
                    });
                  }}
                >
                  覆盖全部
                </button>
              </div>
            )}
          </div>

          {validationImages.length === 0 ? (
            <div className="val-empty-box">
              I2I 验证集内暂无参考图，可点击右上角「从其他集合加入」、直接拖拽图片到此区域，或按 Ctrl/⌘+V 粘贴剪贴板图片，然后为每张参考图单独配置编辑指令。
            </div>
          ) : (
            <div className="val-asset-grid">
              {validationImages.map((img, idx) => (
                <ValAssetCard
                  key={img.id}
                  index={idx}
                  asset={img}
                  selected={selectedIds.includes(img.id)}
                  onPointerDownAsset={handleAssetPointerDown}
                  onClickAsset={handleAssetClick}
                  onContextMenuAsset={(e, id) => {
                    if (!selectedIds.includes(id)) {
                      onSelectIds([id]);
                    }
                    onAssetContextMenu(e, id);
                  }}
                  onOpenCaptionModal={onOpenCaptionModal}
                  onCaptionAssets={onCaptionAssets}
                  onUpscaleAssets={onUpscaleAssets}
                  onTrashAssets={onTrashAssets}
                  onSavePrompt={onUpdateAssetCaption}
                />
              ))}
            </div>
          )}
        </section>
      )}

      {route === 'collection' && activeCollection?.datasetType === 'i2i' && i2iPairs.length > 0 && (
        <section className="library-i2i-section">
          <div className="library-i2i-head">
            <span className="library-i2i-title">已配对图像（{i2iPairs.length} 对）</span>
            {onOpenPairing && (
              <button
                type="button"
                className="pairing-btn"
                onClick={() => onOpenPairing(activeCollection.id)}
              >
                <MaterialIcon name="compare" size={15} style={{ color: '#34d399' }} />
                <span>在配对工作台编辑</span>
              </button>
            )}
          </div>
          <div className="library-i2i-grid">
            {i2iPairs.map((pair) => {
              const startSelected = selectedIds.includes(pair.startAsset.id);
              const endSelected = selectedIds.includes(pair.endAsset.id);
              const colMap = new Map((allCollections || collections).map((c) => [c.id, c]));
              const resolveSourceCol = (collectionId?: string | null) => {
                if (!collectionId || !activeCollection || collectionId === activeCollection.id) {
                  return null;
                }
                const col = colMap.get(collectionId);
                if (!col || col.trashed) return null;
                return col;
              };
              const startSourceCol = !pair.isInherited
                ? resolveSourceCol(pair.startAsset.collectionId)
                : null;
              const endSourceCol = !pair.isInherited
                ? resolveSourceCol(pair.endAsset.collectionId)
                : null;
              const inheritedSourceCol =
                pair.isInherited && pair.sourceCollectionId
                  ? colMap.get(pair.sourceCollectionId)
                  : undefined;
              const canJumpInherited = Boolean(
                inheritedSourceCol && !inheritedSourceCol.trashed
              );
              return (
                <div
                  key={pair.id}
                  className="library-i2i-card"
                  title="点击卡片查看对比与指令；点击单张图片查看大图"
                  onClick={(e) => {
                    if (dragState.active || suppressNextClickRef.current) return;
                    if (e.metaKey || e.ctrlKey) {
                      e.stopPropagation();
                      const pairIds = [pair.startAsset.id, pair.endAsset.id];
                      const bothSelected = pairIds.every((id) => selectedIds.includes(id));
                      const next = bothSelected
                        ? selectedIds.filter((id) => !pairIds.includes(id))
                        : Array.from(new Set([...selectedIds, ...pairIds]));
                      onSelectIds(next);
                      return;
                    }
                    e.stopPropagation();
                    onOpenPairCompare?.(pair);
                  }}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    if (
                      !selectedIds.includes(pair.startAsset.id) &&
                      !selectedIds.includes(pair.endAsset.id)
                    ) {
                      onSelectIds([pair.startAsset.id, pair.endAsset.id]);
                    }
                    onPairContextMenu?.(e, pair);
                  }}
                >
                  <div className="library-i2i-card-head">
                    <span className="pairing-pair-num">#{pair.pairNumber}</span>
                    <span className="pairing-pair-ratio">
                      {pair.endAsset.dimensions || pair.endAsset.aspectRatio}
                    </span>
                  </div>
                  <div className="library-i2i-thumbs">
                    <div
                      data-tile-root
                      data-selectable-id={pair.startAsset.id}
                      className={`library-i2i-thumb-box ${startSelected ? 'selected' : ''}`}
                      title={`点击查看 Start 原图：${pair.startAsset.title}`}
                      onPointerDown={(e) => handleAssetPointerDown(e, pair.startAsset.id)}
                      onClick={(e) => {
                        e.stopPropagation();
                        handleAssetClick(e, pair.startAsset.id);
                      }}
                      onContextMenu={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        if (!selectedIds.includes(pair.startAsset.id)) {
                          onSelectIds([pair.startAsset.id]);
                        }
                        onAssetContextMenu(e, pair.startAsset.id);
                      }}
                    >
                      <LazyImage
                        src={pair.startAsset.thumbnailUrl}
                        alt={pair.startAsset.title}
                        draggable={false}
                      />
                      <span className="library-i2i-side-tag">Start 原图</span>
                      {pair.startAsset.upscaled && !pair.startAsset.upscaling && (
                        <span className="library-i2i-hr-tag">HR</span>
                      )}
                      {pair.startAsset.upscaling && (
                        <span className="library-i2i-upscaling-overlay">
                          <MaterialIcon name="progress_activity" size={16} className="spin" />
                          <span>
                            {pair.startAsset.upscaleStage === '排队中…'
                              ? '排队中…'
                              : `${pair.startAsset.upscaleStage || '放大中…'} ${pair.startAsset.upscaleProgress ?? 0}%`}
                          </span>
                          <span
                            className="library-i2i-upscale-bar"
                            style={{ width: `${pair.startAsset.upscaleProgress ?? 0}%` }}
                          />
                        </span>
                      )}
                      {startSelected && (
                        <span className="library-i2i-check" aria-hidden="true">
                          <MaterialIcon name="check" size={12} />
                        </span>
                      )}
                    </div>
                    <div
                      data-tile-root
                      data-selectable-id={pair.endAsset.id}
                      className={`library-i2i-thumb-box ${endSelected ? 'selected' : ''}`}
                      title={`点击查看 End 目标图：${pair.endAsset.title}`}
                      onPointerDown={(e) => handleAssetPointerDown(e, pair.endAsset.id)}
                      onClick={(e) => {
                        e.stopPropagation();
                        handleAssetClick(e, pair.endAsset.id);
                      }}
                      onContextMenu={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        if (!selectedIds.includes(pair.endAsset.id)) {
                          onSelectIds([pair.endAsset.id]);
                        }
                        onAssetContextMenu(e, pair.endAsset.id);
                      }}
                    >
                      <LazyImage
                        src={pair.endAsset.thumbnailUrl}
                        alt={pair.endAsset.title}
                        draggable={false}
                      />
                      <span className="library-i2i-side-tag end">End 目标</span>
                      {pair.endAsset.upscaled && !pair.endAsset.upscaling && (
                        <span className="library-i2i-hr-tag">HR</span>
                      )}
                      {pair.endAsset.upscaling && (
                        <span className="library-i2i-upscaling-overlay">
                          <MaterialIcon name="progress_activity" size={16} className="spin" />
                          <span>
                            {pair.endAsset.upscaleStage === '排队中…'
                              ? '排队中…'
                              : `${pair.endAsset.upscaleStage || '放大中…'} ${pair.endAsset.upscaleProgress ?? 0}%`}
                          </span>
                          <span
                            className="library-i2i-upscale-bar"
                            style={{ width: `${pair.endAsset.upscaleProgress ?? 0}%` }}
                          />
                        </span>
                      )}
                      {endSelected && (
                        <span className="library-i2i-check" aria-hidden="true">
                          <MaterialIcon name="check" size={12} />
                        </span>
                      )}
                    </div>
                  </div>
                  {pair.isInherited && (inheritedSourceCol || pair.sourceCollectionName) && (
                    <div className="pair-link-row" onPointerDown={(e) => e.stopPropagation()}>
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
                        onClick={(e) => {
                          e.stopPropagation();
                          if (canJumpInherited && pair.sourceCollectionId) {
                            onOpenCollection(pair.sourceCollectionId);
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
                    <div className="pair-link-row" onPointerDown={(e) => e.stopPropagation()}>
                      <MaterialIcon name="hub" size={12} style={{ color: 'rgba(168,199,250,0.9)' }} />
                      {startSourceCol && (
                        <button
                          type="button"
                          className="pair-link-chip start"
                          title={`跳转到 Start 来源数据集“${startSourceCol.name}”`}
                          onClick={(e) => {
                            e.stopPropagation();
                            onOpenCollection(startSourceCol.id);
                          }}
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
                          onClick={(e) => {
                            e.stopPropagation();
                            onOpenCollection(endSourceCol.id);
                          }}
                        >
                          <span>End</span>
                          <strong>{endSourceCol.name}</strong>
                          <MaterialIcon name="open_in_new" size={10} />
                        </button>
                      )}
                    </div>
                  )}
                  <div
                    className="library-i2i-inst"
                    title={pair.instruction || pair.endAsset.caption || '未填写编辑指令'}
                  >
                    {pair.instruction || pair.endAsset.caption || '未填写编辑指令'}
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      )}

      {entries.length === 0 &&
      !isValidationView &&
      !(route === 'collection' && activeCollection?.datasetType === 'i2i' && i2iPairs.length > 0) ? (
        <div
          style={{
            padding: '70px 20px',
            textAlign: 'center',
            color: 'rgba(255,255,255,0.52)',
            fontSize: 14,
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            gap: 14,
          }}
        >
          <span>当前视图暂无匹配的媒体内容，可尝试调整筛选条件、拖拽素材到此工作区，或按 Ctrl/⌘+V 粘贴图片。</span>
          {route === 'library' && onOpenImport && (
            <button
              type="button"
              className="editor-primary-pill"
              onPointerDown={(e) => e.stopPropagation()}
              onClick={(e) => {
                e.stopPropagation();
                onOpenImport();
              }}
            >
              <MaterialIcon name="folder_zip" size={16} />
              <span>从历史数据 / 目录导入</span>
            </button>
          )}
        </div>
      ) : appSettings.viewMode === 'batch' ? (
        <div className="batch-list">
          {displayEntries.map((entry) => {
            if (entry.kind === 'group') {
              const collapsed = collapsedGroups.has(entry.key);
              return (
                <div
                  key={`group-${entry.key}`}
                  className="section-header-row collection-type-group-header"
                  data-no-marquee
                >
                  <button
                    type="button"
                    className="archive-group-toggle"
                    onClick={() => toggleGroupCollapse(entry.key)}
                    aria-expanded={!collapsed}
                  >
                    <MaterialIcon name={collapsed ? 'chevron_right' : 'expand_more'} size={18} />
                    {entry.label}（{entry.count} 个集合）
                  </button>
                  <div className="section-divider-line" />
                </div>
              );
            }
            if (entry.kind === 'collection') {
              const col = entry.item;
              const count = getCollectionAssetCount(col.id);
              const cover = getCollectionCoverUrl(col.id);
              return (
                <div
                  key={col.id}
                  data-tile-root
                  data-selectable-id={col.id}
                  data-drop-collection-id={col.id}
                  className="batch-row"
                  onPointerDown={(e) => handleAssetPointerDown(e, col.id)}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    onCollectionContextMenu(e, col.id);
                  }}
                >
                  <div
                    className="batch-thumb-wrap"
                    style={{ width: 170, height: 170, position: 'relative' }}
                    onClick={() => {
                      if (dragState.active || suppressNextClickRef.current) return;
                      onOpenCollection(col.id);
                    }}
                  >
                    {cover ? (
                      <LazyImage src={cover} alt={col.name} style={{ height: '100%' }} draggable={false} />
                    ) : (
                      <div
                        style={{
                          height: '100%',
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          background: '#202124',
                        }}
                      >
                        <MaterialIcon name="folder" size={38} />
                      </div>
                    )}
                  </div>
                  <div className="batch-meta-col">
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                        <button
                          type="button"
                          style={{ fontSize: 16, fontWeight: 600 }}
                          onClick={() => onOpenCollection(col.id)}
                        >
                          {col.name}
                        </button>
                        <span className={`collection-type-badge inline type-${col.datasetType || 't2i'}`}>
                          {getDatasetTypeMeta(col.datasetType).shortLabel}
                        </span>
                        {(() => {
                          const tag = getCollectionSourceTag(col, allCollections || collections);
                          return tag ? (
                            <span className={`collection-merged-badge ${tag.kind}`} title={tag.title}>
                              <MaterialIcon name={tag.icon} size={12} />
                              <span>{tag.label} · {col.sourceCollectionIds!.length} 源</span>
                            </span>
                          ) : null;
                        })()}
                      </div>
                      <div className="batch-actions-bar">
                        <button
                          type="button"
                          className="icon-btn small"
                          title="批量下载"
                          onClick={() => onDownloadCollection(col)}
                        >
                          <MaterialIcon name="download" size={18} />
                        </button>
                      </div>
                    </div>
                    <div className="batch-meta-line">
                      集合 · 包含 {count} {col.datasetType === 'i2i' ? '对配对' : '项媒体内容'}
                      {(() => {
                        const dt = formatShortDateTime(col.updatedAt ?? col.createdAt);
                        return dt ? ` · 更新于 ${dt}` : '';
                      })()}
                    </div>
                  </div>
                </div>
              );
            }

            const asset = entry.item;
            const ingredients = (asset.ingredientIds || [])
              .map((id) => allActiveAssets.find((x) => x.id === id))
              .filter(Boolean) as MediaAsset[];
            return (
              <div
                key={asset.id}
                data-tile-root
                className="batch-row"
                onContextMenu={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  onAssetContextMenu(e, asset.id);
                }}
              >
                <div
                  className="batch-thumb-wrap"
                  onClick={() => openAssetOrAnnotation(asset.id, 'view')}
                >
                  {asset.unavailable || !asset.thumbnailUrl ? (
                    <div className="annotation-unavailable-tile">
                      <MaterialIcon name="image_not_supported" size={28} />
                      <span>源图不可用</span>
                    </div>
                  ) : (
                    <LazyImage src={asset.thumbnailUrl} alt={asset.title} />
                  )}
                </div>
                <div className="batch-meta-col">
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
                    <span style={{ fontWeight: 600, fontSize: 15 }}>{asset.title}</span>
                    <div className="batch-actions-bar">
                      {!isAnnotationView && asset.kind === 'image' && (
                        <>
                          <button
                            type="button"
                            className="icon-btn small"
                            title="SeedVR2 放大"
                            onClick={() => onUpscaleAssets([asset.id])}
                          >
                            <MaterialIcon name="hd" size={18} style={{ color: '#81e6d9' }} />
                          </button>
                          <button
                            type="button"
                            className="icon-btn small"
                            title="AI 打标"
                            onClick={() =>
                              onOpenCaptionModal
                                ? onOpenCaptionModal(asset.id)
                                : onCaptionAssets([asset.id])
                            }
                          >
                            <MaterialIcon name="subtitles" size={18} style={{ color: '#a8c7fa' }} />
                          </button>
                        </>
                      )}
                      {isAnnotationView ? (
                        <button
                          type="button"
                          className="editor-header-btn"
                          onClick={() => openAssetOrAnnotation(asset.id, 'view')}
                        >
                          <MaterialIcon name="label" size={15} />
                          <span>编辑标注</span>
                        </button>
                      ) : (
                        <>
                          <button
                            type="button"
                            className="icon-btn small"
                            title="下载"
                            onClick={() => onDownloadAsset(asset)}
                          >
                            <MaterialIcon name="download" size={18} />
                          </button>
                          <button
                            type="button"
                            className="icon-btn small"
                            title="重复使用提示"
                            onClick={() => onReusePrompt(asset)}
                          >
                            <MaterialIcon name="keyboard_return" size={18} />
                          </button>
                          <button
                            type="button"
                            className="icon-btn small"
                            title="移至归档"
                            onClick={() => onTrashAssets([asset.id])}
                          >
                            <MaterialIcon name="archive" size={18} />
                          </button>
                        </>
                      )}
                    </div>
                  </div>

                  {asset.prompt && <div className="batch-prompt-text">{asset.prompt}</div>}

                  {asset.description && (
                    <div
                      style={{
                        padding: '8px 10px',
                        borderRadius: 10,
                        background: 'rgba(168, 199, 250, 0.07)',
                        border: '1px solid rgba(168, 199, 250, 0.2)',
                        fontSize: 12.5,
                        lineHeight: '18px',
                        color: 'rgba(255,255,255,0.88)',
                      }}
                    >
                      <span style={{ color: '#a8c7fa', fontWeight: 600, marginRight: 6 }}>
                        描述性打标 · {asset.captionModel || 'JoyCaption'}:
                      </span>
                      {asset.description}
                    </div>
                  )}

                  {ingredients.length > 0 && (
                    <div className="batch-ingredient-row">
                      {ingredients.map((ing) => (
                        <span key={ing.id} className="ingredient-chip">
                          <LazyImage src={ing.thumbnailUrl} alt="" />
                          <span>素材 · {ing.title}</span>
                        </span>
                      ))}
                    </div>
                  )}

                  <div className="batch-meta-line">
                    {asset.origin === 'uploaded' ? (
                      <span>已上传的{asset.kind === 'video' ? '视频' : '图片'} · {asset.dimensions || asset.aspectRatio}</span>
                    ) : (
                      <>
                        <span>创建时间：2026年12月16日</span>
                        <span>·</span>
                        <span>{asset.model || 'Flux.1 Dev'}</span>
                        {asset.thinkingLevel && (
                          <>
                            <span>·</span>
                            <span>
                              思考等级 ·{' '}
                              {asset.thinkingLevel === 'low'
                                ? '低'
                                : asset.thinkingLevel === 'high'
                                ? '高'
                                : '中'}
                            </span>
                          </>
                        )}
                        {asset.resolution && (
                          <>
                            <span>·</span>
                            <span>{asset.resolution}</span>
                          </>
                        )}
                        <span>·</span>
                        <span>{asset.aspectRatio}</span>
                      </>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="fluid-grid">
          {displayEntries.map((entry) => {
            if (entry.kind === 'group') {
              const collapsed = collapsedGroups.has(entry.key);
              return (
                <div
                  key={`group-${entry.key}`}
                  className="section-header-row collection-type-group-header"
                  data-no-marquee
                >
                  <button
                    type="button"
                    className="archive-group-toggle"
                    onClick={() => toggleGroupCollapse(entry.key)}
                    aria-expanded={!collapsed}
                  >
                    <MaterialIcon name={collapsed ? 'chevron_right' : 'expand_more'} size={18} />
                    {entry.label}（{entry.count} 个集合）
                  </button>
                  <div className="section-divider-line" />
                </div>
              );
            }
            if (entry.kind === 'collection') {
              const col = entry.item;
              const count = getCollectionAssetCount(col.id);
              const cover = getCollectionCoverUrl(col.id);
              const isColSelected = selectedIds.includes(col.id);
              const isDropTarget =
                dragState.active &&
                dragState.dropTargetType === 'collection' &&
                dragState.dropTargetId === col.id;
              return (
                <div
                  key={col.id}
                  data-tile-root
                  data-selectable-id={col.id}
                  data-drop-collection-id={col.id}
                  className={`collection-tile-wrap flow-tile-container ${
                    isSmallGrid ? 'size-small' : ''
                  } ${isColSelected ? 'selected' : ''} ${
                    isDropTarget ? 'drop-target-active' : ''
                  }`}
                  style={{ width: rowHeight, height: rowHeight }}
                  onPointerDown={(e) => handleAssetPointerDown(e, col.id)}
                  onClick={(e) => {
                    if (dragState.active || suppressNextClickRef.current) return;
                    if (e.metaKey || e.ctrlKey || e.shiftKey) {
                      e.stopPropagation();
                      const next = isColSelected
                        ? selectedIds.filter((id) => id !== col.id)
                        : [...selectedIds, col.id];
                      onSelectIds(next);
                      return;
                    }
                    onOpenCollection(col.id);
                  }}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    if (!selectedIds.includes(col.id)) {
                      onSelectIds([col.id]);
                    }
                    onCollectionContextMenu(e, col.id);
                  }}
                >
                  <div className="collection-stack-layer" />
                  <div className="collection-stack-layer layer-2" />
                  <div className="tile-inner">
                    {cover ? (
                      <LazyImage className="tile-img" src={cover} alt={col.name} draggable={false} />
                    ) : (
                      <div
                        style={{
                          width: '100%',
                          height: '100%',
                          background: 'var(--collection-stack-empty-fill)',
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          color: 'rgba(255,255,255,0.28)',
                        }}
                      >
                        <MaterialIcon name="folder" size={48} />
                      </div>
                    )}
                    <div className="tile-scrim" />

                    <div className="collection-top-badges">
                      <span
                        className={`collection-type-badge type-${col.datasetType || 't2i'}`}
                        title={getDatasetTypeMeta(col.datasetType).label}
                      >
                        {isSmallGrid ? (
                          getDatasetTypeMeta(col.datasetType).microLabel
                        ) : (
                          getDatasetTypeMeta(col.datasetType).shortLabel
                        )}
                      </span>
                      {(() => {
                        const tag = getCollectionSourceTag(col, allCollections || collections);
                        if (!tag) return null;
                        return (
                          <span className={`collection-merged-badge ${tag.kind}`} title={tag.title}>
                            {isSmallGrid ? (
                              <>
                                <MaterialIcon name={tag.icon} size={10} />
                                <span>{col.sourceCollectionIds!.length}</span>
                              </>
                            ) : (
                              <>
                                <MaterialIcon name={tag.icon} size={12} />
                                <span>{tag.label} · {col.sourceCollectionIds!.length} 源</span>
                              </>
                            )}
                          </span>
                        );
                      })()}
                      <span
                        className="collection-count-badge"
                        title={`${count} 项素材`}
                      >
                        <MaterialIcon name="photo_library" size={13} />
                        <span>{count}</span>
                      </span>
                    </div>

                    <div className="tile-hover-top" onClick={(e) => e.stopPropagation()}>
                      <div className="tile-pill-group">
                        <button
                          type="button"
                          className={`tile-overlay-btn ${col.favorite ? 'favorited' : ''}`}
                          title="收藏"
                          onClick={() => onToggleFavoriteCollection(col.id)}
                        >
                          <MaterialIcon name="favorite" size={16} filled={col.favorite} />
                        </button>
                        <button
                          type="button"
                          className="tile-overlay-btn"
                          title="下载集合"
                          onClick={() => onDownloadCollection(col)}
                        >
                          <MaterialIcon name="download" size={16} />
                        </button>
                        <button
                          type="button"
                          className="tile-overlay-btn"
                          title="更多选项"
                          onClick={(e) => {
                            const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
                            onCollectionContextMenu(
                              {
                                ...e,
                                clientX: rect.left,
                                clientY: rect.bottom + 4,
                              } as React.MouseEvent,
                              col.id
                            );
                          }}
                        >
                          <MaterialIcon name="more_vert" size={16} />
                        </button>
                      </div>
                    </div>

                    <div className="tile-bottom-bar">
                      <span className="collection-title-text" title={col.name}>
                        {col.name}
                      </span>
                    </div>
                  </div>
                </div>
              );
            }

            const asset = entry.item;
            const isSelected = selectedIds.includes(asset.id);
            const clampedRatio = Math.max(0.45, Math.min(2.1, asset.numericRatio || 2 / 3));
            const cardWidth = Math.round(rowHeight * clampedRatio);

            return (
              <div
                key={asset.id}
                data-tile-root
                data-selectable-id={asset.id}
                className={`flow-tile-container ${isSelected ? 'selected' : ''}`}
                style={{ width: cardWidth, height: rowHeight }}
                onPointerDown={(e) => handleAssetPointerDown(e, asset.id)}
                onClick={(e) => handleAssetClick(e, asset.id)}
                onContextMenu={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  if (!selectedIds.includes(asset.id)) {
                    onSelectIds([asset.id]);
                  }
                  onAssetContextMenu(e, asset.id);
                }}
              >
                <div className="tile-inner">
                  {asset.generating ? (
                    <div className="generating-card-surface">
                      <div className="thinking-dots">
                        <span className="thinking-dot" />
                        <span className="thinking-dot" />
                        <span className="thinking-dot" />
                      </div>
                      <span style={{ fontSize: 12, color: 'rgba(255,255,255,0.75)' }}>
                        正在生成… {asset.progress ?? 10}%
                      </span>
                    </div>
                  ) : asset.unavailable || !asset.thumbnailUrl ? (
                    <div className="annotation-unavailable-tile">
                      <MaterialIcon name="image_not_supported" size={34} />
                      <span>{annotationAvailabilityLabel(asset)}</span>
                    </div>
                  ) : (
                    <LazyImage
                      className="tile-img"
                      src={asset.thumbnailUrl}
                      alt={asset.title}
                      draggable={false}
                    />
                  )}
                  <div className="tile-scrim" />

                  {isAnnotationView && (
                    <div
                      className={`annotation-tile-badge ${
                        asset.unavailable ? 'unavailable' : ''
                      }`}
                    >
                      <MaterialIcon
                        name={asset.unavailable ? 'lock' : 'label'}
                        size={12}
                      />
                      <span>
                        {asset.unavailable
                          ? annotationAvailabilityLabel(asset)
                          : `${asset.annotationCount ?? asset.annotations?.length ?? 0} 条标注`}
                      </span>
                    </div>
                  )}

                  {asset.kind === 'video' && !asset.generating && (
                    <div className="video-duration-pill">
                      <MaterialIcon name="play_arrow" size={12} filled /> {asset.durationSec ?? 8} 秒
                    </div>
                  )}

                  {!asset.generating && (asset.upscaled || asset.cropBox || Boolean((asset.description || '').trim())) && (
                    <div className="tile-status-badges">
                      {asset.upscaled && <span className="forge-micro-badge hr">HR</span>}
                      {asset.cropBox && <span className="forge-micro-badge cropped">已裁切</span>}
                      {Boolean((asset.description || '').trim()) && (
                        <span className="forge-micro-badge captioned">已打标</span>
                      )}
                    </div>
                  )}

                  {asset.upscaling && (
                    <div className="upscaling-aurora">
                      <div className="aurora-pill">
                        <MaterialIcon name="hd" size={14} style={{ color: '#34d399' }} />
                        <span>
                          {asset.upscaleStage === '排队中…'
                            ? 'SeedVR2 排队中…'
                            : `${asset.upscaleStage || 'SeedVR2 放大中…'} ${asset.upscaleProgress ?? 0}%`}
                        </span>
                      </div>
                    </div>
                  )}

                  {asset.captionStatus === 'running' && (
                    <div className="captioning-aurora">
                      <div className="aurora-pill">
                        <MaterialIcon name="subtitles" size={14} style={{ color: '#a8c7fa' }} />
                        <span>AI 打标推理中…</span>
                      </div>
                    </div>
                  )}

                  {!asset.generating && !isAnnotationView && (
                    <div className="tile-hover-top" onClick={(e) => e.stopPropagation()}>
                      <div className="tile-pill-group">
                        <button
                          type="button"
                          className={`tile-overlay-btn ${asset.favorite ? 'favorited' : ''}`}
                          title="收藏"
                          onClick={() => onToggleFavoriteAsset(asset.id)}
                        >
                          <MaterialIcon name="favorite" size={16} filled={asset.favorite} />
                        </button>
                        <button
                          type="button"
                          className="tile-overlay-btn"
                          title="更多"
                          onClick={(e) => {
                            const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
                            onAssetContextMenu(
                              {
                                ...e,
                                clientX: rect.left,
                                clientY: rect.bottom + 4,
                              } as React.MouseEvent,
                              asset.id
                            );
                          }}
                        >
                          <MaterialIcon name="more_vert" size={16} />
                        </button>
                      </div>

                      {asset.kind === 'image' && (
                        <div className="tile-pill-group">
                          <button
                            type="button"
                            className="tile-overlay-btn"
                            title="打标 · Caption"
                            onClick={() => onOpenCaptionModal?.(asset.id)}
                          >
                            <MaterialIcon name="subtitles" size={16} />
                          </button>
                          <button
                            type="button"
                            className="tile-overlay-btn"
                            title="裁切图片"
                            onClick={() => openAssetOrAnnotation(asset.id, 'crop')}
                          >
                            <MaterialIcon name="crop" size={16} />
                          </button>
                        </div>
                      )}
                    </div>
                  )}

                  {appSettings.showTileDetails && !asset.generating && (
                    <div className="tile-bottom-bar" onClick={(e) => e.stopPropagation()}>
                      <button
                        type="button"
                        data-detail-trigger
                        className="tile-title-btn"
                        title={asset.title}
                        onClick={() =>
                          setDetailAssetId((prev) => (prev === asset.id ? null : asset.id))
                        }
                      >
                        {asset.title}
                      </button>
                      {!isAnnotationView &&
                        route === 'collection' &&
                        activeCollection &&
                        getCollectionSourceTag(activeCollection, allCollections || collections)?.kind === 'merged' &&
                        asset.collectionId &&
                        asset.collectionId !== activeCollection.id && (() => {
                          const srcCol = (allCollections || collections).find(
                            (c) => c.id === asset.collectionId
                          );
                          return (
                            <span
                              className="asset-source-chip"
                              title={`来自子数据集“${srcCol?.name || asset.collectionId}”`}
                            >
                              {srcCol?.name || '关联'}
                            </span>
                          );
                        })()}
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Marquee Box Selection Overlay */}
      {marquee.active &&
        (marquee.currentX > marquee.startX || marquee.currentY > marquee.startY) && (
          <div
            className="marquee"
            style={{
              left: `${marquee.startX}px`,
              top: `${marquee.startY}px`,
              width: `${Math.max(0, marquee.currentX - marquee.startX)}px`,
              height: `${Math.max(0, marquee.currentY - marquee.startY)}px`,
            }}
          />
        )}

      {/* Card Title Click Metadata Popover */}
      {detailAsset && (
        <div
          data-detail-popover
          className="flow-popover-panel"
          style={{
            position: 'fixed',
            left: '50%',
            bottom: 108,
            transform: 'translateX(-50%)',
            width: 440,
            maxWidth: 'calc(100vw - 32px)',
            padding: 16,
            display: 'flex',
            flexDirection: 'column',
            gap: 10,
            zIndex: 75,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <span style={{ fontWeight: 600, fontSize: 14 }}>{detailAsset.title}</span>
            <button
              type="button"
              className="mini-icon-btn"
              onClick={() => setDetailAssetId(null)}
            >
              <MaterialIcon name="close" size={18} />
            </button>
          </div>

          {detailAsset.prompt && (
            <div style={{ fontSize: 13, lineHeight: '19px', color: 'rgba(255,255,255,0.85)' }}>
              {detailAsset.prompt}
            </div>
          )}

          <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.58)' }}>
            {detailAsset.origin === 'uploaded'
              ? `已上传素材 · ${detailAsset.dimensions || detailAsset.aspectRatio}`
              : `${detailAsset.model || 'Flux.1 Dev'} · ${detailAsset.aspectRatio} · ${
                  detailAsset.resolution || '1K'
                }`}
          </div>

          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
            {isAnnotationView ? (
              <button
                type="button"
                className="editor-primary-pill"
                style={{ height: 30, fontSize: 12 }}
                onClick={() => {
                  openAssetOrAnnotation(detailAsset.id, 'view');
                  setDetailAssetId(null);
                }}
              >
                编辑标注
              </button>
            ) : (
              <>
                <button
                  type="button"
                  style={{
                    height: 30,
                    padding: '0 12px',
                    borderRadius: 999,
                    background: 'rgba(255,255,255,0.1)',
                    fontSize: 12,
                  }}
                  onClick={() => {
                    onAddToPrompt([detailAsset.id]);
                    setDetailAssetId(null);
                  }}
                >
                  添加到提示
                </button>
                <button
                  type="button"
                  className="editor-primary-pill"
                  style={{ height: 30, fontSize: 12 }}
                  onClick={() => {
                    onReusePrompt(detailAsset);
                    setDetailAssetId(null);
                  }}
                >
                  重复使用提示
                </button>
              </>
            )}
          </div>
        </div>
      )}

      {annotationEditorAsset && activeCollection?.datasetType === 'annotation' && (
        <AnnotationEditorModal
          collectionId={activeCollection.id}
          initialAsset={annotationEditorAsset}
          onClose={() => setAnnotationEditorAsset(null)}
        />
      )}
    </div>
  );
};
