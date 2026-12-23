import React, { useEffect, useMemo, useRef, useState } from 'react';
import { getDatasetTypeMeta, type CollectionItem } from '../types/flow';
import { MaterialIcon } from './MaterialIcon';
import { LazyImage } from './LazyImage';

interface RenameModalProps {
  open: boolean;
  label: string;
  initialValue: string;
  placeholder?: string;
  confirmLabel?: string;
  onClose: () => void;
  onConfirm: (val: string) => void;
}

export const RenameModal: React.FC<RenameModalProps> = ({
  open,
  label,
  initialValue,
  placeholder,
  confirmLabel = '确定',
  onClose,
  onConfirm,
}) => {
  const [val, setVal] = useState(initialValue);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setVal(initialValue);
    if (!open) return;
    const rafId = window.requestAnimationFrame(() => {
      inputRef.current?.focus();
      inputRef.current?.select();
    });
    return () => window.cancelAnimationFrame(rafId);
  }, [initialValue, open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      onClose();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="flow-modal-backdrop" onClick={onClose}>
      <div
        className="flow-modal-card"
        style={{ width: 380, padding: 20, gap: 14 }}
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
          {label}
        </div>
        <input
          ref={inputRef}
          autoFocus
          value={val}
          placeholder={placeholder}
          onChange={(e) => setVal(e.target.value)}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing || e.keyCode === 229) return;
            if (e.key === 'Enter' && val.trim()) {
              e.preventDefault();
              onConfirm(val.trim());
              onClose();
            } else if (e.key === 'Escape') {
              e.preventDefault();
              e.stopPropagation();
              onClose();
            }
          }}
          style={{
            height: 40,
            padding: '0 12px',
            borderRadius: 12,
            border: '1px solid rgba(255,255,255,0.2)',
            background: '#131314',
            color: '#fff',
            fontSize: 14,
            outline: 'none',
          }}
        />
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" style={{ padding: '0 14px', height: 34 }} onClick={onClose}>
            取消
          </button>
          <button
            type="button"
            className="editor-primary-pill"
            disabled={!val.trim()}
            onClick={() => {
              if (val.trim()) onConfirm(val.trim());
              onClose();
            }}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
};

interface CollectionTransferModalProps {
  open: boolean;
  direction: 'push' | 'pull';
  title: string;
  subtitle?: string;
  collections: CollectionItem[];
  excludeCollectionId?: string | null;
  allowRootLibrary?: boolean;
  defaultMode?: 'copy' | 'move';
  getCollectionAssetCount: (id: string) => number;
  getCollectionCoverUrl: (id: string) => string | undefined;
  onClose: () => void;
  onConfirm: (chosenCollectionId: string | null, mode: 'copy' | 'move') => void | Promise<void>;
  onCreateAndConfirm?: (newCollectionName: string, mode: 'copy' | 'move') => void | Promise<void>;
}

const ROOT_SENTINEL = '__root__';

export const CollectionTransferModal: React.FC<CollectionTransferModalProps> = ({
  open,
  direction,
  title,
  subtitle,
  collections,
  excludeCollectionId,
  allowRootLibrary = false,
  defaultMode = 'copy',
  getCollectionAssetCount,
  getCollectionCoverUrl,
  onClose,
  onConfirm,
  onCreateAndConfirm,
}) => {
  const [query, setQuery] = useState('');
  const [mode, setMode] = useState<'copy' | 'move'>(defaultMode);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [newColName, setNewColName] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const candidates = useMemo(() => {
    const q = query.trim().toLowerCase();
    return collections.filter((c) => {
      if (c.trashed) return false;
      if (excludeCollectionId && c.id === excludeCollectionId) return false;
      if (direction === 'push' && (c.sourceCollectionIds?.length ?? 0) > 0) return false;
      if (direction === 'push' && c.datasetType === 'i2i') return false;
      if (direction === 'pull' && getCollectionAssetCount(c.id) === 0) return false;
      if (!q) return true;
      const hay = `${c.name} ${c.triggerWord || ''}`.toLowerCase();
      return hay.includes(q);
    });
  }, [collections, excludeCollectionId, direction, getCollectionAssetCount, query]);

  useEffect(() => {
    if (!open) return;
    setQuery('');
    setMode(defaultMode);
    setNewColName('');
    setSubmitting(false);
    setSelectedKey(null);
  }, [open, defaultMode]);

  useEffect(() => {
    if (!open) return;
    if (selectedKey === ROOT_SENTINEL && allowRootLibrary) return;
    if (selectedKey && candidates.some((c) => c.id === selectedKey)) return;
    if (candidates.length > 0) {
      setSelectedKey(candidates[0].id);
    } else if (allowRootLibrary) {
      setSelectedKey(ROOT_SENTINEL);
    } else {
      setSelectedKey(null);
    }
  }, [open, candidates, selectedKey, allowRootLibrary]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      onClose();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [open, onClose]);

  if (!open) return null;

  const submitSelection = async (chosenKey: string | null = selectedKey) => {
    if (!chosenKey || submitting) return;
    setSubmitting(true);
    try {
      await onConfirm(chosenKey === ROOT_SENTINEL ? null : chosenKey, mode);
      onClose();
    } finally {
      setSubmitting(false);
    }
  };

  const submitNewCollection = async () => {
    const trimmed = newColName.trim();
    if (!trimmed || !onCreateAndConfirm || submitting) return;
    setSubmitting(true);
    try {
      await onCreateAndConfirm(trimmed, mode);
      onClose();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flow-modal-backdrop" onClick={onClose}>
      <div
        className="flow-modal-card"
        style={{ width: 520, maxWidth: 'calc(100vw - 24px)', padding: 20, gap: 14 }}
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 10 }}>
          <div>
            <div style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
              {title}
            </div>
            {subtitle && (
              <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.58)', marginTop: 4 }}>
                {subtitle}
              </div>
            )}
          </div>
          <button type="button" className="mini-icon-btn" onClick={onClose} aria-label="关闭">
            <MaterialIcon name="close" size={18} />
          </button>
        </div>

        {/* Copy vs Move Mode Toggle */}
        <div className="segmented-group" style={{ gridTemplateColumns: '1fr 1fr' }}>
          <button
            type="button"
            className={`segmented-btn ${mode === 'copy' ? 'active' : ''}`}
            onClick={() => setMode('copy')}
          >
            <MaterialIcon name="content_copy" size={15} />
            <span>
              {direction === 'pull' ? '复制导入（保留原集合）' : '复制到集合（保留原集合）'}
            </span>
          </button>
          <button
            type="button"
            className={`segmented-btn ${mode === 'move' ? 'active' : ''}`}
            onClick={() => setMode('move')}
          >
            <MaterialIcon name="drive_file_move" size={15} />
            <span>
              {direction === 'pull' ? '移动导入（从原集合移出）' : '移动到集合（从原集合移出）'}
            </span>
          </button>
        </div>

        {/* Search */}
        <div className="transfer-search-wrap">
          <MaterialIcon name="search" size={17} style={{ color: 'rgba(255,255,255,0.55)' }} />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing || e.keyCode === 229) return;
              if (e.key === 'Escape') {
                e.preventDefault();
                e.stopPropagation();
                onClose();
              }
              if (e.key === 'Enter' && selectedKey) submitSelection(selectedKey);
            }}
            placeholder={direction === 'pull' ? '搜索源集合名称或触发词…' : '搜索目标集合名称或触发词…'}
          />
          {query && (
            <button
              type="button"
              className="mini-icon-btn"
              onClick={() => setQuery('')}
              aria-label="清除搜索"
            >
              <MaterialIcon name="close" size={14} />
            </button>
          )}
        </div>

        {/* Collection List */}
        <div className="transfer-modal-list" role="listbox" aria-label="集合列表">
          {allowRootLibrary && !query.trim() && (
            <button
              type="button"
              role="option"
              aria-selected={selectedKey === ROOT_SENTINEL}
              className={`transfer-modal-row ${selectedKey === ROOT_SENTINEL ? 'active' : ''}`}
              onClick={() => setSelectedKey(ROOT_SENTINEL)}
              onDoubleClick={() => submitSelection(ROOT_SENTINEL)}
            >
              <div className="transfer-modal-thumb fallback">
                <MaterialIcon name="home" size={16} />
              </div>
              <div className="transfer-modal-meta">
                <div className="transfer-modal-name">根目录库（不归属集合）</div>
                <div className="transfer-modal-sub">将图像放到「库」根视图</div>
              </div>
            </button>
          )}

          {candidates.length === 0 ? (
            <div className="transfer-modal-empty">
              {direction === 'pull' ? '没有可导入的非空集合' : '没有匹配的集合，可在下方直接新建'}
            </div>
          ) : (
            candidates.map((col) => {
              const cover = getCollectionCoverUrl(col.id);
              const count = getCollectionAssetCount(col.id);
              const active = selectedKey === col.id;
              return (
                <button
                  key={col.id}
                  type="button"
                  role="option"
                  aria-selected={active}
                  className={`transfer-modal-row ${active ? 'active' : ''}`}
                  onClick={() => setSelectedKey(col.id)}
                  onDoubleClick={() => submitSelection(col.id)}
                >
                  {cover ? (
                    <LazyImage src={cover} alt="" className="transfer-modal-thumb" />
                  ) : (
                    <div className="transfer-modal-thumb fallback">
                      <MaterialIcon name="folder" size={16} />
                    </div>
                  )}
                  <div className="transfer-modal-meta">
                    <div className="transfer-modal-name-row">
                      <span className="transfer-modal-name">{col.name}</span>
                      <span className={`transfer-badge type-${col.datasetType || 't2i'}`}>
                        {getDatasetTypeMeta(col.datasetType).shortLabel}
                      </span>
                      {col.triggerWord && (
                        <span className="transfer-badge">{col.triggerWord}</span>
                      )}
                    </div>
                    <div className="transfer-modal-sub">{count} 项素材</div>
                  </div>
                </button>
              );
            })
          )}
        </div>

        {/* Inline New Target Collection (push mode) */}
        {direction === 'push' && onCreateAndConfirm && (
          <div className="transfer-inline-create">
            <input
              type="text"
              value={newColName}
              onChange={(e) => setNewColName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && newColName.trim()) {
                  e.preventDefault();
                  submitNewCollection();
                }
              }}
              placeholder="+ 新建目标集合并直接加入…"
            />
            <button
              type="button"
              className="pairing-btn"
              style={{ height: 34 }}
              disabled={!newColName.trim() || submitting}
              onClick={submitNewCollection}
            >
              <MaterialIcon name="create_new_folder" size={15} />
              <span>新建并加入</span>
            </button>
          </div>
        )}

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" style={{ padding: '0 14px', height: 34 }} onClick={onClose}>
            取消
          </button>
          <button
            type="button"
            className="editor-primary-pill"
            disabled={!selectedKey || submitting}
            onClick={() => submitSelection(selectedKey)}
          >
            {submitting
              ? '处理中…'
              : mode === 'copy'
                ? '确认复制加入'
                : '确认移动'}
          </button>
        </div>
      </div>
    </div>
  );
};
