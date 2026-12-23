import React, { useEffect, useState } from 'react';
import {
  DATASET_CONFIG_TYPE_OPTIONS,
  getDatasetConfigChoiceMeta,
  getDatasetTypeMeta,
  type CaptionMode,
  type CollectionItem,
  type DatasetConfigChoice,
  type DatasetScheme,
  type DatasetType,
} from '../../types/flow';
import { MaterialIcon } from '../MaterialIcon';
import SourceDatasetsPicker from './SourceDatasetsPicker';

/* =========================================================
   1. Dataset Config & Export Modal
   ========================================================= */
interface DatasetConfigModalProps {
  open: boolean;
  collection: CollectionItem | null;
  allCollections?: CollectionItem[];
  itemCount: number;
  upscaledCount: number;
  captionedCount: number;
  getCollectionAssetCount?: (id: string) => number;
  onClose: () => void;
  onSave: (
    collectionId: string,
    patch: {
      name: string;
      datasetType: DatasetType;
      triggerWord: string;
      scheme: DatasetScheme;
      captionMode: CaptionMode;
      sourceCollectionIds?: string[];
    }
  ) => void;
  onExportZip: (collectionId: string, prependTrigger: boolean) => void;
  onOpenPairing?: (collectionId: string) => void;
  onOpenPushTrain?: (col: CollectionItem) => void;
}

export const DatasetConfigModal: React.FC<DatasetConfigModalProps> = ({
  open,
  collection,
  allCollections = [],
  itemCount,
  upscaledCount,
  captionedCount,
  getCollectionAssetCount,
  onClose,
  onSave,
  onExportZip,
  onOpenPairing,
  onOpenPushTrain,
}) => {
  const [name, setName] = useState('');
  const [datasetChoice, setDatasetChoice] =
    useState<DatasetConfigChoice>('normal');
  const [triggerWord, setTriggerWord] = useState('');
  const [scheme, setScheme] = useState<DatasetScheme>('style');
  const [captionMode, setCaptionMode] = useState<CaptionMode>('long');
  const [sourceIds, setSourceIds] = useState<string[]>([]);
  const [prependTrigger, setPrependTrigger] = useState(true);

  useEffect(() => {
    if (!collection) return;
    const nextType = (collection.datasetType || 'normal') as DatasetType;
    const nextSourceIds = collection.sourceCollectionIds
      ? [...collection.sourceCollectionIds]
      : [];
    const hasLinkedI2iSources =
      nextType === 'i2i' &&
      nextSourceIds.some((id) =>
        allCollections.some((c) => c.id === id && c.datasetType === 'i2i')
      );
    setName(collection.name);
    setDatasetChoice(hasLinkedI2iSources ? 'i2i_linked' : nextType);
    setTriggerWord(collection.triggerWord || '');
    setScheme(collection.scheme || 'style');
    setCaptionMode(collection.captionMode || 'long');
    setSourceIds(nextSourceIds);
  }, [collection, open]);

  useEffect(() => {
    if (!open || !collection) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      onClose();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [open, collection, onClose]);

  if (!open || !collection) return null;

  const datasetType: DatasetType =
    datasetChoice === 'i2i_linked' ? 'i2i' : datasetChoice;
  const selectedMeta = getDatasetTypeMeta(datasetType);
  const selectedChoiceMeta = getDatasetConfigChoiceMeta(datasetChoice);
  const isLinkedI2iChoice = datasetChoice === 'i2i_linked';
  const linkedI2iMissingSources = isLinkedI2iChoice && sourceIds.length === 0;

  const handleSelectDatasetChoice = (choice: DatasetConfigChoice) => {
    if (choice === datasetChoice) return;
    setSourceIds((prev) =>
      prev.filter((id) => {
        const src = allCollections.find((c) => c.id === id);
        const srcType = (src?.datasetType || 'normal') as DatasetType;
        if (choice === 'i2i_linked') return srcType === 'i2i';
        if (choice === 'i2i') return srcType === 'normal';
        if (choice === 't2i') return srcType === 'normal' || srcType === 't2i';
        if (choice === 'i2i_val') {
          return srcType === 'normal' || srcType === 'i2i_val';
        }
        return false;
      })
    );
    setDatasetChoice(choice);
  };

  return (
    <div className="flow-modal-backdrop" onClick={onClose}>
      <div
        className="flow-modal-card"
        style={{ width: 560, padding: 22, gap: 16 }}
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <MaterialIcon name="tune" size={20} style={{ color: '#a8c7fa' }} />
            <span style={{ fontFamily: 'var(--font-display)', fontSize: 17, fontWeight: 500 }}>
              数据集配置 · {collection.name}
            </span>
          </div>
          <button type="button" className="mini-icon-btn" onClick={onClose}>
            <MaterialIcon name="close" size={18} />
          </button>
        </div>

        {/* Body: scrollable content region; header stays pinned */}
        <div className="flow-modal-body" style={{ gap: 16 }}>
          {/* Readiness Chips */}
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <span className="forge-micro-badge">素材数：{itemCount}</span>
            <span className="forge-micro-badge hr">
              已放大 HR：{upscaledCount}/{itemCount}
            </span>
            <span className="forge-micro-badge captioned">
              已打标：{captionedCount}/{itemCount}
            </span>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
            <div>
              <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
                数据集名称
              </div>
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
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
                触发词 (Trigger Word)
              </div>
              <input
                value={triggerWord}
                onChange={(e) => setTriggerWord(e.target.value)}
                placeholder={datasetType === 'annotation' ? '标注数据集不需要触发词' : '例如：rm_style'}
                disabled={datasetType === 'annotation'}
                style={{
                  width: '100%',
                  height: 38,
                  padding: '0 12px',
                  borderRadius: 12,
                  border: '1px solid rgba(255,255,255,0.16)',
                  background: '#131314',
                  color: '#fff',
                  fontSize: 13,
                  opacity: datasetType === 'annotation' ? 0.5 : 1,
                }}
              />
            </div>
          </div>

          <div>
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
              集合类型
            </div>
            <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(3, 1fr)' }}>
              {DATASET_CONFIG_TYPE_OPTIONS.map((opt) => (
                <button
                  key={opt.type}
                  type="button"
                  className={`segmented-btn ${datasetChoice === opt.type ? 'active' : ''}`}
                  onClick={() => handleSelectDatasetChoice(opt.type)}
                  disabled={
                    collection.datasetType === 'annotation'
                      ? opt.datasetType !== 'annotation'
                      : opt.datasetType === 'annotation'
                  }
                  title={
                    opt.datasetType === 'annotation' &&
                    collection.datasetType !== 'annotation'
                      ? '标注数据集只能由检测结果创建'
                      : collection.datasetType === 'annotation' &&
                          opt.datasetType !== 'annotation'
                        ? '标注数据集不能直接切换为其他类型'
                        : opt.type === 'i2i_linked'
                          ? '关联多个普通 I2I 训练集，实时同步配对与编辑指令'
                          : undefined
                  }
                >
                  {opt.label}
                </button>
              ))}
            </div>
            <div style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.52)', marginTop: 6 }}>
              {selectedChoiceMeta.description}
            </div>
            {datasetType === 'annotation' && (
              <div
                style={{
                  marginTop: 8,
                  padding: '8px 10px',
                  borderRadius: 10,
                  background: 'rgba(251,191,36,0.08)',
                  border: '1px solid rgba(251,191,36,0.22)',
                  fontSize: 11.5,
                  color: '#fcd34d',
                }}
              >
                标注数据集仅保存检测/人工确认结果，不参与 T2I/I2I 训练，也不能作为合并来源。
              </div>
            )}
          </div>

          <div>
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
              打标格式
            </div>
            <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(3, 1fr)' }}>
              {(
                [
                  { id: 'long', label: '自然长句' },
                  { id: 'short', label: '简短描述' },
                  { id: 'tags', label: 'Tag 词条' },
                ] as const
              ).map((m) => (
                <button
                  key={m.id}
                  type="button"
                  className={`segmented-btn ${captionMode === m.id ? 'active' : ''}`}
                  onClick={() => setCaptionMode(m.id)}
                >
                  {m.label}
                </button>
              ))}
            </div>
          </div>

          <div>
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
              数据集方案 (Scheme)
            </div>
            <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(4, 1fr)' }}>
              {(
                [
                  { id: 'anime_character', label: '动漫角色' },
                  { id: 'real_person', label: '真人写实' },
                  { id: 'style', label: '画风风格' },
                  { id: 'scenery', label: '场景环境' },
                ] as const
              ).map((sc) => (
                <button
                  key={sc.id}
                  type="button"
                  className={`segmented-btn ${scheme === sc.id ? 'active' : ''}`}
                  onClick={() => setScheme(sc.id)}
                >
                  {sc.label}
                </button>
              ))}
            </div>
          </div>

          {datasetType !== 'annotation' &&
            (datasetType === 't2i' || datasetType === 'i2i' || sourceIds.length > 0) &&
            getCollectionAssetCount && (
              <div className="merge-config-box">
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 6 }}>
                  <MaterialIcon name="link" size={16} style={{ color: '#a8c7fa' }} />
                  <span style={{ fontSize: 12.5, fontWeight: 500, color: '#fff' }}>
                    {datasetType === 'i2i'
                      ? isLinkedI2iChoice
                        ? '动态关联普通 I2I 数据集（合并）'
                        : '关联 Start / End 普通数据集'
                      : '动态关联子数据集（合并）'}
                  </span>
                </div>
                <SourceDatasetsPicker
                  targetType={datasetType}
                  i2iSourceMode={
                    datasetType === 'i2i'
                      ? isLinkedI2iChoice
                        ? 'i2i'
                        : 'normal'
                      : 'auto'
                  }
                  excludeCollectionId={collection.id}
                  allCollections={allCollections}
                  selectedIds={sourceIds}
                  onChange={setSourceIds}
                  getCollectionAssetCount={getCollectionAssetCount}
                />
                {linkedI2iMissingSources && (
                  <div
                    role="alert"
                    style={{ fontSize: 11.5, color: '#fcd34d', marginTop: 6 }}
                  >
                    请至少关联一个普通 I2I 训练集，再保存为 I2I 关联数据集。
                  </div>
                )}
              </div>
            )}

          <div
            style={{
              padding: '10px 12px',
              borderRadius: 14,
              background: 'rgba(255,255,255,0.04)',
              border: '1px solid rgba(255,255,255,0.08)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 10,
            }}
          >
            {datasetType === 'annotation' ? (
              <span style={{ fontSize: 12.5, color: 'rgba(255,255,255,0.55)' }}>
                导出图片 + 标注 JSON + manifest（保持原图像素不变）
              </span>
            ) : (
              <label
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 8,
                  fontSize: 12.5,
                  cursor: 'pointer',
                }}
              >
                <input
                  type="checkbox"
                  checked={prependTrigger}
                  onChange={(e) => setPrependTrigger(e.target.checked)}
                />
                <span>导出时临时前置触发词（不改原图描述）</span>
              </label>
            )}
            <button
              type="button"
              style={{
                height: 30,
                padding: '0 12px',
                borderRadius: 999,
                background: 'rgba(255,255,255,0.1)',
                fontSize: 12,
                display: 'inline-flex',
                alignItems: 'center',
                gap: 5,
              }}
              onClick={() => onExportZip(collection.id, prependTrigger)}
            >
              <MaterialIcon name="archive" size={15} />
              <span>{datasetType === 'annotation' ? '导出标注 ZIP' : '导出数据集 ZIP'}</span>
            </button>
          </div>

          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            <button type="button" style={{ padding: '0 14px', height: 34 }} onClick={onClose}>
              取消
            </button>
            {datasetType === 'i2i' && onOpenPairing && (
              <button
                type="button"
                className="pairing-btn"
                style={{ height: 34 }}
                disabled={linkedI2iMissingSources}
                onClick={() => {
                  onSave(collection.id, {
                    name: name.trim() || collection.name,
                    datasetType,
                    triggerWord: triggerWord.trim(),
                    scheme,
                    captionMode,
                    sourceCollectionIds: sourceIds,
                  });
                  onClose();
                  onOpenPairing(collection.id);
                }}
              >
                <MaterialIcon name="compare" size={16} style={{ color: '#34d399' }} />
                <span>保存并进入配对台</span>
              </button>
            )}
            {onOpenPushTrain && !selectedMeta.isValidation && selectedMeta.type !== 'annotation' && (
              <button
                type="button"
                className="pairing-btn"
                style={{ height: 34 }}
                disabled={linkedI2iMissingSources}
                onClick={() => {
                  onSave(collection.id, {
                    name: name.trim() || collection.name,
                    datasetType,
                    triggerWord: triggerWord.trim(),
                    scheme,
                    captionMode,
                    sourceCollectionIds: datasetType === 'annotation' ? [] : sourceIds,
                  });
                  onClose();
                  onOpenPushTrain({
                    ...collection,
                    name: name.trim() || collection.name,
                    datasetType,
                    triggerWord: triggerWord.trim(),
                    scheme,
                    captionMode,
                    sourceCollectionIds: datasetType === 'annotation' ? [] : sourceIds,
                  });
                }}
              >
                <MaterialIcon name="rocket_launch" size={15} style={{ color: '#a8c7fa' }} />
                <span>保存并推送训练</span>
              </button>
            )}
            <button
              type="button"
              className="editor-primary-pill"
              disabled={linkedI2iMissingSources}
              onClick={() => {
                onSave(collection.id, {
                  name: name.trim() || collection.name,
                  datasetType,
                  triggerWord: triggerWord.trim(),
                  scheme,
                  captionMode,
                  sourceCollectionIds: sourceIds,
                });
                onClose();
              }}
            >
              保存配置
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};

export default DatasetConfigModal;
