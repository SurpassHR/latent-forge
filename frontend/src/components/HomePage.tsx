import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  getDatasetTypeMeta,
  type CollectionItem,
  type MediaAsset,
  type WorkspaceItem,
  type WorkspaceSummary,
} from '../types/flow';
import { MaterialIcon } from './MaterialIcon';
import { useMarqueeSelection } from '../hooks/useMarqueeSelection';

type WorkspaceSortMode = 'updated' | 'name' | 'size';

/** Storage folder name of the workspace seeded on a fresh install. */
export const PRIMARY_WORKSPACE_ID = 'ws-default';

export interface WorkspaceCardData {
  id: string;
  name: string;
  pinned: boolean;
  assetCount: number;
  collectionCount: number;
  coverUrl?: string;
  updatedAt: number;
}

interface HomePageProps {
  workspaces: WorkspaceItem[];
  /** Workspace currently loaded in the client; the only one whose covers can be
   * resolved from local state. */
  activeWorkspaceId: string | null;
  /** Per-workspace storage summaries (counts come from each workspace's own DB). */
  workspaceSummaries: WorkspaceSummary[];
  projectTitle: string;
  collections: CollectionItem[];
  allActiveAssets: MediaAsset[];
  getCollectionAssetCount: (collectionId: string) => number;
  getCollectionCoverUrl: (collectionId: string) => string | undefined;
  onOpenWorkspace: (workspace: WorkspaceCardData) => void;
  onCreateWorkspace: (name: string) => void | Promise<void>;
  onRenameWorkspace: (workspace: WorkspaceItem) => void;
  /** Delete one or more workspaces; a multi-select deletes the whole set. */
  onDeleteWorkspace: (workspaceIds: string[]) => void;
  onTogglePin: (workspaceId: string) => void;
  /** Global (top-level) pages reachable from any workspace. */
  onOpenPromptTemplates: () => void;
  onOpenTemplates: () => void;
  onOpenTraining: () => void;
  onOpenServers: () => void;
}

function formatUpdatedAt(ts: number): string {
  if (!Number.isFinite(ts) || ts <= 0) return '暂无内容';
  const diffMs = Date.now() - ts;
  const diffMin = Math.floor(diffMs / 60000);
  if (diffMin < 1) return '刚刚更新';
  if (diffMin < 60) return `${diffMin} 分钟前`;
  const diffHours = Math.floor(diffMin / 60);
  if (diffHours < 24) return `${diffHours} 小时前`;
  const diffDays = Math.floor(diffHours / 24);
  if (diffDays < 7) return `${diffDays} 天前`;
  const d = new Date(ts);
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const dd = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${mm}-${dd}`;
}

/**
 * Storage estimate: the asset model has no byte size, so this approximates from
 * pixel dimensions (and falls back to a per-asset default) and is labelled 估算.
 */
function estimateAssetBytes(asset: MediaAsset): number {
  if (asset.dimensions && asset.dimensions.includes('x')) {
    const [wRaw, hRaw] = asset.dimensions.toLowerCase().split('x');
    const w = Number(wRaw);
    const h = Number(hRaw);
    if (w > 0 && h > 0) {
      const pixels = w * h;
      const bytesPerPixel = asset.upscaled ? 3.2 : 1.9;
      return Math.min(pixels * bytesPerPixel, 24 * 1024 * 1024);
    }
  }
  return asset.resolution === '2K' ? 6 * 1024 * 1024
    : asset.resolution === '1K' ? 2.5 * 1024 * 1024
    : asset.upscaled ? 4 * 1024 * 1024
    : 1.5 * 1024 * 1024;
}

function formatStorage(bytes: number): string {
  if (bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let unitIndex = 0;
  while (value >= 1024 && unitIndex < units.length - 1) {
    value /= 1024;
    unitIndex += 1;
  }
  const precision = value >= 100 || unitIndex === 0 ? 0 : 1;
  return `${value.toFixed(precision)} ${units[unitIndex]}`;
}

export const HomePage: React.FC<HomePageProps> = ({
  workspaces,
  activeWorkspaceId,
  workspaceSummaries,
  projectTitle,
  collections,
  allActiveAssets,
  getCollectionAssetCount,
  getCollectionCoverUrl,
  onOpenWorkspace,
  onCreateWorkspace,
  onRenameWorkspace,
  onDeleteWorkspace,
  onTogglePin,
  onOpenPromptTemplates,
  onOpenTemplates,
  onOpenTraining,
  onOpenServers,
}) => {
  const [searchQuery, setSearchQuery] = useState('');
  const [sortMode, setSortMode] = useState<WorkspaceSortMode>('updated');
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [createName, setCreateName] = useState('');
  const [cardMenuId, setCardMenuId] = useState<string | null>(null);
  const createInputRef = useRef<HTMLInputElement | null>(null);
  // Desktop-style context menu: anchored at the pointer, opened by right-click
  // on a card (per-workspace actions) or on empty canvas (new workspace).
  const [contextMenu, setContextMenu] = useState<
    | null
    | { x: number; y: number; workspace: WorkspaceCardData }
    | { x: number; y: number; workspace: null }
  >(null);
  const contextMenuRef = useRef<HTMLDivElement | null>(null);
  // Box (marquee) selection over the workspace grid, reusing the same hook the
  // asset canvas uses so the operation area behaves like a desktop.
  const canvasRef = useRef<HTMLDivElement | null>(null);
  const [selectedWorkspaceIds, setSelectedWorkspaceIds] = useState<string[]>([]);
  const { marquee, onPointerDown: handleMarqueePointerDown } = useMarqueeSelection({
    containerRef: canvasRef,
    selectedIds: selectedWorkspaceIds,
    onSelect: setSelectedWorkspaceIds,
    ignoreSelectors: ['button', 'input', 'select', 'textarea', '[data-no-marquee]'],
    moveThreshold: 4,
    suppressClickAfterMarquee: true,
  });

  // Delete acts on the whole multi-selection when the right-clicked card is
  // part of it (desktop convention: the menu applies to the selection), and on
  // that single card otherwise.
  const deleteTargets = (workspaceId: string): string[] =>
    selectedWorkspaceIds.includes(workspaceId) && selectedWorkspaceIds.length > 0
      ? selectedWorkspaceIds
      : [workspaceId];

  const deleteLabel = (workspaceId: string): string => {
    const count = deleteTargets(workspaceId).length;
    return count > 1 ? `删除 ${count} 个工作区` : '删除';
  };

  useEffect(() => {
    if (!createModalOpen) return;
    const raf = window.requestAnimationFrame(() => {
      createInputRef.current?.focus();
      createInputRef.current?.select();
    });
    return () => window.cancelAnimationFrame(raf);
  }, [createModalOpen]);

  useEffect(() => {
    if (!createModalOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopPropagation();
      setCreateModalOpen(false);
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [createModalOpen]);

  // Each workspace is a real, isolated data domain. Card counts come from the
  // per-workspace summaries (each workspace's own DB), so the home page shows
  // correct numbers regardless of which workspace is currently active.
  const workspaceCards = useMemo<WorkspaceCardData[]>(() => {
    const summaryById = new Map(workspaceSummaries.map((s) => [s.id, s]));
    const cards: WorkspaceCardData[] = [];
    // Prefer the registry list; fall back to summaries if the registry is empty.
    const sourceIds = workspaces.length > 0
      ? workspaces.map((w) => w.id)
      : workspaceSummaries.map((s) => s.id);
    for (const id of sourceIds) {
      const ws = workspaces.find((w) => w.id === id);
      const summary = summaryById.get(id);
      cards.push({
        id,
        name: ws?.name || summary?.name || '未命名工作区',
        pinned: Boolean(ws?.pinned ?? summary?.pinned),
        assetCount: summary?.assetCount ?? 0,
        collectionCount: summary?.collectionCount ?? 0,
        // Only the workspace currently loaded in the client can be resolved from
        // local state; every other workspace takes its cover from the summary's
        // own database, so the cards stop showing one identical image.
        coverUrl:
          summary && summary.assetCount > 0
            ? summary.id === activeWorkspaceId
              ? collections
                  .filter((c) => !c.trashed)
                  .map((c) => getCollectionCoverUrl(c.id))
                  .find(Boolean) ?? allActiveAssets[0]?.thumbnailUrl
              : summary.coverAssetId
                ? `/media/${summary.coverAssetId}/thumb?workspaceId=${encodeURIComponent(
                    summary.id
                  )}`
                : undefined
            : undefined,
        updatedAt: summary?.updatedAt ?? 0,
      });
    }
    return cards;
  }, [workspaces, workspaceSummaries, collections, allActiveAssets, getCollectionCoverUrl, activeWorkspaceId]);

  const visibleCards = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    let list = workspaceCards.filter((w) => !q || w.name.toLowerCase().includes(q));
    list = [...list].sort((a, b) => {
      if (a.pinned !== b.pinned) return a.pinned ? -1 : 1;
      if (sortMode === 'name') return a.name.localeCompare(b.name, 'zh-CN');
      if (sortMode === 'size') return b.assetCount - a.assetCount;
      return b.updatedAt - a.updatedAt;
    });
    return list;
  }, [workspaceCards, searchQuery, sortMode]);

  const totals = useMemo(() => {
    // Aggregate across ALL workspaces (not just the active one) so the footer
    // reflects the whole installation regardless of which workspace is open.
    const totalAssets = workspaceSummaries.reduce((sum, s) => sum + s.assetCount, 0);
    const totalCollections = workspaceSummaries.reduce((sum, s) => sum + s.collectionCount, 0);
    return {
      workspaceCount: workspaceCards.length,
      collectionCount: totalCollections,
      assetCount: totalAssets,
      storageLabel: '—',
    };
  }, [workspaceCards.length, workspaceSummaries]);

  // Drop deleted ids from the selection so no highlight points at a card that
  // no longer exists.
  useEffect(() => {
    setSelectedWorkspaceIds((prev) => {
      const live = new Set(workspaceCards.map((c) => c.id));
      const next = prev.filter((id) => live.has(id));
      return next.length === prev.length ? prev : next;
    });
  }, [workspaceCards]);

  const submitCreate = () => {
    const name = createName.trim();
    if (!name) return;
    setCreateModalOpen(false);
    void onCreateWorkspace(name);
    setCreateName('');
  };

  // Dismiss the context menu on outside clicks, Escape, scroll or resize so it
  // behaves like a native desktop menu rather than sticking to the page.
  // Clicks INSIDE the menu must be ignored: the listener fires on mousedown,
  // before the item's click event, so dismissing unconditionally would unmount
  // the menu before its action ever ran.
  useEffect(() => {
    if (!contextMenu) return;
    const dismiss = (e: Event) => {
      const menu = contextMenuRef.current;
      if (
        menu &&
        e.target instanceof Node &&
        menu.contains(e.target)
      ) {
        return;
      }
      setContextMenu(null);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setContextMenu(null);
    };
    window.addEventListener('mousedown', dismiss);
    window.addEventListener('keydown', onKey, true);
    window.addEventListener('resize', dismiss);
    window.addEventListener('scroll', dismiss, true);
    return () => {
      window.removeEventListener('mousedown', dismiss);
      window.removeEventListener('keydown', onKey, true);
      window.removeEventListener('resize', dismiss);
      window.removeEventListener('scroll', dismiss, true);
    };
  }, [contextMenu]);

  // Keep the menu inside the viewport: a right-click near the edge would
  // otherwise push the menu off-screen.
  const menuPosition = useMemo(() => {
    if (!contextMenu) return { left: 0, top: 0 };
    const width = 168;
    const height = 176;
    const left = Math.min(contextMenu.x, window.innerWidth - width - 12);
    const top = Math.min(contextMenu.y, window.innerHeight - height - 12);
    return { left: Math.max(8, left), top: Math.max(8, top) };
  }, [contextMenu]);

  return (
    <div className="home-page">
      <div
        className="home-canvas"
        ref={canvasRef}
        onPointerDown={handleMarqueePointerDown}
        onContextMenu={(e) => {
          // Right-click on empty canvas offers the same create action as the
          // header button, so the page stays operable from the desktop metaphor.
          e.preventDefault();
          setContextMenu({ x: e.clientX, y: e.clientY, workspace: null });
        }}
      >
      <div className="home-page-inner">
        <header className="home-hero">
          <div className="home-hero-glow" aria-hidden="true" />
          <div className="home-hero-copy">
            <div className="home-hero-eyebrow">潜像工坊 · Latent Forge</div>
            <h1 className="home-hero-title">欢迎回来</h1>
            <p className="home-hero-subtitle">
              选择一个工作区继续，或新建一个。工作区是最高层级的数据域，
              集合、素材与训练队列都归属于某个工作区。
            </p>
          </div>
          <button
            type="button"
            className="editor-primary-pill home-create-btn"
            onClick={() => setCreateModalOpen(true)}
          >
            <MaterialIcon name="add" size={18} />
            <span>新建工作区</span>
          </button>
        </header>

        <div className="home-toolbar">
          <div className="home-search">
            <MaterialIcon name="search" size={17} style={{ color: 'rgba(255,255,255,0.55)' }} />
            <input
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="搜索工作区…"
              aria-label="搜索工作区"
            />
            {searchQuery && (
              <button
                type="button"
                className="mini-icon-btn"
                onClick={() => setSearchQuery('')}
                aria-label="清除搜索"
              >
                <MaterialIcon name="close" size={14} />
              </button>
            )}
          </div>
          <label className="home-sort-select">
            <span>排序</span>
            <select
              className="flow-select compact home-sort-control"
              value={sortMode}
              onChange={(e) => setSortMode(e.target.value as WorkspaceSortMode)}
              aria-label="工作区排序方式"
            >
              <option value="updated">最近更新</option>
              <option value="name">名称</option>
              <option value="size">素材数量</option>
            </select>
          </label>
        </div>

        <section className="home-global-links" aria-label="全局页面">
          <button
            type="button"
            className="home-global-link"
            onClick={onOpenPromptTemplates}
          >
            <MaterialIcon name="edit_note" size={18} />
            <span>提示词模板</span>
            <MaterialIcon name="chevron_right" size={16} className="home-global-link-arrow" />
          </button>
          <button
            type="button"
            className="home-global-link"
            onClick={onOpenTemplates}
          >
            <MaterialIcon name="view_agenda" size={18} />
            <span>训练模板</span>
            <MaterialIcon name="chevron_right" size={16} className="home-global-link-arrow" />
          </button>
          <button
            type="button"
            className="home-global-link"
            onClick={onOpenTraining}
          >
            <MaterialIcon name="model_training" size={18} />
            <span>训练队列</span>
            <MaterialIcon name="chevron_right" size={16} className="home-global-link-arrow" />
          </button>
          <button
            type="button"
            className="home-global-link"
            onClick={onOpenServers}
          >
            <MaterialIcon name="dns" size={18} />
            <span>服务在线</span>
            <MaterialIcon name="chevron_right" size={16} className="home-global-link-arrow" />
          </button>
        </section>

        <div className="home-section-head">
          <span className="home-section-title">工作区</span>
          <span className="home-section-count">{workspaceCards.length}</span>
        </div>

        {visibleCards.length === 0 ? (
          <div className="home-empty">
            <MaterialIcon name="dashboard" size={40} style={{ color: 'rgba(255,255,255,0.3)' }} />
            <div className="home-empty-title">没有匹配的工作区</div>
            <div className="home-empty-sub">
              {searchQuery ? '调整搜索条件，或新建一个工作区。' : '新建一个工作区开始整理素材。'}
            </div>
            <button
              type="button"
              className="pairing-btn"
              onClick={() => setCreateModalOpen(true)}
            >
              <MaterialIcon name="add" size={16} />
              <span>新建工作区</span>
            </button>
          </div>
        ) : (
          <div className="home-grid" role="list" aria-label="工作区列表">
            {visibleCards.map((workspace) => {
              return (
                <div
                  key={workspace.id}
                  className={`home-card ${workspace.pinned ? 'pinned' : ''} ${
                    selectedWorkspaceIds.includes(workspace.id) ? 'selected' : ''
                  }`}
                  role="listitem"
                  data-selectable-id={workspace.id}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    setContextMenu({ x: e.clientX, y: e.clientY, workspace });
                  }}
                >
                  <button
                    type="button"
                    className="home-card-open"
                    onClick={() => onOpenWorkspace(workspace)}
                    aria-label={`打开工作区 ${workspace.name}`}
                  >
                    <div className="home-card-cover">
                      {workspace.coverUrl ? (
                        <img src={workspace.coverUrl} alt="" loading="lazy" />
                      ) : (
                        <div className="home-card-cover-fallback">
                          <MaterialIcon name="dashboard" size={30} />
                        </div>
                      )}
                      <div className="home-card-scrim" aria-hidden="true" />
                      <div className="home-card-cover-meta">
                        <span className="home-card-count">{workspace.assetCount} 项素材</span>
                        {workspace.collectionCount > 0 && (
                          <span className="home-card-subcount">
                            {workspace.collectionCount} 个集合
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="home-card-body">
                      <div className="home-card-name" title={workspace.name}>
                        {workspace.name}
                      </div>
                      <div className="home-card-updated">
                        {workspace.assetCount > 0 || workspace.collectionCount > 0
                          ? formatUpdatedAt(workspace.updatedAt)
                          : '空工作区'}
                      </div>
                    </div>
                  </button>

                  <div className="home-card-actions">
                    <button
                      type="button"
                      className={`home-card-action ${workspace.pinned ? 'active' : ''}`}
                      title={workspace.pinned ? '取消置顶' : '置顶'}
                      aria-label={workspace.pinned ? '取消置顶' : '置顶'}
                      aria-pressed={workspace.pinned}
                      onClick={() => onTogglePin(workspace.id)}
                    >
                      <MaterialIcon name="push_pin" size={17} filled={workspace.pinned} />
                    </button>
                    <button
                      type="button"
                      className="home-card-action"
                      title="更多操作"
                      aria-label="更多操作"
                      onClick={() =>
                        setCardMenuId((prev) => (prev === workspace.id ? null : workspace.id))
                      }
                    >
                      <MaterialIcon name="more_vert" size={17} />
                    </button>
                    {cardMenuId === workspace.id && (
                      <div className="home-card-menu" role="menu">
                        <button
                          type="button"
                          className="menu-item-btn"
                          role="menuitem"
                          onClick={() => {
                            const ws = workspaces.find((w) => w.id === workspace.id);
                            setCardMenuId(null);
                            if (ws) onRenameWorkspace(ws);
                          }}
                        >
                          <MaterialIcon name="edit" size={17} />
                          <span>重命名</span>
                        </button>
                        <button
                          type="button"
                          className="menu-item-btn"
                          role="menuitem"
                          onClick={() => {
                            setCardMenuId(null);
                            onOpenWorkspace(workspace);
                          }}
                        >
                          <MaterialIcon name="open_in_new" size={17} />
                          <span>打开</span>
                        </button>
                        <button
                          type="button"
                          className="menu-item-btn danger"
                          role="menuitem"
                          onClick={() => {
                            setCardMenuId(null);
                            onDeleteWorkspace(deleteTargets(workspace.id));
                          }}
                        >
                          <MaterialIcon name="delete" size={17} />
                          <span>{deleteLabel(workspace.id)}</span>
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}

        <footer className="home-stats">
          <span>{totals.workspaceCount} 个工作区</span>
          <span className="home-stats-dot" aria-hidden="true">·</span>
          <span>{totals.collectionCount} 个集合</span>
          <span className="home-stats-dot" aria-hidden="true">·</span>
          <span>{totals.assetCount} 项素材</span>
        </footer>
      </div>

      {contextMenu && (
        <div
          ref={contextMenuRef}
          className="home-context-menu"
          role="menu"
          aria-label="工作区操作"
          style={{ left: menuPosition.left, top: menuPosition.top }}
          onContextMenu={(e) => e.preventDefault()}
        >
          {contextMenu.workspace ? (
            <>
              <button
                type="button"
                className="menu-item-btn"
                role="menuitem"
                onClick={() => {
                  const ws = contextMenu.workspace!;
                  setContextMenu(null);
                  onOpenWorkspace(ws);
                }}
              >
                <MaterialIcon name="open_in_new" size={17} />
                <span>打开</span>
              </button>
              <button
                type="button"
                className="menu-item-btn"
                role="menuitem"
                onClick={() => {
                  const ws = contextMenu.workspace!;
                  setContextMenu(null);
                  const item = workspaces.find((w) => w.id === ws.id);
                  if (item) onRenameWorkspace(item);
                }}
              >
                <MaterialIcon name="edit" size={17} />
                <span>重命名</span>
              </button>
              <button
                type="button"
                className="menu-item-btn"
                role="menuitem"
                onClick={() => {
                  onTogglePin(contextMenu.workspace!.id);
                  setContextMenu(null);
                }}
              >
                <MaterialIcon
                  name="push_pin"
                  size={17}
                  filled={contextMenu.workspace.pinned}
                />
                <span>{contextMenu.workspace.pinned ? '取消置顶' : '置顶'}</span>
              </button>
              <button
                type="button"
                className="menu-item-btn danger"
                role="menuitem"
                onClick={() => {
                  onDeleteWorkspace(deleteTargets(contextMenu.workspace!.id));
                  setContextMenu(null);
                }}
              >
                <MaterialIcon name="delete" size={17} />
                <span>{deleteLabel(contextMenu.workspace!.id)}</span>
              </button>
            </>
          ) : (
            <button
              type="button"
              className="menu-item-btn"
              role="menuitem"
              onClick={() => {
                setContextMenu(null);
                setCreateModalOpen(true);
              }}
            >
              <MaterialIcon name="add" size={17} />
              <span>新建工作区</span>
            </button>
          )}
        </div>
      )}

      {/* Box (marquee) selection overlay, same as the asset canvas. */}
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
    </div>

      {createModalOpen && (
        <div className="flow-modal-backdrop" onClick={() => setCreateModalOpen(false)}>
          <div
            className="flow-modal-card home-create-modal"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="home-create-title">新建工作区</div>
            <input
              ref={createInputRef}
              value={createName}
              placeholder="输入工作区名称"
              onChange={(e) => setCreateName(e.target.value)}
              onKeyDown={(e) => {
                if (e.nativeEvent.isComposing || e.keyCode === 229) return;
                if (e.key === 'Enter' && createName.trim()) {
                  e.preventDefault();
                  submitCreate();
                }
              }}
            />
            <div className="home-create-note">
              新工作区将作为独立数据域出现；数据集类型与集合在它内部配置。
            </div>
            <div className="home-create-actions">
              <button
                type="button"
                className="home-create-cancel"
                onClick={() => setCreateModalOpen(false)}
              >
                取消
              </button>
              <button
                type="button"
                className="editor-primary-pill"
                disabled={!createName.trim()}
                onClick={submitCreate}
              >
                创建
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};