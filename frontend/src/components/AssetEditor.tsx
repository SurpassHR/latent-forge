import React, { useEffect, useMemo, useRef, useState } from 'react';
import { MaterialIcon } from './MaterialIcon';
import { AssetMaskEditor } from './AssetMaskEditor';
import type { AssetI2iInstruction, CaptionMode, CropBox, CropPreset, EditorSubMode, MediaAsset } from '../types/flow';

function fullMediaUrl(asset: MediaAsset): string {
  const raw = asset.thumbnailUrl || '';
  if (raw.startsWith('/media/')) {
    const qIdx = raw.indexOf('?');
    const qs = qIdx >= 0 ? raw.slice(qIdx) : '';
    return `/media/${asset.id}${qs}`;
  }
  return raw;
}

interface AssetEditorProps {
  asset: MediaAsset;
  allAssets: MediaAsset[];
  subMode: EditorSubMode;
  onSubModeChange: (mode: EditorSubMode) => void;
  onSelectAsset: (id: string) => void;
  onBack: () => void;
  onRename: (id: string, title: string) => void;
  onToggleFavorite: (id: string) => void;
  onDownload: (asset: MediaAsset) => void;
  onTrash: (id: string) => void;
  onRunEdit: (prompt: string) => void;
  onUpscaleAsset: (id: string) => void;
  onApplyCrop: (id: string, box: CropBox) => void;
  onRestoreCrop: (id: string) => void;
  onOpenCropModal?: (id: string) => void;
  onOpenCaptionModal?: (id: string) => void;
  onSaveDescription?: (id: string, description: string) => Promise<void> | void;
  onLoadI2iInstructions?: (
    assetId: string
  ) => Promise<AssetI2iInstruction[]>;
  onSaveI2iInstruction?: (
    assetId: string,
    collectionId: string,
    instruction: string
  ) => Promise<AssetI2iInstruction[] | null>;
  onGenerateCaption?: (
    id: string,
    modelName: string,
    mode: CaptionMode
  ) => Promise<void> | void;
  onApplyAssetMask?: (
    assetId: string,
    file: File,
    maskData: unknown[],
    maskBase: File | null
  ) => Promise<MediaAsset | null>;
  onCreateMaskedAsset?: (
    collectionId: string | null,
    file: File,
    maskData: unknown[],
    maskBase: File | null
  ) => Promise<MediaAsset | null>;
}

export const AssetEditor: React.FC<AssetEditorProps> = ({
  asset,
  allAssets,
  subMode,
  onSubModeChange,
  onSelectAsset,
  onBack,
  onRename,
  onToggleFavorite,
  onDownload,
  onTrash,
  onRunEdit,
  onUpscaleAsset,
  onApplyCrop,
  onRestoreCrop,
  onOpenCropModal,
  onOpenCaptionModal,
  onSaveDescription,
  onLoadI2iInstructions,
  onSaveI2iInstruction,
  onGenerateCaption,
  onApplyAssetMask,
  onCreateMaskedAsset,
}) => {
  const [title, setTitle] = useState(asset.title);
  const [infoOpen, setInfoOpen] = useState(false);
  const [descriptionDraft, setDescriptionDraft] = useState(
    asset.description || ''
  );
  const [i2iInstructions, setI2iInstructions] = useState<AssetI2iInstruction[]>(
    []
  );
  const [instructionDrafts, setInstructionDrafts] = useState<
    Record<string, string>
  >({});
  const [i2iLoading, setI2iLoading] = useState(false);
  const [savingInstructionId, setSavingInstructionId] = useState<string | null>(
    null
  );
  const [tagSaving, setTagSaving] = useState<'description' | 'generate' | null>(
    null
  );
  const [editPrompt, setEditPrompt] = useState('');
  const [cropPreset, setCropPreset] = useState<CropPreset>('free');
  const [cropRect, setCropRect] = useState<CropBox>({ x: 10, y: 10, w: 80, h: 80 });
  const [brushPaths, setBrushPaths] = useState<string[]>([]);
  const drawingRef = useRef(false);
  const currentPathRef = useRef('');
  const canvasFrameRef = useRef<HTMLDivElement>(null);
  const activeFilmstripRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    setTitle(asset.title);
    setBrushPaths([]);
    if (asset.cropBox) setCropRect(asset.cropBox);
    else setCropRect({ x: 10, y: 10, w: 80, h: 80 });
  }, [asset.id, asset.title, asset.cropBox]);

  useEffect(() => {
    setDescriptionDraft(asset.description || '');
  }, [asset.id, asset.description]);

  useEffect(() => {
    let cancelled = false;
    setI2iInstructions([]);
    setInstructionDrafts({});
    setSavingInstructionId(null);
    if (!onLoadI2iInstructions) {
      setI2iLoading(false);
      return;
    }
    setI2iLoading(true);
    void (async () => {
      try {
        const items = await onLoadI2iInstructions(asset.id);
        if (cancelled) return;
        setI2iInstructions(items);
        setInstructionDrafts(
          Object.fromEntries(
            items.map((item) => [item.collectionId, item.instruction])
          )
        );
      } finally {
        if (!cancelled) setI2iLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [asset.id, onLoadI2iInstructions]);

  const descriptionDirty = descriptionDraft !== (asset.description || '');

  const saveDescriptionTag = async (): Promise<void> => {
    if (!onSaveDescription || !descriptionDirty || tagSaving) return;
    setTagSaving('description');
    try {
      await onSaveDescription(asset.id, descriptionDraft);
    } finally {
      setTagSaving(null);
    }
  };

  const saveI2iInstructionTag = async (
    item: AssetI2iInstruction
  ): Promise<void> => {
    if (!onSaveI2iInstruction || savingInstructionId) return;
    const draft = instructionDrafts[item.collectionId] ?? item.instruction;
    if (draft === item.instruction) return;
    setSavingInstructionId(item.collectionId);
    try {
      const items = await onSaveI2iInstruction(
        asset.id,
        item.collectionId,
        draft
      );
      if (items) {
        setI2iInstructions(items);
        setInstructionDrafts(
          Object.fromEntries(
            items.map((entry) => [entry.collectionId, entry.instruction])
          )
        );
      }
    } finally {
      setSavingInstructionId(null);
    }
  };

  const generateDescriptiveTag = async (): Promise<void> => {
    if (!onGenerateCaption || tagSaving) return;
    if (descriptionDirty && onSaveDescription) {
      try {
        await onSaveDescription(asset.id, descriptionDraft);
      } catch {
        // The store reports save failures via toast.
      }
    }
    setTagSaving('generate');
    try {
      await onGenerateCaption(
        asset.id,
        asset.captionModel || 'JoyCaption Beta One',
        'long'
      );
    } finally {
      setTagSaving(null);
    }
  };

  useEffect(() => {
    if (!infoOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      setInfoOpen(false);
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [infoOpen]);

  const hasEditableMask = Boolean(
    asset.maskBaseUrl ||
      (Array.isArray(asset.maskData) && asset.maskData.length > 0)
  );

  const filmstrip = useMemo(() => {
    const sameDirectory = allAssets.filter(
      (a) =>
        !a.trashed &&
        !a.generating &&
        a.kind === 'image' &&
        (a.collectionId ?? null) === (asset.collectionId ?? null)
    );
    if (sameDirectory.some((a) => a.id === asset.id)) return sameDirectory;
    return [asset, ...sameDirectory];
  }, [allAssets, asset]);
  const filmstripIndex = filmstrip.findIndex((a) => a.id === asset.id);

  useEffect(() => {
    activeFilmstripRef.current?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }, [asset.id]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || e.keyCode === 229) return;
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return;
      }
      if (infoOpen) return;
      if (subMode === 'edit' && hasEditableMask) return;
      if (filmstrip.length < 2 || filmstripIndex < 0) return;
      e.preventDefault();
      e.stopPropagation();
      const delta = e.key === 'ArrowLeft' ? -1 : 1;
      const nextIndex = (filmstripIndex + delta + filmstrip.length) % filmstrip.length;
      onSelectAsset(filmstrip[nextIndex].id);
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [filmstrip, filmstripIndex, hasEditableMask, infoOpen, onSelectAsset, subMode]);
  const applyCropPreset = (preset: CropPreset) => {
    setCropPreset(preset);
    if (preset === '16:9') setCropRect({ x: 5, y: 26, w: 90, h: 48 });
    else if (preset === '9:16') setCropRect({ x: 24, y: 5, w: 52, h: 90 });
    else if (preset === '1:1') setCropRect({ x: 12, y: 16, w: 76, h: 68 });
    else if (preset === '2:3') setCropRect({ x: 17, y: 5, w: 66, h: 90 });
    else if (preset === '3:4') setCropRect({ x: 14, y: 8, w: 72, h: 84 });
    else setCropRect({ x: 10, y: 10, w: 80, h: 80 });
  };

  type HandleDir = 'move' | 'nw' | 'ne' | 'sw' | 'se' | 'n' | 's' | 'w' | 'e';

  const startCropDrag = (e: React.PointerEvent, dir: HandleDir) => {
    e.preventDefault();
    e.stopPropagation();
    const frame = canvasFrameRef.current;
    if (!frame) return;
    const rect = frame.getBoundingClientRect();
    const startX = e.clientX;
    const startY = e.clientY;
    const init = { ...cropRect };

    const onMove = (ev: PointerEvent) => {
      const dxPct = ((ev.clientX - startX) / rect.width) * 100;
      const dyPct = ((ev.clientY - startY) / rect.height) * 100;
      const minSize = 14;

      if (dir === 'move') {
        const nx = Math.max(0, Math.min(100 - init.w, init.x + dxPct));
        const ny = Math.max(0, Math.min(100 - init.h, init.y + dyPct));
        setCropRect({ ...init, x: Number(nx.toFixed(1)), y: Number(ny.toFixed(1)) });
        return;
      }

      let { x, y, w, h } = init;
      if (dir.includes('w')) {
        const maxLeft = init.x + init.w - minSize;
        x = Math.max(0, Math.min(maxLeft, init.x + dxPct));
        w = init.w - (x - init.x);
      }
      if (dir.includes('e')) {
        w = Math.max(minSize, Math.min(100 - init.x, init.w + dxPct));
      }
      if (dir.includes('n')) {
        const maxTop = init.y + init.h - minSize;
        y = Math.max(0, Math.min(maxTop, init.y + dyPct));
        h = init.h - (y - init.y);
      }
      if (dir.includes('s')) {
        h = Math.max(minSize, Math.min(100 - init.y, init.h + dyPct));
      }
      setCropRect({
        x: Number(x.toFixed(1)),
        y: Number(y.toFixed(1)),
        w: Number(w.toFixed(1)),
        h: Number(h.toFixed(1)),
      });
    };

    const onUp = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  };

  const handleBrushDown = (e: React.PointerEvent<SVGSVGElement>) => {
    if (subMode !== 'edit') return;
    const svg = e.currentTarget;
    const r = svg.getBoundingClientRect();
    const x = ((e.clientX - r.left) / r.width) * 100;
    const y = ((e.clientY - r.top) / r.height) * 100;
    drawingRef.current = true;
    currentPathRef.current = `M ${x.toFixed(1)} ${y.toFixed(1)}`;
    setBrushPaths((prev) => [...prev, currentPathRef.current]);
  };

  const handleBrushMove = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!drawingRef.current || subMode !== 'edit') return;
    const svg = e.currentTarget;
    const r = svg.getBoundingClientRect();
    const x = ((e.clientX - r.left) / r.width) * 100;
    const y = ((e.clientY - r.top) / r.height) * 100;
    currentPathRef.current += ` L ${x.toFixed(1)} ${y.toFixed(1)}`;
    setBrushPaths((prev) => [...prev.slice(0, -1), currentPathRef.current]);
  };

  const handleBrushUp = () => {
    drawingRef.current = false;
  };

  return (
    <div className="editor-shell">
      {/* Top Bar */}
      <div className="editor-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, flexShrink: 1 }}>
          <button type="button" className="icon-btn" onClick={onBack} title="返回">
            <MaterialIcon name="arrow_back" size={20} />
          </button>
          <input
            className="project-title-input"
            style={{ width: 155 }}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            onBlur={() => onRename(asset.id, title)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                onRename(asset.id, title);
                (e.target as HTMLInputElement).blur();
              }
            }}
          />
          <div style={{ position: 'relative' }}>
            <button
              type="button"
              className="icon-btn small"
              title="显示资源信息"
              onClick={() => setInfoOpen((v) => !v)}
            >
              <MaterialIcon name="info" size={18} />
            </button>
            {infoOpen && (
              <div
                className="flow-popover-panel"
                style={{
                  position: 'absolute',
                  left: 0,
                  top: 'calc(100% + 6px)',
                  width: 260,
                  padding: 14,
                  fontSize: 12,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 6,
                }}
              >
                <div style={{ fontWeight: 600, fontSize: 13 }}>资源详情</div>
                <div>类型：{asset.kind === 'video' ? '视频' : '图片'}</div>
                <div>宽高比：{asset.aspectRatio}</div>
                <div>模型：{asset.model || '已上传资源'}</div>
                <div>分辨率：{asset.resolution || asset.dimensions || '1K'}</div>
              </div>
            )}
          </div>
        </div>

        {/* Centered Filmstrip Switcher */}
        <div
          className="editor-filmstrip"
          aria-label="项目媒体切换条"
          title="同目录图像 · 左右方向键切换上一张 / 下一张"
        >
          {filmstrip.map((item) => (
            <button
              key={item.id}
              ref={item.id === asset.id ? activeFilmstripRef : undefined}
              type="button"
              className={`filmstrip-thumb ${item.id === asset.id ? 'active' : ''}`}
              onClick={() => onSelectAsset(item.id)}
              title={item.title}
            >
              <img src={item.thumbnailUrl} alt={item.title} />
            </button>
          ))}
        </div>

        {/* Right Actions */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
          <button
            type="button"
            className="icon-btn small"
            title="收藏"
            onClick={() => onToggleFavorite(asset.id)}
          >
            <MaterialIcon
              name="favorite"
              size={19}
              filled={asset.favorite}
              style={asset.favorite ? { color: '#ff6b8b' } : undefined}
            />
          </button>
          <button
            type="button"
            className="icon-btn small"
            title="移至归档"
            onClick={() => onTrash(asset.id)}
          >
            <MaterialIcon name="archive" size={18} />
          </button>
          <button
            type="button"
            className="icon-btn small"
            title="下载"
            onClick={() => onDownload(asset)}
          >
            <MaterialIcon name="download" size={18} />
          </button>
          <button type="button" className="editor-primary-pill" onClick={onBack}>
            完成
          </button>
        </div>
      </div>

      {/* Main Editor Body */}
      {subMode === 'edit' && hasEditableMask ? (
        <AssetMaskEditor
          key={asset.id}
          asset={asset}
          onCancel={() => onSubModeChange('view')}
          onSaved={(saved, mode) => {
            if (mode === 'create') onSelectAsset(saved.id);
            onSubModeChange('view');
          }}
          onApplyAssetMask={onApplyAssetMask}
          onCreateMaskedAsset={onCreateMaskedAsset}
        />
      ) : (
      <div className="editor-body">
        <div className="editor-stage">
          {/* Left Floating Toolbar in Edit Mode */}
          {subMode === 'edit' && (
            <div
              className="flow-popover-panel"
              style={{
                position: 'absolute',
                left: 22,
                top: '50%',
                transform: 'translateY(-50%)',
                padding: 6,
                borderRadius: 999,
                display: 'flex',
                flexDirection: 'column',
                gap: 6,
              }}
            >
              <button
                type="button"
                className="icon-btn small"
                style={{ background: '#fff', color: '#000' }}
                title="画笔选择区域"
                onClick={() => onSubModeChange('edit')}
              >
                <MaterialIcon name="brush" size={18} />
              </button>
              <button
                type="button"
                className="icon-btn small"
                title="剪裁"
                onClick={() => onSubModeChange('crop')}
              >
                <MaterialIcon name="crop" size={18} />
              </button>
            </div>
          )}

          {/* Main Image / Video Preview Canvas */}
          <div className="editor-canvas-frame" ref={canvasFrameRef}>
            <img
              className="editor-canvas-img"
              src={
                subMode === 'crop' && asset.originalThumbnailUrl
                  ? asset.originalThumbnailUrl
                  : fullMediaUrl(asset)
              }
              alt={asset.title}
            />

            {asset.upscaling && (
              <div className="upscaling-aurora">
                <div className="aurora-pill">
                  <MaterialIcon name="hd" size={16} style={{ color: '#34d399' }} />
                  <span>
                    {asset.upscaleStage === '排队中…'
                      ? 'SeedVR2 排队中…'
                      : `${asset.upscaleStage || 'SeedVR2 高清放大中…'} ${asset.upscaleProgress ?? 0}%`}
                  </span>
                </div>
              </div>
            )}

            {/* Brush Mask Overlay in Edit Mode */}
            {subMode === 'edit' && (
              <svg
                viewBox="0 0 100 100"
                preserveAspectRatio="none"
                onPointerDown={handleBrushDown}
                onPointerMove={handleBrushMove}
                onPointerUp={handleBrushUp}
                style={{
                  position: 'absolute',
                  inset: 0,
                  width: '100%',
                  height: '100%',
                  cursor: 'crosshair',
                }}
              >
                {brushPaths.map((d, i) => (
                  <path
                    key={i}
                    d={d}
                    fill="none"
                    stroke="rgba(168, 199, 250, 0.55)"
                    strokeWidth="6"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                ))}
              </svg>
            )}

            {/* Interactive Crop Frame in Crop Mode */}
            {subMode === 'crop' && (
              <div
                className="crop-overlay-box"
                onPointerDown={(e) => startCropDrag(e, 'move')}
                style={{
                  left: `${cropRect.x}%`,
                  top: `${cropRect.y}%`,
                  width: `${cropRect.w}%`,
                  height: `${cropRect.h}%`,
                }}
              >
                {(
                  [
                    { dir: 'nw', style: { top: -6, left: -6, cursor: 'nwse-resize' } },
                    { dir: 'ne', style: { top: -6, right: -6, cursor: 'nesw-resize' } },
                    { dir: 'sw', style: { bottom: -6, left: -6, cursor: 'nesw-resize' } },
                    { dir: 'se', style: { bottom: -6, right: -6, cursor: 'nwse-resize' } },
                    { dir: 'n', style: { top: -6, left: '50%', transform: 'translateX(-50%)', cursor: 'ns-resize' } },
                    { dir: 's', style: { bottom: -6, left: '50%', transform: 'translateX(-50%)', cursor: 'ns-resize' } },
                    { dir: 'w', style: { left: -6, top: '50%', transform: 'translateY(-50%)', cursor: 'ew-resize' } },
                    { dir: 'e', style: { right: -6, top: '50%', transform: 'translateY(-50%)', cursor: 'ew-resize' } },
                  ] as const
                ).map((h) => (
                  <span
                    key={h.dir}
                    className="crop-handle"
                    style={h.style as React.CSSProperties}
                    onPointerDown={(e) => startCropDrag(e, h.dir)}
                  />
                ))}
                <div
                  style={{
                    position: 'absolute',
                    top: 6,
                    left: 8,
                    padding: '2px 7px',
                    borderRadius: 6,
                    background: 'rgba(0,0,0,0.72)',
                    fontSize: 11,
                    pointerEvents: 'none',
                  }}
                >
                  {Math.round(cropRect.w * 10)}×{Math.round(cropRect.h * 10)} px
                </div>
              </div>
            )}
          </div>

          {/* Bottom Action Controls by Sub-Mode */}
          {subMode === 'view' && (
            <div className="editor-bottom-actions">
              <button
                type="button"
                className="editor-action-pill"
                onClick={() => onSubModeChange('edit')}
              >
                <MaterialIcon name="edit" size={17} />
                <span>修改</span>
              </button>
              {asset.kind === 'image' && (
                <>
                  <button
                    type="button"
                    className="editor-action-pill"
                    onClick={() => {
                      if (onOpenCropModal) {
                        onOpenCropModal(asset.id);
                      } else {
                        onSubModeChange('crop');
                      }
                    }}
                  >
                    <MaterialIcon name="crop" size={17} style={{ color: '#fdd663' }} />
                    <span>裁切</span>
                  </button>
                  <button
                    type="button"
                    className={`editor-action-pill ${
                      asset.captionStatus === 'done' ? 'is-captioned' : ''
                    }`}
                    onClick={() => onOpenCaptionModal?.(asset.id)}
                  >
                    <MaterialIcon name="subtitles" size={17} style={{ color: '#a8c7fa' }} />
                    <span>
                      {asset.captionStatus === 'running'
                        ? '打标中…'
                        : asset.captionStatus === 'done'
                        ? '已打标'
                        : '打标'}
                    </span>
                  </button>
                  <button
                    type="button"
                    className={`editor-action-pill ${asset.upscaled ? 'is-upscaled' : ''}`}
                    onClick={() => onUpscaleAsset(asset.id)}
                  >
                    <MaterialIcon name="hd" size={17} style={{ color: '#81e6d9' }} />
                    <span>
                      {asset.upscaling
                        ? `${asset.upscaleStage || '放大中'} ${asset.upscaleProgress ?? 0}%`
                        : asset.upscaled
                        ? '已放大 HR'
                        : 'SeedVR2 放大'}
                    </span>
                  </button>
                </>
              )}
            </div>
          )}

          {subMode === 'edit' && (
            <div className="prompt-bar-anchor" style={{ bottom: 20 }}>
              <div className="base-prompt-box" style={{ maxWidth: 640 }}>
                <div className="prompt-main-row">
                  <button
                    type="button"
                    className="prompt-circle-btn"
                    title="退出修改"
                    onClick={() => {
                      setBrushPaths([]);
                      onSubModeChange('view');
                    }}
                  >
                    <MaterialIcon name="close" size={18} />
                  </button>
                  <input
                    className="prompt-textarea"
                    style={{ padding: '4px 6px' }}
                    placeholder="您想要更改什么？"
                    value={editPrompt}
                    onChange={(e) => setEditPrompt(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && editPrompt.trim()) {
                        onRunEdit(editPrompt.trim());
                        setEditPrompt('');
                        onSubModeChange('view');
                      }
                    }}
                  />
                  <span className="settings-trigger-pill">局部重绘 · 1K</span>
                  <button
                    type="button"
                    className={`prompt-submit-btn ${editPrompt.trim() ? 'ready' : ''}`}
                    onClick={() => {
                      if (!editPrompt.trim()) return;
                      onRunEdit(editPrompt.trim());
                      setEditPrompt('');
                      onSubModeChange('view');
                    }}
                  >
                    <MaterialIcon name="arrow_forward" size={18} />
                  </button>
                </div>
              </div>
            </div>
          )}

          {subMode === 'crop' && (
            <div
              style={{
                position: 'absolute',
                bottom: 24,
                display: 'flex',
                alignItems: 'center',
                gap: 6,
                padding: '6px 10px',
                borderRadius: 999,
                background: 'rgba(34,35,38,0.92)',
                backdropFilter: 'blur(24px)',
                border: '1px solid rgba(255,255,255,0.12)',
                flexWrap: 'wrap',
                justifyContent: 'center',
              }}
            >
              {(
                [
                  { id: 'free', label: '自由格式' },
                  { id: '1:1', label: '1:1' },
                  { id: '2:3', label: '2:3' },
                  { id: '3:4', label: '3:4' },
                  { id: '16:9', label: '16:9' },
                  { id: '9:16', label: '9:16' },
                ] as const
              ).map((p) => (
                <button
                  key={p.id}
                  type="button"
                  className={`segmented-btn ${cropPreset === p.id ? 'active' : ''}`}
                  style={{ borderRadius: 999, padding: '0 10px' }}
                  onClick={() => applyCropPreset(p.id)}
                >
                  {p.label}
                </button>
              ))}
              <div className="filter-divider" />
              {asset.originalThumbnailUrl && (
                <button
                  type="button"
                  style={{ padding: '0 10px', height: 30, fontSize: 12, color: '#fdd663' }}
                  onClick={() => {
                    onRestoreCrop(asset.id);
                    onSubModeChange('view');
                  }}
                >
                  还原原图
                </button>
              )}
              <button
                type="button"
                style={{ padding: '0 10px', height: 30, fontSize: 12 }}
                onClick={() => onSubModeChange('view')}
              >
                × 取消
              </button>
              <button
                type="button"
                className="editor-primary-pill"
                style={{ height: 30 }}
                onClick={() => {
                  onApplyCrop(asset.id, cropRect);
                  onSubModeChange('view');
                }}
              >
                → 应用裁切
              </button>
            </div>
          )}
        </div>

        {/* Right Tagging Sidebar */}
        <aside className="editor-tag-drawer" aria-label="图像打标">
          <div className="editor-tag-head">
            <div className="editor-tag-heading">图像打标</div>
            <div className="editor-tag-subtitle">
              描述性打标与指令性打标相互独立，可以同时保留。
            </div>
          </div>

          <section className="editor-tag-section" aria-label="描述性打标">
            <div className="editor-tag-section-head">
              <span className="editor-tag-label">
                <MaterialIcon
                  name="subtitles"
                  size={15}
                  style={{ color: '#a8c7fa' }}
                />
                <span>描述性打标</span>
              </span>
              <span
                className={`editor-tag-state${
                  asset.captionStatus === 'running' || descriptionDraft.trim()
                    ? ' is-done'
                    : ''
                }`}
              >
                {asset.captionStatus === 'running'
                  ? '打标中…'
                  : descriptionDraft.trim()
                    ? '已填写'
                    : '未填写'}
              </span>
            </div>
            <p className="editor-tag-help">
              客观描述素材画面内容，每张图像都可以填写；不会当作编辑指令使用。
            </p>
            <textarea
              className="editor-tag-textarea"
              aria-label="描述性打标"
              value={descriptionDraft}
              onChange={(e) => setDescriptionDraft(e.target.value)}
              onBlur={() => void saveDescriptionTag()}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
                  e.preventDefault();
                  void saveDescriptionTag();
                }
              }}
              placeholder="描述图像中的人物、场景、风格与细节…"
              spellCheck={false}
            />
            <div className="editor-tag-foot">
              <span className="editor-tag-count">
                {descriptionDraft.length} 字符
              </span>
              <div className="editor-tag-actions">
                {asset.kind === 'image' && onGenerateCaption && (
                  <button
                    type="button"
                    className="editor-tag-btn"
                    disabled={
                      tagSaving !== null || asset.captionStatus === 'running'
                    }
                    onClick={() => void generateDescriptiveTag()}
                    title="使用打标模型生成描述性打标"
                  >
                    <MaterialIcon name="auto_fix_high" size={14} />
                    <span>
                      {tagSaving === 'generate' ||
                      asset.captionStatus === 'running'
                        ? '生成中…'
                        : 'AI 生成'}
                    </span>
                  </button>
                )}
                <button
                  type="button"
                  className="editor-tag-btn primary"
                  disabled={
                    !onSaveDescription || !descriptionDirty || tagSaving !== null
                  }
                  onClick={() => void saveDescriptionTag()}
                >
                  {tagSaving === 'description' ? '保存中…' : '保存'}
                </button>
              </div>
            </div>
          </section>

          <section className="editor-tag-section" aria-label="指令性打标">
            <div className="editor-tag-section-head">
              <span className="editor-tag-label">
                <MaterialIcon
                  name="edit"
                  size={15}
                  style={{ color: '#fdd663' }}
                />
                <span>指令性打标</span>
              </span>
              <span
                className={`editor-tag-state${
                  i2iInstructions.some((item) =>
                    (
                      instructionDrafts[item.collectionId] ?? item.instruction
                    ).trim()
                  )
                    ? ' is-done'
                    : ''
                }`}
              >
                {i2iLoading
                  ? '读取中…'
                  : i2iInstructions.length > 0
                    ? `${i2iInstructions.length} 个数据集`
                    : '未关联'}
              </span>
            </div>
            <p className="editor-tag-help">
              这张图像作为 End 目标图关联的 I2I 数据集；每个数据集可分别填写引导 Start 源图的编辑指令。
            </p>
            {i2iLoading ? (
              <div className="editor-tag-empty">正在读取关联的 I2I 数据集…</div>
            ) : i2iInstructions.length === 0 ? (
              <div className="editor-tag-empty">
                该图像尚未关联为任何 I2I 数据集的 End 目标图。
              </div>
            ) : (
              i2iInstructions.map((item) => {
                const draft =
                  instructionDrafts[item.collectionId] ?? item.instruction;
                const dirty = draft !== item.instruction;
                const saving = savingInstructionId === item.collectionId;
                return (
                  <div
                    key={item.collectionId}
                    className="editor-tag-dataset"
                    data-collection-id={item.collectionId}
                  >
                    <div className="editor-tag-dataset-head">
                      <span
                        className="editor-tag-dataset-name"
                        title={item.collectionName}
                      >
                        <MaterialIcon
                          name="hub"
                          size={13}
                          style={{ color: '#fdd663' }}
                        />
                        <span>{item.collectionName}</span>
                      </span>
                      <span
                        className={`editor-tag-state${
                          draft.trim() ? ' is-done' : ''
                        }`}
                      >
                        {draft.trim() ? '已填写' : '未填写'}
                      </span>
                    </div>
                    <textarea
                      className="editor-tag-textarea editor-tag-textarea-sm"
                      aria-label={`指令性打标 · ${item.collectionName}`}
                      value={draft}
                      onChange={(e) =>
                        setInstructionDrafts((prev) => ({
                          ...prev,
                          [item.collectionId]: e.target.value,
                        }))
                      }
                      onBlur={() => void saveI2iInstructionTag(item)}
                      onKeyDown={(e) => {
                        if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
                          e.preventDefault();
                          void saveI2iInstructionTag(item);
                        }
                      }}
                      placeholder="例如：去除马赛克，保留原始光影与皮肤细节…"
                      spellCheck={false}
                    />
                    <div className="editor-tag-foot">
                      <span className="editor-tag-count">{draft.length} 字符</span>
                      <div className="editor-tag-actions">
                        <button
                          type="button"
                          className="editor-tag-btn primary"
                          disabled={
                            !onSaveI2iInstruction ||
                            !dirty ||
                            savingInstructionId !== null
                          }
                          onClick={() => void saveI2iInstructionTag(item)}
                        >
                          {saving ? '保存中…' : '保存'}
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </section>
        </aside>
      </div>
      )}
    </div>
  );
};
