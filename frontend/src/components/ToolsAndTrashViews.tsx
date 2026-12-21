import React, { useEffect, useMemo, useRef, useState } from 'react';
import type { CollectionItem, MediaAsset } from '../types/flow';
import { DATASET_TYPE_OPTIONS, getDatasetTypeMeta } from '../types/flow';
import { MaterialIcon } from './MaterialIcon';
import { useMarqueeSelection } from '../hooks/useMarqueeSelection';

interface ArchiveViewProps {
  trashedAssets: MediaAsset[];
  trashedCollections: CollectionItem[];
  /** Full (non-trashed included) collection list, used to attribute nested content. */
  collections?: CollectionItem[];
  /** Selection lives in App so the shared right-click menu can act on it. */
  selectedIds: string[];
  onSelectedIdsChange: (ids: string[]) => void;
  onRestoreAll: () => void;
  onEmptyTrash: () => void;
  onRestoreAssets: (ids: string[]) => void;
  onRestoreCollection: (id: string) => void;
  onRestoreSelected: (ids: { assets: string[]; collections: string[] }) => void;
  onDeleteSelected: (ids: { assets: string[]; collections: string[] }) => void;
  /** Opens the shared right-click menu; `unit` is the archived unit under the pointer. */
  onOpenContextMenu: (
    e: React.MouseEvent,
    unit: { kind: 'collection' | 'asset'; id: string; members: MediaAsset[] }
  ) => void;
  /** Right-click on empty archive space; omit to disable the empty-space menu. */
  onContextMenuEmpty?: (e: React.MouseEvent) => void;
}

// A trashed collection is archived as ONE unit: the collection tile carries all of its
// trashed content, so it must never be split into a bare collection tile plus loose
// image tiles.
interface ArchiveGroupEntry {
  kind: 'collection' | 'asset';
  id: string;
  /** Trashed assets archived together with this collection; empty for loose assets. */
  members?: MediaAsset[];
}

interface ArchiveGroup {
  key: string;
  label: string;
  entries: ArchiveGroupEntry[];
}

export const ArchiveView: React.FC<ArchiveViewProps> = ({
  trashedAssets,
  trashedCollections,
  collections = [],
  selectedIds: selectedIdList,
  onSelectedIdsChange,
  onRestoreAll,
  onEmptyTrash,
  onRestoreAssets,
  onRestoreCollection,
  onRestoreSelected,
  onDeleteSelected,
  onOpenContextMenu,
  onContextMenuEmpty,
}) => {
  const [selectedIds, setSelectedIdsState] = useState<Set<string>>(new Set());
  // Mirror App-owned selection ids into the local set the view reads from.
  useEffect(() => {
    setSelectedIdsState((prev) => {
      if (prev.size === selectedIdList.length && selectedIdList.every((id) => prev.has(id))) {
        return prev;
      }
      return new Set(selectedIdList);
    });
  }, [selectedIdList]);
  const setSelectedIds = (next: Set<string> | ((prev: Set<string>) => Set<string>)) => {
    const resolved = next instanceof Set ? next : next(selectedIds);
    setSelectedIdsState(resolved);
    onSelectedIdsChange(Array.from(resolved));
  };
  const [collapsedGroups, setCollapsedGroups] = useState<Set<string>>(() => {
    try {
      const stored = localStorage.getItem('archive-collapsed-groups');
      return stored ? new Set(JSON.parse(stored)) : new Set();
    } catch {
      return new Set();
    }
  });
  const scrollRef = useRef<HTMLDivElement>(null);
  const { marquee, onPointerDown: handleMarqueePointerDown } = useMarqueeSelection({
    containerRef: scrollRef,
    selectedIds: Array.from(selectedIds),
    onSelect: (ids) => setSelectedIds(new Set(ids)),
    ignoreSelectors: ['button', 'input', 'label', '[data-no-marquee]'],
    moveThreshold: 5,
    autoScroll: false,
    suppressClickAfterMarquee: true,
  });
  // Map every trashed asset to the trashed collection it was archived with. An asset
  // inside a trashed sub-collection resolves to that trashed ancestor, so a nested
  // archive stays under a single tile instead of leaking into the loose image group.
  const assetOwner = useMemo(() => {
    const byId = new Map<string, CollectionItem>();
    const parentOf = new Map<string, string | null>();
    for (const c of collections) parentOf.set(c.id, c.parentId ?? null);
    for (const c of trashedCollections) byId.set(c.id, c);
    const ownerOf = new Map<string, string>();
    for (const a of trashedAssets) {
      let cur = a.collectionId;
      let hops = 0;
      while (cur && hops < 32) {
        if (byId.has(cur)) {
          ownerOf.set(a.id, cur);
          break;
        }
        cur = parentOf.get(cur) ?? null;
        hops += 1;
      }
    }
    return ownerOf;
  }, [trashedAssets, trashedCollections, collections]);

  const collectionName = (id: string) =>
    trashedCollections.find((c) => c.id === id)?.name ||
    collections.find((c) => c.id === id)?.name ||
    '';

  // Restore and permanent-delete always travel as whole archived units: selecting one
  // tile selects that collection together with every asset archived inside it.
  const expandSelection = (ids: Iterable<string>) => {
    const picked = new Set(ids);
    for (const a of trashedAssets) {
      const owner = assetOwner.get(a.id);
      if (owner && picked.has(owner)) picked.add(a.id);
    }
    return picked;
  };

  // 「项内容」只数素材：集合条目数它的内容，散图条目数它自己（1 项）。集合只是容器，
  // 不单独计为一项。分组标题、底部栏与侧栏角标都只统计实际归档的素材数量。
  // `hasArchivedContent` 控制空状态与「全部恢复/删除」是否可用。
  const totalCount = trashedAssets.length;
  const hasArchivedContent = trashedAssets.length + trashedCollections.length > 0;
  const unitCount = (entry: ArchiveGroupEntry) =>
    entry.kind === 'asset' ? 1 : (entry.members?.length ?? 0);
  const groupUnitCount = (group: ArchiveGroup) =>
    group.entries.reduce((sum, entry) => sum + unitCount(entry), 0);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey)) return;
      const target = e.target as HTMLElement;
      if (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable) return;
      if (e.key.toLowerCase() === 'a') {
        e.preventDefault();
        const allIds = [
          ...trashedAssets.map((a) => a.id),
          ...trashedCollections.map((c) => c.id),
        ];
        setSelectedIds(new Set(allIds));
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [trashedAssets, trashedCollections]);

  const groups = useMemo<ArchiveGroup[]>(() => {
    const result: ArchiveGroup[] = [];
    const membersByCollection = new Map<string, MediaAsset[]>();
    for (const a of trashedAssets) {
      const owner = assetOwner.get(a.id);
      if (!owner) continue;
      const bucket = membersByCollection.get(owner);
      if (bucket) bucket.push(a);
      else membersByCollection.set(owner, [a]);
    }
    for (const meta of DATASET_TYPE_OPTIONS) {
      const entries: ArchiveGroupEntry[] = trashedCollections
        .filter((c) => (c.datasetType || 'normal') === meta.type)
        .map((c) => ({
          kind: 'collection' as const,
          id: c.id,
          members: membersByCollection.get(c.id) || [],
        }));
      if (entries.length > 0) {
        result.push({ key: meta.type, label: meta.label, entries });
      }
    }
    // Only images that never lived inside a trashed collection stay as loose tiles.
    const looseAssets = trashedAssets.filter((a) => !assetOwner.has(a.id));
    if (looseAssets.length > 0) {
      result.push({
        key: 'assets',
        label: '图像',
        entries: looseAssets.map((a) => ({ kind: 'asset' as const, id: a.id })),
      });
    }
    return result;
  }, [trashedAssets, trashedCollections, assetOwner]);

  const allIds = useMemo(
    () => [
      ...trashedCollections.map((c) => c.id),
      ...trashedAssets.map((a) => a.id),
    ],
    [trashedCollections, trashedAssets]
  );

  useEffect(() => {
    setSelectedIds((prev) => {
      if (prev.size === 0) return prev;
      const next = new Set([...prev].filter((id) => allIds.includes(id)));
      return next.size === prev.size ? prev : next;
    });
  }, [allIds]);

  // A unit is picked when the collection itself or any content archived inside it is
  // picked. Check the raw selection directly: expanding through owners would make the
  // test vacuously true because expanding a unit always contains itself.
  const pickedUnit = (entry: ArchiveGroupEntry) =>
    selectedIds.has(entry.id) ||
    (entry.members || []).some((m) => selectedIds.has(m.id));

  const groupPicked = (group: ArchiveGroup) =>
    group.entries.length > 0 && group.entries.every((entry) => pickedUnit(entry));

  const selectedCount = useMemo(() => {
    const picked = expandSelection(selectedIds);
    let count = 0;
    for (const a of trashedAssets) if (picked.has(a.id)) count += 1;
    return count;
  }, [selectedIds, trashedAssets, assetOwner]);

  const allSelected = hasArchivedContent && selectedCount === totalCount;

  const toggleAll = () => {
    setSelectedIds(allSelected ? new Set() : new Set(allIds));
  };

  const toggleGroup = (group: ArchiveGroup) => {
    const groupAllSelected = groupPicked(group);
    setSelectedIds((prev) => {
      const next = new Set(prev);
      const apply = (unitIds: Set<string>) =>
        unitIds.forEach((id) => (groupAllSelected ? next.delete(id) : next.add(id)));
      group.entries.forEach((entry) => apply(expandSelection([entry.id])));
      return next;
    });
  };

  const toggleGroupCollapse = (groupKey: string) => {
    setCollapsedGroups((prev) => {
      const next = new Set(prev);
      if (next.has(groupKey)) {
        next.delete(groupKey);
      } else {
        next.add(groupKey);
      }
      try {
        localStorage.setItem('archive-collapsed-groups', JSON.stringify([...next]));
      } catch { /* ignore */ }
      return next;
    });
  };

  const handleCanvasPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    handleMarqueePointerDown(e);
  };

  const selectedSplit = () => {
    const picked = expandSelection(selectedIds);
    return {
      assets: trashedAssets.filter((a) => picked.has(a.id)).map((a) => a.id),
      collections: trashedCollections.filter((c) => picked.has(c.id)).map((c) => c.id),
    };
  };

  const restoreSelected = () => {
    const { assets, collections } = selectedSplit();
    if (assets.length === 0 && collections.length === 0) return;
    onRestoreSelected({ assets, collections });
    setSelectedIds(new Set());
  };

  const deleteSelected = () => {
    if (!window.confirm(`永久删除归档中的 ${selectedCount} 项内容？删除后不可恢复。`)) return;
    const { assets, collections } = selectedSplit();
    if (assets.length === 0 && collections.length === 0) return;
    onDeleteSelected({ assets, collections });
    setSelectedIds(new Set());
  };

  return (
    <div
      ref={scrollRef}
      className="workspace-scroll archive-view-scroll"
      style={{ paddingBottom: 120 }}
      onPointerDown={handleCanvasPointerDown}
      onPointerDownCapture={(e) => {
        // Right-click outside any tile opens the shared menu on the archive page,
        // mirroring the workspace canvas empty-space menu.
        if (e.button !== 2) return;
        if ((e.target as HTMLElement).closest('[data-tile-root]')) return;
        if (!onContextMenuEmpty) return;
        e.preventDefault();
        e.stopPropagation();
        onContextMenuEmpty(e);
      }}
      onContextMenu={(e) => {
        // Suppress the native menu anywhere inside the archive view; tiles and the
        // empty-space handler above open the shared menu themselves.
        e.preventDefault();
      }}
    >
      {hasArchivedContent ? (
        <>
          <div className="archive-toolbar" data-no-marquee>
            <label className="archive-select-all">
              <input
                type="checkbox"
                checked={allSelected}
                onChange={toggleAll}
                aria-label="全选归档内容"
              />
              <span>{allSelected ? '取消全选' : '全选'}</span>
            </label>
            {selectedCount > 0 && (
              <span className="archive-selection-count">已选 {selectedCount} 项</span>
            )}
          </div>
          {groups.map((group) => (
            <section key={group.key} className="archive-group">
              <div className="section-header-row">
                <button
                  type="button"
                  className="archive-group-toggle"
                  onClick={() => toggleGroupCollapse(group.key)}
                  aria-expanded={!collapsedGroups.has(group.key)}
                >
                  <MaterialIcon name={collapsedGroups.has(group.key) ? 'chevron_right' : 'expand_more'} size={18} />
                  {group.label}（{groupUnitCount(group)} 项内容）
                </button>
                <div className="section-divider-line" />
                {!collapsedGroups.has(group.key) && (
                  <label className="archive-group-select-all" data-no-marquee>
                  <input
                    type="checkbox"
                    checked={groupPicked(group)}
                    onChange={() => toggleGroup(group)}
                    aria-label={`全选${group.label}`}
                  />
                  <span>全选</span>
                </label>
                )}
              </div>
              {!collapsedGroups.has(group.key) && (
              <div className="fluid-grid">
                {group.entries.map((entry) => {
                  const collection =
                    entry.kind === 'collection'
                      ? trashedCollections.find((c) => c.id === entry.id) || null
                      : null;
                  const asset =
                    entry.kind === 'asset'
                      ? trashedAssets.find((a) => a.id === entry.id) || null
                      : null;
                  if (!collection && !asset) return null;
                  const isSelected = pickedUnit(entry);
                  const members = entry.members || [];
                  const memberCount = members.length;
                  // Cover: a 2x2 collage of the archived content reads as "a stack of
                  // images"; a single member uses that image; empty collections get a
                  // folder placeholder. Mirrors the workspace collection tile look.
                  const coverMembers = members.slice(0, 4);
                  const hasCover = coverMembers.length > 0;
                  const singleCover = coverMembers.length === 1;
                  return (
                    <div
                      key={entry.id}
                      className={`flow-tile-container ${collection ? 'collection-tile-wrap' : ''} ${isSelected ? 'selected' : ''}`}
                      style={{ width: 180, height: 240 }}
                      data-tile-root
                      data-selectable-id={entry.id}
                      onPointerDown={(e) => {
                        // Right-click never changes the selection: it either opens the menu
                        // on the unit under the pointer or keeps the current selection.
                        if (e.button === 2) {
                          e.preventDefault();
                          e.stopPropagation();
                          onOpenContextMenu(e, {
                            kind: entry.kind,
                            id: entry.id,
                            members: members,
                          });
                          return;
                        }
                        const unit = expandSelection([entry.id]);
                        if (e.shiftKey || e.metaKey || e.ctrlKey) {
                          const alreadyPicked = pickedUnit(entry);
                          setSelectedIds((prev: Set<string>) => {
                            const next = new Set(prev);
                            unit.forEach((id) =>
                              alreadyPicked ? next.delete(id) : next.add(id)
                            );
                            return next;
                          });
                          return;
                        }
                        setSelectedIds(pickedUnit(entry) ? new Set() : unit);
                      }}
                      onClick={(e) => {
                        e.stopPropagation();
                      }}
                    >
                      {collection && <div className="collection-stack-layer" />}
                      {collection && <div className="collection-stack-layer layer-2" />}
                      <div className="tile-inner">
                        {collection ? (
                          hasCover ? (
                            singleCover ? (
                              <img
                                className="tile-img"
                                src={coverMembers[0].thumbnailUrl}
                                alt={collection.name}
                                draggable={false}
                              />
                            ) : (
                              <div className="archive-cover-collage" aria-hidden="true">
                                {coverMembers.map((m, i) => (
                                  <img
                                    key={m.id}
                                    className={`archive-collage-cell cell-${i}`}
                                    src={m.thumbnailUrl}
                                    alt=""
                                    draggable={false}
                                  />
                                ))}
                              </div>
                            )
                          ) : (
                            <div className="archive-cover-empty">
                              <MaterialIcon name="folder" size={44} />
                            </div>
                          )
                        ) : (
                          <img
                            className="tile-img"
                            src={asset!.thumbnailUrl}
                            alt={asset!.title}
                            draggable={false}
                          />
                        )}
                        <div className="tile-scrim" />

                        {collection && (
                          <div className="collection-top-badges">
                            <span
                              className={`collection-type-badge type-${collection.datasetType || 'normal'}`}
                            >
                              {getDatasetTypeMeta(collection.datasetType).shortLabel}
                            </span>
                            {memberCount > 0 && (
                              <span
                                className="collection-count-badge"
                                title={`该集合连同归档内的 ${memberCount} 项内容一起归档`}
                              >
                                <MaterialIcon name="photo_library" size={13} />
                                <span>{memberCount}</span>
                              </span>
                            )}
                          </div>
                        )}

                        <div className="tile-hover-top">
                          <div className="tile-pill-group">
                            <button
                              type="button"
                              className="tile-overlay-btn"
                              title={
                                collection
                                  ? `恢复集合及归档内的 ${memberCount} 项内容`
                                  : '恢复此项目'
                              }
                              onClick={(e) => {
                                e.stopPropagation();
                                if (collection) {
                                  onRestoreCollection(collection.id);
                                } else {
                                  onRestoreAssets([asset!.id]);
                                }
                              }}
                            >
                              <MaterialIcon name="unarchive" size={16} />
                            </button>
                          </div>
                        </div>

                        <div className="tile-bottom-bar">
                          <span className="collection-title-text" title={collection ? collection.name : asset!.title}>
                            {collection ? collection.name : asset!.title}
                          </span>
                        </div>

                        {isSelected && (
                          <div className="archive-tile-check">
                            <MaterialIcon name="check_circle" size={18} />
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
              )}
            </section>
          ))}
        </>
      ) : (
        <div
          style={{
            height: 'calc(100vh - 240px)',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            gap: 10,
            color: 'rgba(255,255,255,0.52)',
          }}
        >
          <MaterialIcon name="archive" size={40} />
          <span style={{ fontSize: 15 }}>归档为空</span>
        </div>
      )}

      {/* Marquee Box Selection Overlay */}
      {marquee.active && (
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

      {/* Floating Archive Capsule */}
      <div className="archive-bottom-bar">
        <div
          className="base-prompt-box"
          style={{
            width: 'auto',
            maxWidth: 'none',
            padding: '8px 16px',
            flexDirection: 'row',
            alignItems: 'center',
            gap: 14,
          }}
        >
          <span style={{ fontSize: 13, color: 'rgba(255,255,255,0.78)' }}>
            归档中有 {totalCount} 项内容
            {selectedCount > 0 ? `，已选 ${selectedCount} 项` : ''}
          </span>
          <div className="filter-divider" />
          {selectedCount > 0 ? (
            <>
              <button
                type="button"
                style={{ fontSize: 13, fontWeight: 500 }}
                onClick={restoreSelected}
              >
                恢复选中
              </button>
              <button
                type="button"
                style={{ fontSize: 13, fontWeight: 500, color: 'var(--foreground-danger)' }}
                onClick={deleteSelected}
              >
                删除选中
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                disabled={!hasArchivedContent}
                style={{
                  fontSize: 13,
                  fontWeight: 500,
                  opacity: hasArchivedContent ? 1 : 0.4,
                }}
                onClick={onRestoreAll}
              >
                全部恢复
              </button>
              <button
                type="button"
                disabled={!hasArchivedContent}
                style={{
                  fontSize: 13,
                  fontWeight: 500,
                  color: 'var(--foreground-danger)',
                  opacity: hasArchivedContent ? 1 : 0.4,
                }}
                onClick={onEmptyTrash}
              >
                全部删除
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
