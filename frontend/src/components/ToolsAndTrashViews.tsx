import React, { useEffect, useMemo, useRef, useState } from 'react';
import type { CollectionItem, MediaAsset } from '../types/flow';
import { DATASET_TYPE_OPTIONS, getDatasetTypeMeta } from '../types/flow';
import { MaterialIcon } from './MaterialIcon';
import { useMarqueeSelection } from '../hooks/useMarqueeSelection';

interface ArchiveViewProps {
  trashedAssets: MediaAsset[];
  trashedCollections: CollectionItem[];
  onRestoreAll: () => void;
  onEmptyTrash: () => void;
  onRestoreAssets: (ids: string[]) => void;
  onRestoreCollection: (id: string) => void;
  onRestoreSelected: (ids: { assets: string[]; collections: string[] }) => void;
  onDeleteSelected: (ids: { assets: string[]; collections: string[] }) => void;
}

interface ArchiveGroupEntry {
  kind: 'collection' | 'asset';
  id: string;
}

interface ArchiveGroup {
  key: string;
  label: string;
  entries: ArchiveGroupEntry[];
}

export const ArchiveView: React.FC<ArchiveViewProps> = ({
  trashedAssets,
  trashedCollections,
  onRestoreAll,
  onEmptyTrash,
  onRestoreAssets,
  onRestoreCollection,
  onRestoreSelected,
  onDeleteSelected,
}) => {
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [collapsedGroups, setCollapsedGroups] = useState<Set<string>>(() => {
    try {
      const stored = localStorage.getItem('archive-collapsed-groups');
      return stored ? new Set(JSON.parse(stored)) : new Set();
    } catch {
      return new Set();
    }
  });
  const scrollRef = useRef<HTMLDivElement>(null);
  const { marquee, onPointerDown: handleMarqueePointerDown, suppressNextClickRef } =
    useMarqueeSelection({
      containerRef: scrollRef,
      selectedIds: Array.from(selectedIds),
      onSelect: (ids) => setSelectedIds(new Set(ids)),
      ignoreSelectors: ['button', 'input', 'label', '[data-no-marquee]'],
      moveThreshold: 5,
      autoScroll: false,
      suppressClickAfterMarquee: true,
    });
  const totalCount = trashedAssets.length + trashedCollections.length;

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
    for (const meta of DATASET_TYPE_OPTIONS) {
      const entries = trashedCollections
        .filter((c) => (c.datasetType || 'normal') === meta.type)
        .map((c) => ({ kind: 'collection' as const, id: c.id }));
      if (entries.length > 0) {
        result.push({ key: meta.type, label: meta.label, entries });
      }
    }
    if (trashedAssets.length > 0) {
      result.push({
        key: 'assets',
        label: '图像',
        entries: trashedAssets.map((a) => ({ kind: 'asset' as const, id: a.id })),
      });
    }
    return result;
  }, [trashedAssets, trashedCollections]);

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

  const selectedCount = selectedIds.size;
  const allSelected = totalCount > 0 && selectedCount === totalCount;

  const toggleAll = () => {
    setSelectedIds(allSelected ? new Set() : new Set(allIds));
  };

  const toggleOne = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  const toggleGroup = (group: ArchiveGroup) => {
    const groupIds = group.entries.map((entry) => entry.id);
    const groupAllSelected = groupIds.length > 0 && groupIds.every((id) => selectedIds.has(id));
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (groupAllSelected) {
        groupIds.forEach((id) => next.delete(id));
      } else {
        groupIds.forEach((id) => next.add(id));
      }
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

  const selectedSplit = () => ({
    assets: trashedAssets.filter((a) => selectedIds.has(a.id)).map((a) => a.id),
    collections: trashedCollections.filter((c) => selectedIds.has(c.id)).map((c) => c.id),
  });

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
    >
      {totalCount === 0 ? (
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
      ) : (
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
                  {group.label}（{group.entries.length}）
                </button>
                <div className="section-divider-line" />
                {!collapsedGroups.has(group.key) && (
                  <label className="archive-group-select-all" data-no-marquee>
                  <input
                    type="checkbox"
                    checked={
                      group.entries.length > 0 &&
                      group.entries.every((entry) => selectedIds.has(entry.id))
                    }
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
                  const isSelected = selectedIds.has(entry.id);
                  return (
                    <div
                      key={entry.id}
                      className={`flow-tile-container ${isSelected ? 'selected' : ''}`}
                      style={{ width: 180, height: 240 }}
                      data-tile-root
                      data-selectable-id={entry.id}
                      onClick={() => {
                        if (suppressNextClickRef.current) return;
                        toggleOne(entry.id);
                      }}
                    >
                      <div className="tile-inner">
                        {collection ? (
                          <div
                            style={{
                              width: '100%',
                              height: '100%',
                              background: 'var(--collection-stack-empty-fill)',
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'center',
                              color: 'rgba(255,255,255,0.35)',
                            }}
                          >
                            <MaterialIcon name="folder" size={44} />
                          </div>
                        ) : (
                          <img className="tile-img" src={asset!.thumbnailUrl} alt={asset!.title} />
                        )}
                        <div className="tile-scrim" />
                        <div className="tile-hover-top" style={{ opacity: 1, pointerEvents: 'auto' }}>
                          <div className="tile-pill-group">
                            <button
                              type="button"
                              className="tile-overlay-btn"
                              title={collection ? '恢复此集合及内容' : '恢复此项目'}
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
                          {collection && (
                            <span
                              className={`archive-type-badge type-${collection.datasetType || 'normal'}`}
                            >
                              {getDatasetTypeMeta(collection.datasetType).shortLabel}
                            </span>
                          )}
                          <span className="tile-title-btn">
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
                disabled={totalCount === 0}
                style={{
                  fontSize: 13,
                  fontWeight: 500,
                  opacity: totalCount === 0 ? 0.4 : 1,
                }}
                onClick={onRestoreAll}
              >
                全部恢复
              </button>
              <button
                type="button"
                disabled={totalCount === 0}
                style={{
                  fontSize: 13,
                  fontWeight: 500,
                  color: 'var(--foreground-danger)',
                  opacity: totalCount === 0 ? 0.4 : 1,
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
