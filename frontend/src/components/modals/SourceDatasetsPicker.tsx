import React, { useEffect, useMemo, useState } from 'react';
import { getDatasetTypeMeta, type CollectionItem, type DatasetType } from '../../types/flow';
import { MaterialIcon } from '../MaterialIcon';

/* =========================================================
   0. Shared Dynamic Source Datasets Picker (Merge T2I / I2I)
   ========================================================= */
interface SourceDatasetsPickerProps {
  targetType: DatasetType;
  excludeCollectionId?: string | null;
  allCollections: CollectionItem[];
  selectedIds: string[];
  onChange: (nextIds: string[]) => void;
  getCollectionAssetCount: (id: string) => number;
}

function getAllowedSourceTypes(targetType: DatasetType): Set<DatasetType> {
  if (targetType === 'annotation') return new Set<DatasetType>();
  if (targetType === 'i2i') return new Set<DatasetType>(['i2i']);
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

  const allowed = useMemo(() => getAllowedSourceTypes(targetType), [targetType]);
  const colById = useMemo(() => new Map(allCollections.map((c) => [c.id, c])), [allCollections]);

  const candidates = useMemo(() => {
    return allCollections.filter((c) => {
      if (c.trashed) return false;
      if (excludeCollectionId && c.id === excludeCollectionId) return false;
      if (!allowed.has((c.datasetType || 'normal') as DatasetType)) return false;
      if (wouldCreateSourceCycle(allCollections, excludeCollectionId, c.id)) return false;
      return true;
    });
  }, [allCollections, allowed, excludeCollectionId]);

  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds]);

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
          已关联 {selectedIds.length} 个子数据集（{targetType === 'i2i' ? '仅兼容 I2I 训练集' : '兼容普通集合 / T2I 训练集'}）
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
            const isSubMerged = (c.sourceCollectionIds?.length ?? 0) > 0;
            return (
              <label key={c.id} className={`merge-source-row ${checked ? 'checked' : ''}`}>
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={() => toggle(c.id)}
                />
                <span className="merge-source-name" title={c.name}>
                  {c.name}
                </span>
                <span className={`sidebar-dataset-badge type-${c.datasetType || 'normal'}`}>
                  {meta.shortLabel}
                </span>
                {isSubMerged && (
                  <span className="collection-merged-mini" title="嵌套合并数据集">
                    <MaterialIcon name="link" size={11} />
                  </span>
                )}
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
