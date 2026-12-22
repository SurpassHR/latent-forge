import React, { useEffect, useRef, useState } from 'react';
import { MaterialIcon } from './MaterialIcon';
import { AssetMaskEditor } from './AssetMaskEditor';
import type { CropBox, CropPreset, EditorSubMode, MediaAsset } from '../types/flow';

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
  onReusePrompt: (asset: MediaAsset) => void;
  onRunEdit: (prompt: string) => void;
  onUpscaleAsset: (id: string) => void;
  onApplyCrop: (id: string, box: CropBox) => void;
  onRestoreCrop: (id: string) => void;
  onOpenCropModal?: (id: string) => void;
  onOpenCaptionModal?: (id: string) => void;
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
  onReusePrompt,
  onRunEdit,
  onUpscaleAsset,
  onApplyCrop,
  onRestoreCrop,
  onOpenCropModal,
  onOpenCaptionModal,
  onApplyAssetMask,
  onCreateMaskedAsset,
}) => {
  const [title, setTitle] = useState(asset.title);
  const [infoOpen, setInfoOpen] = useState(false);
  const [historyVisible, setHistoryVisible] = useState(true);
  const [editPrompt, setEditPrompt] = useState('');
  const [cropPreset, setCropPreset] = useState<CropPreset>('free');
  const [cropRect, setCropRect] = useState<CropBox>({ x: 10, y: 10, w: 80, h: 80 });
  const [brushPaths, setBrushPaths] = useState<string[]>([]);
  const drawingRef = useRef(false);
  const currentPathRef = useRef('');
  const canvasFrameRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setTitle(asset.title);
    setBrushPaths([]);
    if (asset.cropBox) setCropRect(asset.cropBox);
    else setCropRect({ x: 10, y: 10, w: 80, h: 80 });
  }, [asset.id, asset.title, asset.cropBox]);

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

  const filmstrip = allAssets.filter((a) => !a.trashed && !a.generating).slice(0, 12);
  const ingredients = (asset.ingredientIds || [])
    .map((id) => allAssets.find((a) => a.id === id))
    .filter(Boolean) as MediaAsset[];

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
        <div className="editor-filmstrip" aria-label="项目媒体切换条">
          {filmstrip.map((item) => (
            <button
              key={item.id}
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
          <button
            type="button"
            className="editor-header-btn"
            onClick={() => setHistoryVisible((v) => !v)}
          >
            <MaterialIcon name="history" size={16} />
            <span>{historyVisible ? '隐藏历史记录' : '显示历史记录'}</span>
          </button>
          <button type="button" className="editor-primary-pill" onClick={onBack}>
            完成
          </button>
        </div>
      </div>

      {/* Main Editor Body */}
      {subMode === 'mask' ? (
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
                    onClick={() => onSubModeChange('mask')}
                  >
                    <MaterialIcon
                      name="blur_on"
                      size={17}
                      style={{ color: '#a8c7fa' }}
                    />
                    <span>打码</span>
                  </button>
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

        {/* Right History Drawer */}
        {historyVisible && (
          <aside className="editor-history-drawer" aria-label="历史记录">
            <div style={{ fontFamily: 'var(--font-display)', fontSize: 14, fontWeight: 500 }}>
              历史记录
            </div>
            <div
              style={{
                borderRadius: 12,
                overflow: 'hidden',
                border: '1px solid rgba(255,255,255,0.16)',
              }}
            >
              <img
                src={asset.thumbnailUrl}
                alt={asset.title}
                style={{ width: '100%', maxHeight: 170, objectFit: 'cover', display: 'block' }}
              />
            </div>

            {ingredients.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.55)' }}>参考素材</div>
                {ingredients.map((ing) => (
                  <button
                    key={ing.id}
                    type="button"
                    className="ingredient-chip"
                    onClick={() => onSelectAsset(ing.id)}
                  >
                    <img src={ing.thumbnailUrl} alt="" />
                    <span>{ing.title}</span>
                  </button>
                ))}
              </div>
            )}

            <div style={{ fontSize: 12.5, lineHeight: '18px', color: 'rgba(255,255,255,0.82)' }}>
              {asset.prompt || '已上传的原始素材文件。'}
            </div>

            <button
              type="button"
              style={{
                height: 32,
                borderRadius: 999,
                background: 'rgba(255,255,255,0.1)',
                fontSize: 12,
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                gap: 6,
              }}
              onClick={() => {
                onReusePrompt(asset);
                onBack();
              }}
            >
              <MaterialIcon name="keyboard_return" size={15} />
              <span>重复使用提示</span>
            </button>
          </aside>
        )}
      </div>
      )}
    </div>
  );
};
