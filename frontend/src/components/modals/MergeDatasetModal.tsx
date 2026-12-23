import React, { useEffect, useMemo, useState } from 'react';
import {
  type CollectionItem,
  type MediaAsset,
  type ResolvedI2IPair,
} from '../../types/flow';
import { MaterialIcon } from '../MaterialIcon';
import SourceDatasetsPicker from './SourceDatasetsPicker';

/* =========================================================
   0.5. Create Merged Dataset Modal
   ========================================================= */
interface MergeDatasetModalProps {
  open: boolean;
  initialMode?: 't2i' | 'i2i';
  initialSourceIds?: string[];
  allCollections: CollectionItem[];
  getCollectionAssetCount: (id: string) => number;
  getResolvedCollectionAssets: (id: string) => MediaAsset[];
  getResolvedCollectionPairs: (id: string) => ResolvedI2IPair[];
  onClose: () => void;
  onCreate: (input: {
    name: string;
    datasetType: 't2i' | 'i2i';
    triggerWord: string;
    sourceCollectionIds: string[];
  }) => void | Promise<void>;
}

export const MergeDatasetModal: React.FC<MergeDatasetModalProps> = ({
  open,
  initialMode = 't2i',
  initialSourceIds = [],
  allCollections,
  getCollectionAssetCount,
  getResolvedCollectionAssets,
  getResolvedCollectionPairs,
  onClose,
  onCreate,
}) => {
  const [name, setName] = useState('');
  const [mode, setMode] = useState<'t2i' | 'i2i'>(initialMode);
  const [triggerWord, setTriggerWord] = useState('');
  const [sourceIds, setSourceIds] = useState<string[]>(initialSourceIds);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open) return;
    setMode(initialMode);
    setSourceIds(initialSourceIds);
    setName(initialMode === 'i2i' ? 'I2I 合并数据集' : 'T2I 合并数据集');
    setTriggerWord('');
    setSubmitting(false);
  }, [open, initialMode, initialSourceIds]);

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

  const previewStats = useMemo(() => {
    if (sourceIds.length === 0) return { raw: 0, deduped: 0, hr: 0, captioned: 0 };
    if (mode === 'i2i') {
      let raw = 0;
      const seenId = new Set<string>();
      const seenSha = new Set<string>();
      let deduped = 0;
      let hr = 0;
      let captioned = 0;
      for (const sid of sourceIds) {
        const pairs = getResolvedCollectionPairs(sid);
        raw += pairs.length;
        for (const p of pairs) {
          const ik = `${p.startAsset.id}::${p.endAsset.id}`;
          if (seenId.has(ik)) continue;
          const sSha = (p.startAsset.sha256 || '').trim();
          const eSha = (p.endAsset.sha256 || '').trim();
          const sk = sSha && eSha ? `${sSha}::${eSha}` : '';
          if (sk && seenSha.has(sk)) continue;
          seenId.add(ik);
          if (sk) seenSha.add(sk);
          deduped += 1;
          if (p.endAsset.upscaled) hr += 1;
          if (p.instruction.trim() || Boolean((p.endAsset.description || '').trim())) captioned += 1;
        }
      }
      return { raw, deduped, hr, captioned };
    }
    let raw = 0;
    const seenIds = new Set<string>();
    const seenShas = new Set<string>();
    let deduped = 0;
    let hr = 0;
    let captioned = 0;
    for (const sid of sourceIds) {
      const list = getResolvedCollectionAssets(sid);
      raw += list.length;
      for (const a of list) {
        if (seenIds.has(a.id)) continue;
        const sha = (a.sha256 || '').trim();
        if (sha && seenShas.has(sha)) continue;
        seenIds.add(a.id);
        if (sha) seenShas.add(sha);
        deduped += 1;
        if (a.upscaled) hr += 1;
        if (Boolean((a.description || '').trim())) captioned += 1;
      }
    }
    return { raw, deduped, hr, captioned };
  }, [mode, sourceIds, getResolvedCollectionAssets, getResolvedCollectionPairs]);

  if (!open) return null;

  const canSubmit = name.trim().length > 0 && sourceIds.length > 0 && !submitting;

  return (
    <div className="flow-modal-backdrop" onClick={onClose}>
      <div
        className="flow-modal-card"
        style={{ width: 580, maxWidth: 'calc(100vw - 24px)', padding: 22, gap: 14 }}
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <MaterialIcon name="link" size={20} style={{ color: '#a8c7fa' }} />
            <span style={{ fontFamily: 'var(--font-display)', fontSize: 17, fontWeight: 500 }}>
              新建动态合并数据集
            </span>
          </div>
          <button type="button" className="mini-icon-btn" onClick={onClose} aria-label="关闭">
            <MaterialIcon name="close" size={18} />
          </button>
        </div>

        <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.62)', lineHeight: 1.5 }}>
          动态关联不会复制图片或配对；子数据集新增、删除、裁剪、放大、打标或修改指令时，该合并数据集将实时同步，导出与训练时自动按 SHA-256 去重。
        </div>

        <div className="segmented-group" style={{ gridTemplateColumns: '1fr 1fr' }}>
          <button
            type="button"
            className={`segmented-btn ${mode === 't2i' ? 'active' : ''}`}
            onClick={() => {
              if (mode === 't2i') return;
              setMode('t2i');
              setSourceIds([]);
              if (name === 'I2I 合并数据集') setName('T2I 合并数据集');
            }}
          >
            T2I 合并训练集
          </button>
          <button
            type="button"
            className={`segmented-btn ${mode === 'i2i' ? 'active' : ''}`}
            onClick={() => {
              if (mode === 'i2i') return;
              setMode('i2i');
              setSourceIds([]);
              if (name === 'T2I 合并数据集') setName('I2I 合并数据集');
            }}
          >
            I2I 合并训练集
          </button>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
          <div>
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
              合并数据集名称
            </div>
            <input
              autoFocus
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="例如：anime_mix_v1"
              style={{
                width: '100%',
                height: 38,
                padding: '0 12px',
                borderRadius: 12,
                border: '1px solid rgba(255,255,255,0.16)',
                background: '#131314',
                color: '#fff',
                fontSize: 13,
              }}
            />
          </div>
          <div>
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
              触发词（可选，导出/训练时前置）
            </div>
            <input
              value={triggerWord}
              onChange={(e) => setTriggerWord(e.target.value)}
              placeholder="不填则保留各自描述"
              style={{
                width: '100%',
                height: 38,
                padding: '0 12px',
                borderRadius: 12,
                border: '1px solid rgba(255,255,255,0.16)',
                background: '#131314',
                color: '#fff',
                fontSize: 13,
              }}
            />
          </div>
        </div>

        <SourceDatasetsPicker
          targetType={mode}
          i2iSourceMode={mode === 'i2i' ? 'i2i' : 'auto'}
          allCollections={allCollections}
          selectedIds={sourceIds}
          onChange={setSourceIds}
          getCollectionAssetCount={getCollectionAssetCount}
        />

        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <span className="forge-micro-badge">
            合并去重后：{previewStats.deduped} {mode === 'i2i' ? '对' : '项'}
            {previewStats.raw > previewStats.deduped ? `（已去重 ${previewStats.raw - previewStats.deduped}）` : ''}
          </span>
          <span className="forge-micro-badge hr">
            已放大 HR：{previewStats.hr}/{previewStats.deduped}
          </span>
          <span className="forge-micro-badge captioned">
            已打标：{previewStats.captioned}/{previewStats.deduped}
          </span>
        </div>

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" style={{ padding: '0 14px', height: 34 }} onClick={onClose}>
            取消
          </button>
          <button
            type="button"
            className="editor-primary-pill"
            disabled={!canSubmit}
            onClick={async () => {
              if (!canSubmit) return;
              setSubmitting(true);
              try {
                await onCreate({
                  name: name.trim(),
                  datasetType: mode,
                  triggerWord: triggerWord.trim(),
                  sourceCollectionIds: sourceIds,
                });
                onClose();
              } finally {
                setSubmitting(false);
              }
            }}
          >
            {submitting ? '创建中…' : '创建动态合并数据集'}
          </button>
        </div>
      </div>
    </div>
  );
};

export default MergeDatasetModal;
