import React, { useEffect, useMemo, useState } from 'react';
import { getDatasetTypeMeta, type CollectionItem, type DatasetType } from '../../types/flow';
import { CascadeMenu, type CascadeMenuItem } from '../CascadeMenu';
import { MaterialIcon } from '../MaterialIcon';

/* =========================================================
   0. Shared Dynamic Source Datasets Picker (Merge T2I / I2I)
   ========================================================= */
interface SourceDatasetsPickerProps {
  targetType: DatasetType;
  i2iSourceMode?: 'auto' | 'normal' | 'i2i';
  excludeCollectionId?: string | null;
  allCollections: CollectionItem[];
  selectedIds: string[];
  onChange: (nextIds: string[]) => void;
  getCollectionAssetCount: (id: string) => number;
}

function getAllowedSourceTypes(
  targetType: DatasetType,
  i2iMode: 'normal' | 'i2i' | null
): Set<DatasetType> {
  if (targetType === 'annotation') return new Set<DatasetType>();
  if (targetType === 'i2i') return new Set<DatasetType>([i2iMode === 'i2i' ? 'i2i' : 'normal']);
  if (targetType === 't2i') return new Set<DatasetType>(['normal', 't2i']);
  if (targetType === 'i2i_val') return new Set<DatasetType>(['normal', 'i2i_val']);
  return new Set<DatasetType>();
}

function wouldCreateSourceCycle(
  allCollections: CollectionItem[],
  mergedId: string | null | undefined,
  candidateId: string
): boolean {
  if (!mergedId) return false;
  if (candidateId === mergedId) return true;
  const byId = new Map(allCollections.map((c) => [c.id, c]));
  const stack = [candidateId];
  const seen = new Set<string>();
  while (stack.length > 0) {
    const cur = stack.pop()!;
    if (cur === mergedId) return true;
    if (seen.has(cur)) continue;
    seen.add(cur);
    const col = byId.get(cur);
    for (const srcId of col?.sourceCollectionIds || []) {
      if (!seen.has(srcId)) stack.push(srcId);
    }
  }
  return false;
}

const SourceDatasetsPicker: React.FC<SourceDatasetsPickerProps> = ({
  targetType,
  i2iSourceMode = 'auto',
  excludeCollectionId,
  allCollections,
  selectedIds,
  onChange,
  getCollectionAssetCount,
}) => {
  const [query, setQuery] = useState('');
  const [onlySelected, setOnlySelected] = useState(false);
  const [hideEmpty, setHideEmpty] = useState(false);
  const [typeFilter, setTypeFilter] = useState<'all' | DatasetType>('all');

  useEffect(() => {
    setQuery('');
    setOnlySelected(false);
    setHideEmpty(false);
    setTypeFilter('all');
  }, [targetType]);

  const colById = useMemo(() => new Map(allCollections.map((c) => [c.id, c])), [allCollections]);
  const effectiveI2iMode = useMemo<'normal' | 'i2i' | null>(() => {
    if (targetType !== 'i2i') return null;
    if (i2iSourceMode === 'normal' || i2iSourceMode === 'i2i') return i2iSourceMode;
    const selectedTypes = selectedIds
      .map((id) => colById.get(id)?.datasetType)
      .filter(Boolean);
    if (selectedTypes.includes('i2i')) return 'i2i';
    return 'normal';
  }, [targetType, i2iSourceMode, selectedIds, colById]);
  const allowed = useMemo(
    () => getAllowedSourceTypes(targetType, effectiveI2iMode),
    [targetType, effectiveI2iMode]
  );
  const maxSelectable =
    targetType === 'i2i' && effectiveI2iMode === 'normal' ? 2 : undefined;

  const candidates = useMemo(() => {
    return allCollections.filter((c) => {
      if (c.trashed) return false;
      if (excludeCollectionId && c.id === excludeCollectionId) return false;
      if (!allowed.has((c.datasetType || 'normal') as DatasetType)) return false;
      const srcIds = c.sourceCollectionIds || [];
      if (srcIds.length > 0) {
        const allowOrdinaryI2i =
          targetType === 'i2i' && effectiveI2iMode === 'i2i' && c.datasetType === 'i2i';
        if (!allowOrdinaryI2i) return false;
        if (srcIds.some((id) => colById.get(id)?.datasetType === 'i2i')) return false;
      }
      if (wouldCreateSourceCycle(allCollections, excludeCollectionId, c.id)) return false;
      return true;
    });
  }, [allCollections, allowed, colById, effectiveI2iMode, excludeCollectionId, targetType]);

  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds]);

  const treeItems = useMemo<CascadeMenuItem[]>(() => {
    const candidateIds = new Set(candidates.map((c) => c.id));
    const byParent = new Map<string | null, CollectionItem[]>();
    for (const c of allCollections) {
      if (c.trashed) continue;
      const key = c.parentId ?? null;
      const list = byParent.get(key) || [];
      list.push(c);
      byParent.set(key, list);
    }
    const build = (parentId: string | null): CascadeMenuItem[] => {
      const out: CascadeMenuItem[] = [];
      for (const c of byParent.get(parentId) || []) {
        const children = build(c.id);
        if (!candidateIds.has(c.id) && children.length === 0) continue;
        out.push({
          id: c.id,
          label: c.name,
          children: children.length > 0 ? children : undefined,
        });
      }
      return out;
    };
    return build(null);
  }, [allCollections, candidates]);

  const filteredCandidates = useMemo(() => {
    const q = query.trim().toLowerCase();
    return candidates.filter((c) => {
      const cType = (c.datasetType || 'normal') as DatasetType;
      if (onlySelected && !selectedSet.has(c.id)) return false;
      if (typeFilter !== 'all' && cType !== typeFilter) return false;
      if (hideEmpty && getCollectionAssetCount(c.id) === 0) return false;
      if (!q) return true;
      const hay = `${c.name} ${c.triggerWord || ''}`.toLowerCase();
      return hay.includes(q);
    });
  }, [candidates, getCollectionAssetCount, hideEmpty, onlySelected, query, selectedSet, typeFilter]);

  const allFilteredSelected =
    filteredCandidates.length > 0 && filteredCandidates.every((c) => selectedSet.has(c.id));

  const toggle = (id: string) => {
    if (selectedSet.has(id)) {
      onChange(selectedIds.filter((x) => x !== id));
    } else {
      if (maxSelectable && selectedIds.length >= maxSelectable) return;
      onChange([...selectedIds, id]);
    }
  };

  const toggleAllFiltered = () => {
    if (filteredCandidates.length === 0) return;
    if (allFilteredSelected) {
      const drop = new Set(filteredCandidates.map((c) => c.id));
      onChange(selectedIds.filter((id) => !drop.has(id)));
    } else {
      const next = [...selectedIds];
      const present = new Set(selectedIds);
      for (const c of filteredCandidates) {
        if (maxSelectable && next.length >= maxSelectable) break;
        if (!present.has(c.id)) {
          present.add(c.id);
          next.push(c.id);
        }
      }
      onChange(next);
    }
  };

  const move = (idx: number, dir: -1 | 1) => {
    const target = idx + dir;
    if (target < 0 || target >= selectedIds.length) return;
    const next = [...selectedIds];
    [next[idx], next[target]] = [next[target], next[idx]];
    onChange(next);
  };

  if (targetType === 'i2i' && effectiveI2iMode === 'normal') {
    const startId = selectedIds[0] || '';
    const endId = selectedIds[1] || '';
    const setSlot = (slot: 'start' | 'end', value: string) => {
      let nextStart = startId;
      let nextEnd = endId;
      if (slot === 'start') {
        if (value && value === endId) nextEnd = '';
        nextStart = value;
      } else {
        if (value && value === startId) nextStart = '';
        nextEnd = value;
      }
      onChange([nextStart, nextEnd].filter(Boolean));
    };
    const slots = [
      {
        key: 'start' as const,
        label: 'Start 原图池',
        desc: '选择一个普通集合作为 Start 来源',
        value: startId,
        color: '#a8c7fa',
      },
      {
        key: 'end' as const,
        label: 'End 目标池',
        desc: '选择一个普通集合作为 End 来源',
        value: endId,
        color: '#34d399',
      },
    ];
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.72)' }}>
          I2I 数据集固定关联两个普通数据集：Start 原图池与 End 目标池
        </div>
        {slots.map((slot) => (
          <div
            key={slot.key}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 10,
              padding: '10px 12px',
              borderRadius: 12,
              background: 'rgba(255,255,255,0.04)',
              border: '1px solid rgba(255,255,255,0.08)',
            }}
          >
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 12.5, fontWeight: 600, color: slot.color }}>
                {slot.label}
              </div>
              <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.45)', marginTop: 2 }}>
                {slot.desc}
              </div>
            </div>
            {slot.value && (
              <button
                type="button"
                className="merge-chip-btn"
                title={`清空 ${slot.label}`}
                aria-label={`清空 ${slot.label}`}
                onClick={() => setSlot(slot.key, '')}
              >
                <MaterialIcon name="close" size={12} />
              </button>
            )}
            <CascadeMenu
              value={slot.value}
              onChange={(val) => setSlot(slot.key, val)}
              items={treeItems}
              placeholder="选择普通集合…"
              ariaLabel={slot.label}
              className="pairing-source-select"
              style={{ minWidth: 220, maxWidth: 280 }}
            />
          </div>
        ))}
        {candidates.length === 0 && (
          <div style={{ padding: '10px 12px', fontSize: 12, color: 'rgba(255,255,255,0.46)', textAlign: 'center' }}>
            暂无兼容的普通集合，请先在库中创建普通集合。
          </div>
        )}
      </div>
    );
  }

  if (allowed.size === 0) {
    return (
      <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.48)' }}>
        将集合类型设为 <strong>T2I 训练集</strong> 或 <strong>I2I 训练集</strong> 后，可动态关联多个子数据集。
      </div>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
        <span style={{ fontSize: 12, color: 'rgba(255,255,255,0.72)' }}>
          已关联 {selectedIds.length} 个子数据集（{targetType === 'i2i'
            ? effectiveI2iMode === 'i2i'
              ? '仅兼容未合并的普通 I2I 训练集'
              : '需选择两个普通数据集：第 1 个为 Start 原图池，第 2 个为 End 目标池'
            : '兼容普通集合 / 非合并 T2I 训练集'}）
        </span>
        {selectedIds.length > 0 && (
          <button
            type="button"
            style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.58)', padding: '2px 6px' }}
            onClick={() => onChange([])}
          >
            清空关联
          </button>
        )}
      </div>

      {selectedIds.length > 0 && (
        <div className="merge-selected-order">
          {selectedIds.map((sid, idx) => {
            const col = colById.get(sid);
            const isTrashed = !col || col.trashed;
            return (
              <div key={sid} className={`merge-selected-chip ${isTrashed ? 'trashed' : ''}`}>
                <span className="merge-order-num">{idx + 1}</span>
                <span className="merge-chip-name" title={col?.name || sid}>
                  {col?.name || sid}
                  {isTrashed ? '（归档）' : ''}
                </span>
                {!isTrashed && (
                  <span className="merge-chip-count">{getCollectionAssetCount(sid)}</span>
                )}
                <button
                  type="button"
                  className="merge-chip-btn"
                  disabled={idx === 0}
                  title="上移优先级"
                  onClick={() => move(idx, -1)}
                >
                  <MaterialIcon name="arrow_upward" size={12} />
                </button>
                <button
                  type="button"
                  className="merge-chip-btn"
                  disabled={idx === selectedIds.length - 1}
                  title="下移优先级"
                  onClick={() => move(idx, 1)}
                >
                  <MaterialIcon name="arrow_downward" size={12} />
                </button>
                <button
                  type="button"
                  className="merge-chip-btn"
                  title="移除关联"
                  onClick={() => toggle(sid)}
                >
                  <MaterialIcon name="close" size={12} />
                </button>
              </div>
            );
          })}
        </div>
      )}

      {/* Filter bar */}
      <div className="merge-filter-bar">
        <div className="merge-search-wrap">
          <MaterialIcon name="search" size={15} style={{ color: 'rgba(255,255,255,0.5)', flexShrink: 0 }} />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="过滤数据集名称或触发词…"
            aria-label="过滤子数据集"
          />
          {query && (
            <button
              type="button"
              className="merge-chip-btn"
              onClick={() => setQuery('')}
              aria-label="清除过滤"
            >
              <MaterialIcon name="close" size={13} />
            </button>
          )}
        </div>
        <div className="merge-filter-chips">
          <button
            type="button"
            className={`merge-filter-chip ${!onlySelected ? 'active' : ''}`}
            onClick={() => setOnlySelected(false)}
          >
            全部 ({candidates.length})
          </button>
          <button
            type="button"
            className={`merge-filter-chip ${onlySelected ? 'active' : ''}`}
            onClick={() => setOnlySelected(true)}
          >
            已选 ({candidates.filter((c) => selectedSet.has(c.id)).length})
          </button>
          {allowed.size > 1 &&
            Array.from(allowed).map((t) => (
              <button
                key={t}
                type="button"
                className={`merge-filter-chip ${typeFilter === t ? 'active' : ''}`}
                onClick={() => setTypeFilter((prev) => (prev === t ? 'all' : t))}
              >
                {getDatasetTypeMeta(t).shortLabel}
              </button>
            ))}
          <button
            type="button"
            className={`merge-filter-chip ${hideEmpty ? 'active' : ''}`}
            onClick={() => setHideEmpty((v) => !v)}
          >
            隐藏空集
          </button>
          {filteredCandidates.length > 0 && (
            <button
              type="button"
              className="merge-filter-action"
              onClick={toggleAllFiltered}
            >
              {allFilteredSelected
                ? `取消当前 (${filteredCandidates.length})`
                : `全选当前 (${filteredCandidates.length})`}
            </button>
          )}
        </div>
      </div>

      <div className="merge-source-list" role="listbox" aria-label="可选子数据集">
        {filteredCandidates.length === 0 ? (
          <div style={{ padding: '14px 12px', fontSize: 12, color: 'rgba(255,255,255,0.46)', textAlign: 'center' }}>
            {candidates.length === 0 ? '暂无兼容的可关联子数据集' : '没有匹配过滤条件的子数据集'}
          </div>
        ) : (
          filteredCandidates.map((c) => {
            const checked = selectedSet.has(c.id);
            const count = getCollectionAssetCount(c.id);
            const meta = getDatasetTypeMeta(c.datasetType);
            return (
              <label key={c.id} className={`merge-source-row ${checked ? 'checked' : ''}`}>
                <input
                  type="checkbox"
                  checked={checked}
                  disabled={
                    !checked &&
                    Boolean(maxSelectable) &&
                    selectedIds.length >= (maxSelectable || 0)
                  }
                  onChange={() => toggle(c.id)}
                />
                <span className="merge-source-name" title={c.name}>
                  {c.name}
                </span>
                <span className={`sidebar-dataset-badge type-${c.datasetType || 'normal'}`}>
                  {meta.shortLabel}
                </span>
                <span className="merge-source-count">
                  {c.datasetType === 'i2i' ? `${count} 对` : `${count} 项`}
                </span>
              </label>
            );
          })
        )}
      </div>
    </div>
  );
};

export default SourceDatasetsPicker;
