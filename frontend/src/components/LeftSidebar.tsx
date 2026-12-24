import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { MaterialIcon } from './MaterialIcon';
import { LazyImage } from './LazyImage';
import {
  getDatasetTypeMeta,
  type ActiveRoute,
  type CollectionItem,
  type CollectionSortConfig,
  type CollectionSortField,
  type ServerInstance,
  type SidebarNavItemId,
} from '../types/flow';
import { getCollectionSourceTag } from '../utils/sourceTag';

const SIDEBAR_SORT_OPTIONS: Array<{ field: CollectionSortField; label: string }> = [
  { field: 'updated', label: '修改日期' },
  { field: 'created', label: '创建日期' },
  { field: 'name', label: '名称' },
  { field: 'type', label: '数据集类型' },
  { field: 'count', label: '素材数量' },
];

/** Resizable sidebar bounds; the default lives in `useFlowStore`. */
export const SIDEBAR_MIN_WIDTH = 168;
export const SIDEBAR_MAX_WIDTH = 520;
export const SIDEBAR_DEFAULT_WIDTH = 231;

interface LeftSidebarProps {
  route: ActiveRoute;
  /** Home page variant: the workspace-level entries (库 / 图像配对 / 归档 /
   * 隐私检测) belong to a workspace, so on the home page the sidebar keeps only
   * the global ones (训练模板 / 训练队列 / 服务在线 / 收起) while reusing the
   * very same chrome, width and collapse behaviour. */
  globalOnly?: boolean;
  activeCollectionId: string | null;
  collections: CollectionItem[];
  collapsed: boolean;
  libraryTreeExpanded: boolean;
  libraryTreeHeight: number;
  libraryTreeAutoFit: boolean;
  /** Resolved width of the sidebar column in px; resizable by dragging its edge. */
  sidebarWidth: number;
  trashCount: number;
  i2iProjectCount: number;
  activeTrainingCount: number;
  servers: ServerInstance[];
  sidebarOrder: SidebarNavItemId[];
  draggingActive: boolean;
  dropTargetCollectionId: string | null;
  onToggleCollapse: () => void;
  onToggleLibraryTree: () => void;
  onResizeLibraryTree: (h: number) => void;
  onResizeSidebar: (width: number) => void;
  onOpenLibraryRoot: () => void;
  onOpenCollection: (id: string) => void;
  onToggleCollectionExpanded: (id: string) => void;
  onCreateCollection: (parentId?: string | null) => void;
  onOpenPairing: () => void;
  onOpenPromptTemplates: () => void;
  onOpenTemplates: () => void;
  onOpenTraining: () => void;
  onOpenServers: () => void;
  onOpenPrivacy: () => void;
  onOpenMaskDesk: () => void;
  onReorderSidebar: (nextOrder: SidebarNavItemId[]) => void;
  onOpenTrash: () => void;
  onCollectionContextMenu: (e: React.MouseEvent, colId: string) => void;
  getCollectionCoverUrl: (id: string) => string | undefined;
  collectionSort?: CollectionSortConfig;
  onCollectionSortChange?: (next: CollectionSortConfig) => void;
  sortCollections?: (list: CollectionItem[]) => CollectionItem[];
}

export const LeftSidebar: React.FC<LeftSidebarProps> = ({
  route,
  globalOnly = false,
  activeCollectionId,
  collections,
  collapsed,
  libraryTreeExpanded,
  libraryTreeHeight,
  libraryTreeAutoFit,
  sidebarWidth,
  trashCount,
  i2iProjectCount,
  activeTrainingCount,
  servers,
  sidebarOrder,
  draggingActive,
  dropTargetCollectionId,
  onToggleCollapse,
  onToggleLibraryTree,
  onResizeLibraryTree,
  onResizeSidebar,
  onOpenLibraryRoot,
  onOpenCollection,
  onToggleCollectionExpanded,
  onCreateCollection,
  onOpenPairing,
  onOpenPromptTemplates,
  onOpenTemplates,
  onOpenTraining,
  onOpenServers,
  onOpenPrivacy,
  onOpenMaskDesk,
  onReorderSidebar,
  onOpenTrash,
  onCollectionContextMenu,
  getCollectionCoverUrl,
  collectionSort,
  onCollectionSortChange,
  sortCollections,
}) => {
  const asideRef = useRef<HTMLElement>(null);
  const sortPopoverRef = useRef<HTMLDivElement>(null);
  const resizeStartRef = useRef<{ y: number; h: number } | null>(null);
  const widthResizeStartRef = useRef<{ x: number; w: number } | null>(null);
  const [resizing, setResizing] = useState(false);
  const suppressClickRef = useRef(false);
  const [sortOpen, setSortOpen] = useState(false);
  const [dragNavId, setDragNavId] = useState<SidebarNavItemId | null>(null);
  const [dropHint, setDropHint] = useState<{
    targetId: SidebarNavItemId;
    position: 'before' | 'after';
  } | null>(null);
  const treeRef = useRef<HTMLDivElement>(null);
  const prevTreeContentHeightRef = useRef(0);
  const [libraryMaxHeight, setLibraryMaxHeight] = useState(460);

  const measureLibraryMaxHeight = useCallback(() => {
    const aside = asideRef.current;
    if (!aside) return 460;
    const style = window.getComputedStyle(aside);
    const paddingTop = parseFloat(style.paddingTop) || 0;
    const paddingBottom = parseFloat(style.paddingBottom) || 0;
    const outerHeight = (el: HTMLElement) => {
      const cs = window.getComputedStyle(el);
      return (
        el.getBoundingClientRect().height +
        (parseFloat(cs.marginTop) || 0) +
        (parseFloat(cs.marginBottom) || 0)
      );
    };
    const children = Array.from(aside.children) as HTMLElement[];
    const tree = treeRef.current;
    const treeBlock = tree?.closest('.sidebar-sortable-item') as HTMLElement | null;
    let fixedHeight = 0;
    children.forEach((child) => {
      if (child === treeBlock) return;
      if (
        child.classList.contains('sidenav-resize-handle') ||
        child.classList.contains('sidenav-spacer')
      ) {
        return;
      }
      fixedHeight += outerHeight(child);
    });
    if (treeBlock) {
      Array.from(treeBlock.children).forEach((child) => {
        if (child === tree) return;
        fixedHeight += outerHeight(child as HTMLElement);
      });
    }
    const available = aside.clientHeight - paddingTop - paddingBottom - fixedHeight;
    return Math.max(90, Math.floor(available));
  }, []);

  const measureTreeContentHeight = useCallback(() => {
    const tree = treeRef.current;
    if (!tree) return 0;
    const style = window.getComputedStyle(tree);
    const paddingTop = parseFloat(style.paddingTop) || 0;
    const paddingBottom = parseFloat(style.paddingBottom) || 0;
    const rowGap = parseFloat(style.rowGap || style.gap) || 0;
    const children = Array.from(tree.children) as HTMLElement[];
    let height = paddingTop + paddingBottom;
    children.forEach((child) => {
      height += child.getBoundingClientRect().height;
    });
    if (children.length > 1) height += rowGap * (children.length - 1);
    return Math.ceil(height);
  }, []);

  useLayoutEffect(() => {
    if (collapsed || globalOnly || !libraryTreeExpanded) {
      prevTreeContentHeightRef.current = 0;
      return;
    }
    const tree = treeRef.current;
    if (!tree) return;
    const nextMax = measureLibraryMaxHeight();
    setLibraryMaxHeight((prev) => (prev === nextMax ? prev : nextMax));
    const contentHeight = measureTreeContentHeight();
    const prevContentHeight = prevTreeContentHeightRef.current;
    prevTreeContentHeightRef.current = contentHeight;
    const effectiveHeight = libraryTreeAutoFit !== false
      ? nextMax
      : Math.min(libraryTreeHeight, nextMax);
    if (
      libraryTreeAutoFit === false &&
      prevContentHeight > 0 &&
      contentHeight !== prevContentHeight
    ) {
      const nextHeight = Math.min(Math.max(contentHeight, 90), nextMax);
      if (Math.abs(nextHeight - effectiveHeight) > 1) {
        onResizeLibraryTree(nextHeight);
      }
    }
  }, [
    collapsed,
    collections,
    globalOnly,
    libraryTreeAutoFit,
    libraryTreeExpanded,
    libraryTreeHeight,
    measureLibraryMaxHeight,
    measureTreeContentHeight,
    onResizeLibraryTree,
    sidebarOrder,
  ]);

  useEffect(() => {
    const aside = asideRef.current;
    if (!aside || typeof ResizeObserver === 'undefined') return;
    const update = () => {
      const nextMax = measureLibraryMaxHeight();
      setLibraryMaxHeight((prev) => (prev === nextMax ? prev : nextMax));
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(aside);
    return () => observer.disconnect();
  }, [measureLibraryMaxHeight, collapsed, globalOnly, libraryTreeExpanded]);

  useEffect(() => {
    if (!sortOpen) return;
    const onDown = (e: PointerEvent) => {
      if (sortPopoverRef.current && !sortPopoverRef.current.contains(e.target as Node)) {
        setSortOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      setSortOpen(false);
    };
    window.addEventListener('pointerdown', onDown);
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('pointerdown', onDown);
      window.removeEventListener('keydown', onKey, true);
    };
  }, [sortOpen]);

  const activeCollections = collections.filter((c) => !c.trashed);
  const activeCollectionIds = new Set(activeCollections.map((c) => c.id));
  // Treat collections with a missing/trashed parent as roots so restored orphans
  // never disappear from the tree.
  const rawRootCollections = activeCollections.filter(
    (c) => !c.parentId || !activeCollectionIds.has(c.parentId)
  );
  const rootCollections = sortCollections ? sortCollections(rawRootCollections) : rawRootCollections;
  const getSourceTag = (col: CollectionItem) => getCollectionSourceTag(col, collections);
  const onlineServers = servers.filter((s) => s.status === 'online').length;
  const anyServerStarting = servers.some((s) => s.status === 'starting' || s.status === 'stopping');
  const serverStatusTone = anyServerStarting ? 'starting' : onlineServers > 0 ? 'online' : 'offline';
  const autoFitLibrary =
    !collapsed && !globalOnly && libraryTreeExpanded && libraryTreeAutoFit !== false;

  const handleSidebarResizePointerDown = (e: React.PointerEvent) => {
    e.preventDefault();
    widthResizeStartRef.current = { x: e.clientX, w: sidebarWidth };
    setResizing(true);
    document.body.style.userSelect = 'none';
    document.body.style.cursor = 'col-resize';
    const onMove = (ev: PointerEvent) => {
      if (!widthResizeStartRef.current) return;
      const next = Math.max(
        SIDEBAR_MIN_WIDTH,
        Math.min(SIDEBAR_MAX_WIDTH, widthResizeStartRef.current.w + (ev.clientX - widthResizeStartRef.current.x))
      );
      onResizeSidebar(next);
    };
    const onUp = () => {
      widthResizeStartRef.current = null;
      setResizing(false);
      document.body.style.userSelect = '';
      document.body.style.cursor = '';
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  };

  const handleResizePointerDown = (e: React.PointerEvent) => {
    e.preventDefault();
    const maxHeight = Math.max(90, measureLibraryMaxHeight());
    const measuredHeight = treeRef.current?.getBoundingClientRect().height;
    const effectiveHeight =
      libraryTreeAutoFit !== false
        ? Math.round(measuredHeight ?? maxHeight)
        : Math.min(libraryTreeHeight, maxHeight);
    setLibraryMaxHeight((prev) => (prev === maxHeight ? prev : maxHeight));
    resizeStartRef.current = {
      y: e.clientY,
      h: effectiveHeight,
    };
    const onMove = (ev: PointerEvent) => {
      if (!resizeStartRef.current) return;
      const next = Math.max(
        90,
        Math.min(maxHeight, resizeStartRef.current.h + (ev.clientY - resizeStartRef.current.y))
      );
      onResizeLibraryTree(next);
    };
    const onUp = () => {
      resizeStartRef.current = null;
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  };

  const handleNavPointerDown = (id: SidebarNavItemId, e: React.PointerEvent) => {
    // 库 is pinned at the top: its position cannot be reordered.
    if (id === 'library') return;
    if (e.button !== 0) return;
    const target = e.target as HTMLElement;
    if (target.closest('button, .library-resize-handle, .collection-tree-scroll')) return;

    const startY = e.clientY;
    let started = false;
    let latestDropHint: { targetId: SidebarNavItemId; position: 'before' | 'after' } | null = null;

    const onMove = (ev: PointerEvent) => {
      if (!started && Math.abs(ev.clientY - startY) <= 5) return;
      if (!started) {
        started = true;
        suppressClickRef.current = true;
        setDragNavId(id);
      }
      const blocks = Array.from(
        asideRef.current?.querySelectorAll<HTMLElement>('[data-sidebar-item-id]') || []
      );
      if (blocks.length === 0) return;

      let chosen: { targetId: SidebarNavItemId; position: 'before' | 'after' } | null = null;
      let bestDist = Infinity;
      for (const el of blocks) {
        const targetId = el.dataset.sidebarItemId as SidebarNavItemId;
        const rect = el.getBoundingClientRect();
        if (ev.clientY >= rect.top && ev.clientY <= rect.bottom) {
          chosen = {
            targetId,
            position: ev.clientY < rect.top + rect.height / 2 ? 'before' : 'after',
          };
          break;
        }
        const center = rect.top + rect.height / 2;
        const dist = Math.abs(ev.clientY - center);
        if (dist < bestDist) {
          bestDist = dist;
          chosen = { targetId, position: ev.clientY < center ? 'before' : 'after' };
        }
      }
      latestDropHint = chosen;
      setDropHint(chosen);
    };

    const onUp = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      setDragNavId(null);
      setDropHint(null);
      if (started) {
        setTimeout(() => {
          suppressClickRef.current = false;
        }, 0);
        if (latestDropHint && latestDropHint.targetId !== id) {
          const filtered = sidebarOrder.filter((item) => item !== id);
          const targetIdx = filtered.indexOf(latestDropHint.targetId);
          if (targetIdx !== -1) {
            const insertIdx = latestDropHint.position === 'before' ? targetIdx : targetIdx + 1;
            const nextOrder = [...filtered];
            nextOrder.splice(insertIdx, 0, id);
            if (nextOrder.some((item, idx) => item !== sidebarOrder[idx])) {
              onReorderSidebar(nextOrder);
            }
          }
        }
      }
    };

    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  };

  const renderSortableBlock = (itemId: SidebarNavItemId) => {
    const isDragging = dragNavId === itemId;
    const isDropBefore =
      dropHint?.targetId === itemId && dropHint.position === 'before' && dragNavId !== itemId;
    const isDropAfter =
      dropHint?.targetId === itemId && dropHint.position === 'after' && dragNavId !== itemId;
    const wrapperClass = [
      'sidebar-sortable-item',
      isDragging ? 'dragging' : '',
      isDropBefore ? 'drop-before' : '',
      isDropAfter ? 'drop-after' : '',
    ]
      .filter(Boolean)
      .join(' ');

    if (itemId === 'library') {
      return (
        <div
          key={itemId}
          className="sidebar-sortable-item library-sortable-item"
        >
          {/* 库 Pill */}
          <div
            role="button"
            tabIndex={0}
            data-drop-collection-id="__root__"
            className={`nav-pill-row ${route === 'library' || route === 'collection' ? 'active' : ''} ${
              dropTargetCollectionId === '__root__' ? 'drop-target-active' : ''
            }`}
            onClick={() => {
              if (suppressClickRef.current) return;
              onOpenLibraryRoot();
            }}
            onKeyDown={(e) => e.key === 'Enter' && onOpenLibraryRoot()}
            title={collapsed ? '库' : undefined}
          >
            <MaterialIcon name="folder" size={20} filled={route === 'library'} />
            {!collapsed && (
              <>
                <span className="nav-label">库</span>
                <div className="nav-row-actions" onClick={(e) => e.stopPropagation()}>
                  {collectionSort && onCollectionSortChange && (
                    <div ref={sortPopoverRef} style={{ position: 'relative' }}>
                      <button
                        type="button"
                        className="mini-icon-btn"
                        title={`排序：${SIDEBAR_SORT_OPTIONS.find((o) => o.field === collectionSort.field)?.label || '修改日期'}（${collectionSort.direction === 'asc' ? '升序' : '降序'}）`}
                        aria-label="集合排序"
                        onClick={() => setSortOpen((v) => !v)}
                      >
                        <MaterialIcon name="sort" size={16} />
                      </button>
                      {sortOpen && (
                        <div className="sidebar-sort-popover" role="menu" aria-label="集合排序选项">
                          {SIDEBAR_SORT_OPTIONS.map((opt) => {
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
                                    onCollectionSortChange({
                                      field: opt.field,
                                      direction:
                                        opt.field === 'name' || opt.field === 'type' ? 'asc' : 'desc',
                                    });
                                  }
                                  setSortOpen(false);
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
                  <button
                    type="button"
                    className="mini-icon-btn"
                    title="创建集合"
                    aria-label="创建集合"
                    onClick={() => onCreateCollection(null)}
                  >
                    <MaterialIcon name="add" size={18} />
                  </button>
                  <button
                    type="button"
                    className="mini-icon-btn"
                    title={libraryTreeExpanded ? '收起库列表' : '展开库列表'}
                    aria-label="展开/收起库列表"
                    onClick={onToggleLibraryTree}
                  >
                    <MaterialIcon
                      name={libraryTreeExpanded ? 'keyboard_arrow_up' : 'keyboard_arrow_down'}
                      size={18}
                    />
                  </button>
                </div>
              </>
            )}
          </div>

          {/* Collection Tree */}
          {!collapsed && libraryTreeExpanded && (
            <div
              ref={treeRef}
              className="collection-tree-scroll"
              role="list"
              aria-label="集合"
              style={
                autoFitLibrary
                  ? undefined
                  : { height: `${Math.min(libraryTreeHeight, libraryMaxHeight)}px` }
              }
            >
              {rootCollections.map((col) => {
                const rawChildren = collections.filter((c) => !c.trashed && c.parentId === col.id);
                const children = sortCollections ? sortCollections(rawChildren) : rawChildren;
                const cover = getCollectionCoverUrl(col.id);
                const isActive = route === 'collection' && activeCollectionId === col.id;
                const isDrop = dropTargetCollectionId === col.id;
                return (
                  <div key={col.id} role="listitem">
                    <div
                      data-drop-collection-id={col.id}
                      className={`nested-list-row ${isActive ? 'active' : ''} ${
                        isDrop ? 'drop-target-active' : ''
                      }`}
                      onClick={() => onOpenCollection(col.id)}
                      onContextMenu={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        onCollectionContextMenu(e, col.id);
                      }}
                    >
                      {cover ? (
                        <LazyImage className="nested-thumb" src={cover} alt="" />
                      ) : (
                        <div
                          className="nested-thumb"
                          style={{ display: 'flex', alignItems: 'center', justifyContent: 'center' }}
                        >
                          <MaterialIcon name="folder" size={14} />
                        </div>
                      )}
                      <span
                        className="nested-title"
                        title={
                          col.triggerWord ? `${col.name} · 触发词: ${col.triggerWord}` : col.name
                        }
                      >
                        {col.name}
                      </span>
                      {(() => {
                        const sourceTag = getSourceTag(col);
                        return sourceTag ? (
                          <span
                            className={`collection-source-mini ${sourceTag.kind}`}
                            title={sourceTag.title}
                          >
                            <MaterialIcon name={sourceTag.icon} size={10} />
                            <span>{sourceTag.label}</span>
                          </span>
                        ) : null;
                      })()}
                      <span
                        className={`sidebar-dataset-badge type-${col.datasetType || 't2i'}`}
                        title={
                          col.datasetType === 'annotation'
                            ? '标注数据集 · 不参与 T2I/I2I 训练'
                            : getDatasetTypeMeta(col.datasetType).label
                        }
                      >
                        {getDatasetTypeMeta(col.datasetType).shortLabel}
                      </span>
                      {col.triggerWord && (
                        <span
                          style={{
                            fontSize: 10,
                            padding: '1px 5px',
                            borderRadius: 6,
                            background: 'rgba(168,199,250,0.14)',
                            color: '#a8c7fa',
                            flexShrink: 0,
                          }}
                        >
                          {col.triggerWord}
                        </span>
                      )}
                      {children.length > 0 && (
                        <button
                          type="button"
                          className="mini-icon-btn"
                          aria-label={col.expanded ? `收起“${col.name}”` : `展开“${col.name}”`}
                          onClick={(e) => {
                            e.stopPropagation();
                            onToggleCollectionExpanded(col.id);
                          }}
                        >
                          <MaterialIcon
                            name={col.expanded ? 'keyboard_arrow_up' : 'keyboard_arrow_down'}
                            size={16}
                          />
                        </button>
                      )}
                    </div>

                    {col.expanded &&
                      children.map((child) => {
                        const childCover = getCollectionCoverUrl(child.id);
                        const childActive = route === 'collection' && activeCollectionId === child.id;
                        const childDrop = dropTargetCollectionId === child.id;
                        return (
                          <div
                            key={child.id}
                            data-drop-collection-id={child.id}
                            className={`nested-list-row child ${childActive ? 'active' : ''} ${
                              childDrop ? 'drop-target-active' : ''
                            }`}
                            onClick={() => onOpenCollection(child.id)}
                            onContextMenu={(e) => {
                              e.preventDefault();
                              e.stopPropagation();
                              onCollectionContextMenu(e, child.id);
                            }}
                          >
                            {childCover ? (
                              <LazyImage className="nested-thumb" src={childCover} alt="" />
                            ) : (
                              <div
                                className="nested-thumb"
                                style={{
                                  display: 'flex',
                                  alignItems: 'center',
                                  justifyContent: 'center',
                                }}
                              >
                                <MaterialIcon name="folder" size={14} />
                              </div>
                            )}
                            <span className="nested-title" title={child.name}>
                              {child.name}
                            </span>
                            {(() => {
                              const sourceTag = getSourceTag(child);
                              return sourceTag ? (
                                <span
                                  className={`collection-source-mini ${sourceTag.kind}`}
                                  title={sourceTag.title}
                                >
                                  <MaterialIcon name={sourceTag.icon} size={10} />
                                  <span>{sourceTag.label}</span>
                                </span>
                              ) : null;
                            })()}
                            <span
                              className={`sidebar-dataset-badge type-${child.datasetType || 't2i'}`}
                              title={
                                child.datasetType === 'annotation'
                                  ? '标注数据集 · 不参与 T2I/I2I 训练'
                                  : getDatasetTypeMeta(child.datasetType).label
                              }
                            >
                              {getDatasetTypeMeta(child.datasetType).shortLabel}
                            </span>
                          </div>
                        );
                      })}
                  </div>
                );
              })}
            </div>
          )}

          {/* Draggable Resize Separator */}
          {!collapsed && (
            <div
              className="library-resize-handle"
              role="separator"
              aria-label="调整媒体库大小"
              onPointerDown={handleResizePointerDown}
            >
              <div className="library-resize-line" />
            </div>
          )}
        </div>
      );
    }

    if (itemId === 'pairing') {
      return (
        <div
          key={itemId}
          data-sidebar-item-id={itemId}
          className={wrapperClass}
          onPointerDown={(e) => handleNavPointerDown(itemId, e)}
        >
          <div
            role="button"
            tabIndex={0}
            className={`nav-pill-row ${route === 'pairing' ? 'active' : ''}`}
            onClick={() => {
              if (suppressClickRef.current) return;
              onOpenPairing();
            }}
            onKeyDown={(e) => e.key === 'Enter' && onOpenPairing()}
            title={collapsed ? '图像配对' : '拖拽可调整顺序'}
          >
            <MaterialIcon name="compare" size={20} filled={route === 'pairing'} />
            {!collapsed && (
              <>
                <span className="nav-label">图像配对</span>
                {i2iProjectCount > 0 && (
                  <span
                    style={{
                      fontSize: 11,
                      padding: '1px 7px',
                      borderRadius: 999,
                      background: 'rgba(168, 199, 250, 0.18)',
                      color: '#a8c7fa',
                      fontWeight: 600,
                    }}
                  >
                    {i2iProjectCount}
                  </span>
                )}
                <MaterialIcon name="drag_indicator" size={14} className="nav-drag-grip" />
              </>
            )}
          </div>
        </div>
      );
    }

    if (itemId === 'trash') {
      return (
        <div
          key={itemId}
          data-sidebar-item-id={itemId}
          className={wrapperClass}
          onPointerDown={(e) => handleNavPointerDown(itemId, e)}
        >
          <div
            role="button"
            tabIndex={0}
            className={`nav-pill-row ${route === 'trash' ? 'active' : ''}`}
            onClick={() => {
              if (suppressClickRef.current) return;
              onOpenTrash();
            }}
            onKeyDown={(e) => e.key === 'Enter' && onOpenTrash()}
            title={collapsed ? '归档' : '拖拽可调整顺序'}
          >
            <MaterialIcon name="archive" size={20} filled={route === 'trash'} />
            {!collapsed && (
              <>
                <span className="nav-label">归档</span>
                {trashCount > 0 && (
                  <span
                    style={{
                      fontSize: 11,
                      padding: '1px 7px',
                      borderRadius: 999,
                      background: 'rgba(255,255,255,0.12)',
                      color: 'rgba(255,255,255,0.85)',
                    }}
                  >
                    {trashCount}
                  </span>
                )}
                <MaterialIcon name="drag_indicator" size={14} className="nav-drag-grip" />
              </>
            )}
          </div>
        </div>
      );
    }

    if (itemId === 'mask') {
      return (
        <div
          key={itemId}
          data-sidebar-item-id={itemId}
          className={wrapperClass}
          onPointerDown={(e) => handleNavPointerDown(itemId, e)}
        >
          <div
            role="button"
            tabIndex={0}
            className={`nav-pill-row mask-nav-entry ${route === 'mask' ? 'active' : ''}`}
            onClick={() => {
              if (suppressClickRef.current) return;
              onOpenMaskDesk();
            }}
            onKeyDown={(e) => e.key === 'Enter' && onOpenMaskDesk()}
            title={collapsed ? '遮一下' : '拖拽可调整顺序'}
            aria-label="遮一下"
          >
            <MaterialIcon name="blur_on" size={20} filled={route === 'mask'} />
            {!collapsed && (
              <>
                <span className="nav-label">遮一下</span>
                <MaterialIcon name="drag_indicator" size={14} className="nav-drag-grip" />
              </>
            )}
          </div>
        </div>
      );
    }

    if (itemId === 'privacy') {
      return (
        <div
          key={itemId}
          data-sidebar-item-id={itemId}
          className={wrapperClass}
          onPointerDown={(e) => handleNavPointerDown(itemId, e)}
        >
          <div
            role="button"
            tabIndex={0}
            className={`nav-pill-row privacy-nav-entry ${route === 'privacy' ? 'active' : ''}`}
            onClick={() => {
              if (suppressClickRef.current) return;
              onOpenPrivacy();
            }}
            onKeyDown={(e) => e.key === 'Enter' && onOpenPrivacy()}
            title={collapsed ? '隐私检测' : '拖拽可调整顺序'}
            aria-label="隐私检测"
          >
            <MaterialIcon name="privacy_tip" size={20} filled={route === 'privacy'} />
            {!collapsed && (
              <>
                <span className="nav-label">隐私检测</span>
                <MaterialIcon name="drag_indicator" size={14} className="nav-drag-grip" />
              </>
            )}
          </div>
        </div>
      );
    }
  };

  // 提示词模板 / 训练模板 / 训练队列 / 服务在线 are fixed global entries:
  // rendered right above 收起, outside the draggable sidebarOrder.
  const renderGlobalBlock = (
    itemId: 'prompt-templates' | 'templates' | 'training' | 'servers'
  ) => {
    if (itemId === 'prompt-templates') {
      return (
        <div key={itemId} className="sidebar-global-item">
          <div
            role="button"
            tabIndex={0}
            className={`nav-pill-row ${route === 'prompt-templates' ? 'active' : ''}`}
            onClick={() => {
              if (suppressClickRef.current) return;
              onOpenPromptTemplates();
            }}
            onKeyDown={(e) => e.key === 'Enter' && onOpenPromptTemplates()}
            title={collapsed ? '提示词模板' : '全局 · 提示词模板'}
            aria-label="提示词模板页面"
          >
            <MaterialIcon
              name="edit_note"
              size={20}
              filled={route === 'prompt-templates'}
            />
            {!collapsed && (
              <>
                <span className="nav-label">提示词模板</span>
              </>
            )}
          </div>
        </div>
      );
    }

    if (itemId === 'templates') {
      return (
        <div key={itemId} className="sidebar-global-item">
          <div
            role="button"
            tabIndex={0}
            className={`nav-pill-row ${route === 'templates' ? 'active' : ''}`}
            onClick={() => {
              if (suppressClickRef.current) return;
              onOpenTemplates();
            }}
            onKeyDown={(e) => e.key === 'Enter' && onOpenTemplates()}
            title={collapsed ? '训练模板' : '全局 · 训练模板'}
            aria-label="训练模板页面"
          >
            <MaterialIcon
              name="view_agenda"
              size={20}
              filled={route === 'templates'}
            />
            {!collapsed && (
              <>
                <span className="nav-label">训练模板</span>
              </>
            )}
          </div>
        </div>
      );
    }

    if (itemId === 'training') {
      return (
        <div key={itemId} className="sidebar-global-item">
          <div
            role="button"
            tabIndex={0}
            className={`nav-pill-row ${route === 'training' ? 'active' : ''}`}
            onClick={() => {
              if (suppressClickRef.current) return;
              onOpenTraining();
            }}
            onKeyDown={(e) => e.key === 'Enter' && onOpenTraining()}
            title={collapsed ? '训练队列' : '全局 · 训练队列'}
          >
            <MaterialIcon name="model_training" size={20} filled={route === 'training'} />
            {!collapsed && (
              <>
                <span className="nav-label">训练队列</span>
                {activeTrainingCount > 0 && (
                  <span
                    style={{
                      fontSize: 11,
                      padding: '1px 7px',
                      borderRadius: 999,
                      background: 'rgba(52, 211, 153, 0.2)',
                      color: '#34d399',
                      fontWeight: 600,
                    }}
                  >
                    {activeTrainingCount}
                  </span>
                )}
              </>
            )}
          </div>
        </div>
      );
    }

    return (
      <div key={itemId} className="sidebar-global-item">
        <div
          role="button"
          tabIndex={0}
          className={`nav-pill-row ${route === 'servers' ? 'active' : ''}`}
          onClick={() => {
            if (suppressClickRef.current) return;
            onOpenServers();
          }}
          onKeyDown={(e) => e.key === 'Enter' && onOpenServers()}
          title={collapsed ? `服务在线 ${onlineServers}/${servers.length}` : '全局 · 服务在线'}
          aria-label="服务状态页面"
        >
          <span className="nav-icon-wrap">
            <MaterialIcon name="dns" size={20} filled={route === 'servers'} />
            {collapsed && <span className={`nav-collapsed-dot status-dot ${serverStatusTone}`} />}
          </span>
          {!collapsed && (
            <>
              <span className="nav-label">服务在线</span>
              <span className={`nav-status-badge ${serverStatusTone}`}>
                <span className={`status-dot ${serverStatusTone}`} />
                {onlineServers}/{servers.length}
              </span>
            </>
          )}
        </div>
      </div>
    );
  };

  return (
    <aside
      ref={asideRef}
      className={`project-sidenav ${collapsed ? 'collapsed' : ''} ${
        draggingActive ? 'dragging-mode' : ''
      } ${resizing ? 'resizing' : ''} ${!globalOnly ? 'workspace-nav' : ''} ${
        autoFitLibrary ? 'library-auto-fit' : ''
      }`}
      aria-label={globalOnly ? "全局导航" : "项目导航"}
      style={collapsed ? undefined : { width: `${sidebarWidth}px` }}
    >
      {!collapsed && (
        <div
          className="sidenav-resize-handle"
          role="separator"
          aria-label="调整侧边栏宽度"
          aria-orientation="vertical"
          aria-valuemin={SIDEBAR_MIN_WIDTH}
          aria-valuemax={SIDEBAR_MAX_WIDTH}
          aria-valuenow={Math.round(sidebarWidth)}
          onPointerDown={handleSidebarResizePointerDown}
          onDoubleClick={() => onResizeSidebar(SIDEBAR_DEFAULT_WIDTH)}
        />
      )}

      {!globalOnly && sidebarOrder.map((itemId) => renderSortableBlock(itemId))}

      {/* 全局入口：提示词模板 + 训练模板 + 训练队列 + 服务在线（固定不可拖拽，紧贴收起上方） */}
      <div className="sidenav-spacer" />
      {!globalOnly && (
        <div className="sidenav-section-divider" role="separator" aria-label="全局功能" />
      )}
      {renderGlobalBlock('prompt-templates')}
      {renderGlobalBlock('templates')}
      {renderGlobalBlock('training')}
      {renderGlobalBlock('servers')}

      {/* 收起 */}
      <div
        role="button"
        tabIndex={0}
        className="nav-pill-row"
        onClick={onToggleCollapse}
        onKeyDown={(e) => e.key === 'Enter' && onToggleCollapse()}
        title={collapsed ? '展开侧边栏' : '收起'}
      >
        <MaterialIcon name={collapsed ? 'left_panel_open' : 'left_panel_close'} size={20} />
        {!collapsed && <span>收起</span>}
      </div>
    </aside>
  );
};
