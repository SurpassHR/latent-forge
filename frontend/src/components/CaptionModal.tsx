import React, { useCallback, useEffect, useState } from 'react';
import type { CaptionMode, MediaAsset } from '../types/flow';
import { MaterialIcon } from './MaterialIcon';
import { FilterSelect } from './FilterSelect';

interface CaptionModalProps {
  asset: MediaAsset | null;
  siblingAssets: MediaAsset[];
  triggerWord?: string;
  defaultMode?: CaptionMode;
  field?: 'caption' | 'description';
  onClose: () => void;
  onSelectAsset: (id: string) => void;
  onSaveCaption: (id: string, caption: string) => Promise<void> | void;
  onGenerateCaption: (id: string, modelName: string, mode: CaptionMode) => Promise<void> | void;
}

const CAPTION_MODES: Array<{ id: CaptionMode; label: string }> = [
  { id: 'long', label: '详细描述' },
  { id: 'short', label: '简短描述' },
  { id: 'tags', label: '标签词' },
];

export const CaptionModal: React.FC<CaptionModalProps> = ({
  asset,
  siblingAssets,
  triggerWord,
  defaultMode = 'long',
  field = 'caption',
  onClose,
  onSelectAsset,
  onSaveCaption,
  onGenerateCaption,
}) => {
  const [captionDraft, setCaptionDraft] = useState('');
  const [captionModel, setCaptionModel] = useState('JoyCaption Beta One');
  const [captionMode, setCaptionMode] = useState<CaptionMode>(defaultMode);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!asset) return;
    setCaptionDraft(
      field === 'description'
        ? asset.description || ''
        : asset.caption || ''
    );
    setCaptionModel(asset.captionModel || 'JoyCaption Beta One');
    setCaptionMode(defaultMode || 'long');
    setSaving(false);
  }, [asset?.id, asset?.caption, asset?.description, asset?.captionModel, defaultMode, field]);

  const currentIdx = asset ? siblingAssets.findIndex((a) => a.id === asset.id) : -1;
  const assetFieldValue = asset
    ? field === 'description'
      ? asset.description || ''
      : asset.caption || ''
    : '';

  const switchRelative = useCallback(
    (delta: number) => {
      if (!asset || siblingAssets.length <= 1 || currentIdx === -1) return;
      if (captionDraft !== assetFieldValue) {
        void onSaveCaption(asset.id, captionDraft);
      }
      const next = siblingAssets[(currentIdx + delta + siblingAssets.length) % siblingAssets.length];
      if (next) onSelectAsset(next.id);
    },
    [asset, assetFieldValue, captionDraft, currentIdx, onSaveCaption, onSelectAsset, siblingAssets]
  );

  const handleSaveAndClose = useCallback(async () => {
    if (!asset || saving) return;
    setSaving(true);
    try {
      await onSaveCaption(asset.id, captionDraft);
      onClose();
    } finally {
      setSaving(false);
    }
  }, [asset, captionDraft, onClose, onSaveCaption, saving]);

  useEffect(() => {
    if (!asset) return;
    const onEscape = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
        e.preventDefault();
        void handleSaveAndClose();
        return;
      }
      const activeTag = (document.activeElement as HTMLElement | null)?.tagName;
      if (activeTag === 'TEXTAREA' || activeTag === 'INPUT' || activeTag === 'SELECT') return;
      if (e.key === 'ArrowLeft') {
        switchRelative(-1);
      } else if (e.key === 'ArrowRight') {
        switchRelative(1);
      }
    };
    window.addEventListener('keydown', onEscape, true);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onEscape, true);
      window.removeEventListener('keydown', onKey);
    };
  }, [asset, handleSaveAndClose, onClose, switchRelative]);

  if (!asset) return null;

  const imgSrc = asset.thumbnailUrl.startsWith('/media/')
    ? `/media/${asset.id}`
    : asset.thumbnailUrl;
  const isRunning = asset.captionStatus === 'running';
  const fieldValue =
    field === 'description'
      ? asset.description || ''
      : asset.caption || '';
  const hasTagContent = Boolean(fieldValue.trim());
  const statusLabel = isRunning
    ? '推理中…'
    : hasTagContent
      ? '已打标'
      : '未打标';

  return (
    <div className="flow-modal-backdrop" onClick={onClose}>
      <div
        className="flow-modal-card caption-modal-card"
        role="dialog"
        aria-modal="true"
        aria-label={`打标 ${asset.title}`}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="crop-modal-header">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
            <MaterialIcon name="subtitles" size={19} style={{ color: '#a8c7fa', flexShrink: 0 }} />
            <span
              style={{
                fontFamily: 'var(--font-display)',
                fontSize: 15.5,
                fontWeight: 500,
                whiteSpace: 'nowrap',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                maxWidth: 260,
              }}
              title={asset.title}
            >
              {asset.title}
            </span>
            <span className={`forge-micro-badge ${hasTagContent ? 'captioned' : ''}`}>
              {statusLabel}
            </span>
            {asset.dimensions && (
              <span className="forge-micro-badge">{asset.dimensions}</span>
            )}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
            {siblingAssets.length > 1 && (
              <>
                <button
                  type="button"
                  className="mini-icon-btn"
                  title="上一张 (←)"
                  onClick={() => switchRelative(-1)}
                >
                  <MaterialIcon name="chevron_left" size={18} />
                </button>
                <span style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)' }}>
                  {currentIdx + 1}/{siblingAssets.length}
                </span>
                <button
                  type="button"
                  className="mini-icon-btn"
                  title="下一张 (→)"
                  onClick={() => switchRelative(1)}
                >
                  <MaterialIcon name="chevron_right" size={18} />
                </button>
              </>
            )}
            <button type="button" className="mini-icon-btn" title="关闭 (Esc)" onClick={onClose}>
              <MaterialIcon name="close" size={18} />
            </button>
          </div>
        </div>

        {/* Body: Image Preview + Caption Controls */}
        <div className="caption-modal-body">
          <div className="caption-modal-preview">
            <img className="caption-modal-img" src={imgSrc} alt={asset.title} draggable={false} />
          </div>

          <div className="caption-modal-editor">
            <div className="caption-modal-field">
              <span className="caption-modal-label">打标模型</span>
              <FilterSelect
                className="compact"
                ariaLabel="选择打标模型"
                value={captionModel}
                onChange={(value) => setCaptionModel(value)}
                options={[
                  { value: 'JoyCaption Beta One', label: 'JoyCaption Beta One (Metal)' },
                  { value: '辅助模型 GPT-4o', label: '辅助模型 · OpenAI 兼容' },
                ]}
              />
            </div>

            <div className="caption-modal-field">
              <span className="caption-modal-label">描述风格</span>
              <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(3, 1fr)' }}>
                {CAPTION_MODES.map((m) => (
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

            <div className="caption-modal-field" style={{ flex: 1, minHeight: 0 }}>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                  flexWrap: 'wrap',
                }}
              >
                <span className="caption-modal-label">
                  {field === 'description' ? '描述性打标' : '编辑指令'}
                </span>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <span style={{ fontSize: 11, color: 'rgba(255,255,255,0.48)' }}>
                    {captionDraft.length} 字符
                  </span>
                  {triggerWord && (
                    <button
                      type="button"
                      className="caption-inline-chip"
                      onClick={() => {
                        const next = captionDraft.startsWith(triggerWord)
                          ? captionDraft
                          : captionDraft.trim()
                          ? `${triggerWord}, ${captionDraft.trim()}`
                          : triggerWord;
                        setCaptionDraft(next);
                      }}
                    >
                      + {triggerWord}
                    </button>
                  )}
                  {captionDraft.trim().length > 0 && (
                    <button
                      type="button"
                      className="caption-inline-chip"
                      onClick={() => setCaptionDraft('')}
                    >
                      清空
                    </button>
                  )}
                </div>
              </div>

              <textarea
                className="caption-modal-textarea"
                value={captionDraft}
                onChange={(e) => setCaptionDraft(e.target.value)}
                placeholder={
                  field === 'description'
                    ? '输入描述性打标，或点击下方 AI 生成打标…'
                    : '输入编辑指令…'
                }
              />
            </div>
          </div>
        </div>

        {/* Footer */}
        <div className="crop-modal-footer">
          <button
            type="button"
            className="caption-ai-btn"
            disabled={isRunning}
            onClick={() => onGenerateCaption(asset.id, captionModel, captionMode)}
          >
            <MaterialIcon name="auto_awesome" size={16} />
            <span>{isRunning ? '打标中…' : 'AI 生成打标'}</span>
          </button>

          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginLeft: 'auto' }}>
            <button
              type="button"
              style={{ height: 32, padding: '0 12px', fontSize: 12.5, color: 'rgba(255,255,255,0.75)' }}
              onClick={onClose}
            >
              取消
            </button>
            <button
              type="button"
              className="editor-primary-pill"
              style={{ height: 32 }}
              disabled={saving}
              onClick={handleSaveAndClose}
            >
              {saving ? '保存中…' : '保存打标'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
