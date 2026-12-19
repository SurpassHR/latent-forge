import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { CropBox, MediaAsset } from '../types/flow';
import { MaterialIcon } from './MaterialIcon';

type ModalCropPreset =
  | 'free'
  | 'original'
  | 'nearest'
  | '1:1'
  | '4:3'
  | '3:4'
  | '3:2'
  | '2:3'
  | '16:9'
  | '9:16';

const ASPECT_TABLE: Array<{ id: string; ratio: number }> = [
  { id: '8:1', ratio: 8 },
  { id: '4:1', ratio: 4 },
  { id: '21:9', ratio: 21 / 9 },
  { id: '2:1', ratio: 2 },
  { id: '16:9', ratio: 16 / 9 },
  { id: '3:2', ratio: 3 / 2 },
  { id: '4:3', ratio: 4 / 3 },
  { id: '5:4', ratio: 5 / 4 },
  { id: '1:1', ratio: 1 },
  { id: '1:8', ratio: 1 / 8 },
  { id: '1:4', ratio: 1 / 4 },
  { id: '1:2', ratio: 1 / 2 },
  { id: '9:16', ratio: 9 / 16 },
  { id: '2:3', ratio: 2 / 3 },
  { id: '3:4', ratio: 3 / 4 },
  { id: '4:5', ratio: 4 / 5 },
];

export function findNearestAspect(w: number, h: number): { id: string; ratio: number } {
  if (!w || !h) return { id: '1:1', ratio: 1 };
  const src = w / h;
  let best = ASPECT_TABLE[0];
  let bestDist = Infinity;
  for (const entry of ASPECT_TABLE) {
    const dist = Math.abs(Math.log(src / entry.ratio));
    const tied = Math.abs(dist - bestDist) <= 1e-12;
    if (dist < bestDist - 1e-12 || (tied && entry.ratio > best.ratio)) {
      best = entry;
      bestDist = dist;
    }
  }
  return best;
}

const MODAL_PRESETS: Array<{ id: ModalCropPreset; label: string; ratio: number | null }> = [
  { id: 'free', label: '自由', ratio: null },
  { id: 'original', label: '原图', ratio: null },
  { id: 'nearest', label: '最接近', ratio: null },
  { id: '1:1', label: '1:1', ratio: 1 },
  { id: '4:3', label: '4:3', ratio: 4 / 3 },
  { id: '3:4', label: '3:4', ratio: 3 / 4 },
  { id: '3:2', label: '3:2', ratio: 3 / 2 },
  { id: '2:3', label: '2:3', ratio: 2 / 3 },
  { id: '16:9', label: '16:9', ratio: 16 / 9 },
  { id: '9:16', label: '9:16', ratio: 9 / 16 },
];

function computeCenteredAspectBox(natW: number, natH: number, targetRatio: number): CropBox {
  const srcRatio = natW / Math.max(1, natH);
  let wPct = 100;
  let hPct = 100;
  if (srcRatio >= targetRatio) {
    hPct = 100;
    wPct = ((natH * targetRatio) / natW) * 100;
  } else {
    wPct = 100;
    hPct = (natW / targetRatio / natH) * 100;
  }
  wPct = Math.max(8, Math.min(100, wPct));
  hPct = Math.max(8, Math.min(100, hPct));
  return {
    x: Number(((100 - wPct) / 2).toFixed(2)),
    y: Number(((100 - hPct) / 2).toFixed(2)),
    w: Number(wPct.toFixed(2)),
    h: Number(hPct.toFixed(2)),
  };
}

function formatRatio(w: number, h: number): string {
  if (!w || !h) return '—';
  const r = w / h;
  for (const entry of ASPECT_TABLE) {
    if (Math.abs(r - entry.ratio) / entry.ratio < 0.025) return entry.id;
  }
  return `${r.toFixed(2)}:1`;
}

function parseDims(dimensions?: string): { w: number; h: number } {
  const parts = (dimensions || '').split('x').map(Number);
  if (parts.length === 2 && parts[0] > 0 && parts[1] > 0) {
    return { w: parts[0], h: parts[1] };
  }
  return { w: 1024, h: 1024 };
}

interface CropModalProps {
  asset: MediaAsset | null;
  siblingAssets: MediaAsset[];
  onClose: () => void;
  onSelectAsset: (id: string) => void;
  onApplyCrop: (id: string, box: CropBox) => Promise<void> | void;
  onAutoCrop: (id: string) => Promise<void> | void;
  onRestoreCrop: (id: string) => void;
}

export const CropModal: React.FC<CropModalProps> = ({
  asset,
  siblingAssets,
  onClose,
  onSelectAsset,
  onApplyCrop,
  onAutoCrop,
  onRestoreCrop,
}) => {
  const [naturalSize, setNaturalSize] = useState<{ w: number; h: number }>({ w: 1024, h: 1024 });
  const [preset, setPreset] = useState<ModalCropPreset>('free');
  const [cropRect, setCropRect] = useState<CropBox>({ x: 8, y: 8, w: 84, h: 84 });
  const [saving, setSaving] = useState(false);
  const frameRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!asset) return;
    setNaturalSize(parseDims(asset.dimensions));
    setPreset('free');
    setCropRect(asset.cropBox ? { ...asset.cropBox } : { x: 8, y: 8, w: 84, h: 84 });
    setSaving(false);
  }, [asset?.id, asset?.cropBox, asset?.dimensions]);

  const currentIdx = asset ? siblingAssets.findIndex((a) => a.id === asset.id) : -1;

  const switchRelative = useCallback(
    (delta: number) => {
      if (siblingAssets.length <= 1 || currentIdx === -1) return;
      const next = siblingAssets[(currentIdx + delta + siblingAssets.length) % siblingAssets.length];
      if (next) onSelectAsset(next.id);
    },
    [currentIdx, onSelectAsset, siblingAssets]
  );

  const handlePresetClick = useCallback(
    (p: ModalCropPreset) => {
      setPreset(p);
      if (p === 'free') {
        setCropRect({ x: 8, y: 8, w: 84, h: 84 });
        return;
      }
      if (p === 'original') {
        setCropRect({ x: 0, y: 0, w: 100, h: 100 });
        return;
      }
      if (p === 'nearest') {
        const nearest = findNearestAspect(naturalSize.w, naturalSize.h);
        setCropRect(computeCenteredAspectBox(naturalSize.w, naturalSize.h, nearest.ratio));
        return;
      }
      const found = MODAL_PRESETS.find((item) => item.id === p);
      if (found?.ratio) {
        setCropRect(computeCenteredAspectBox(naturalSize.w, naturalSize.h, found.ratio));
      }
    },
    [naturalSize.h, naturalSize.w]
  );

  const handleApply = useCallback(async () => {
    if (!asset || saving) return;
    setSaving(true);
    try {
      await onApplyCrop(asset.id, cropRect);
      onClose();
    } finally {
      setSaving(false);
    }
  }, [asset, cropRect, onApplyCrop, onClose, saving]);

  useEffect(() => {
    if (!asset) return;
    const onEscape = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        handleApply();
      } else if (e.key.toLowerCase() === 'r') {
        handlePresetClick('free');
      } else if (e.key === 'ArrowLeft') {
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
  }, [asset, handleApply, handlePresetClick, onClose, switchRelative]);

  const activeLockedRatio = useMemo(() => {
    if (preset === 'free') return null;
    if (preset === 'original') return naturalSize.w / Math.max(1, naturalSize.h);
    if (preset === 'nearest') return findNearestAspect(naturalSize.w, naturalSize.h).ratio;
    return MODAL_PRESETS.find((item) => item.id === preset)?.ratio ?? null;
  }, [preset, naturalSize.h, naturalSize.w]);

  if (!asset) return null;

  const imgSrc =
    asset.originalThumbnailUrl ||
    (asset.thumbnailUrl.startsWith('/media/') ? `/media/${asset.id}` : asset.thumbnailUrl);

  type HandleDir = 'move' | 'nw' | 'ne' | 'sw' | 'se' | 'n' | 's' | 'w' | 'e';

  const startDrag = (e: React.PointerEvent, dir: HandleDir) => {
    e.preventDefault();
    e.stopPropagation();
    const frame = frameRef.current;
    if (!frame) return;
    const rect = frame.getBoundingClientRect();
    const startX = e.clientX;
    const startY = e.clientY;
    const init = { ...cropRect };
    const minPx = 24;
    const minW = Math.max(5, (minPx / Math.max(1, rect.width)) * 100);
    const minH = Math.max(5, (minPx / Math.max(1, rect.height)) * 100);
    const pctRatio =
      activeLockedRatio !== null
        ? activeLockedRatio * (naturalSize.h / Math.max(1, naturalSize.w))
        : null;

    const onMove = (ev: PointerEvent) => {
      const dxPct = ((ev.clientX - startX) / Math.max(1, rect.width)) * 100;
      const dyPct = ((ev.clientY - startY) / Math.max(1, rect.height)) * 100;

      if (dir === 'move') {
        const nx = Math.max(0, Math.min(100 - init.w, init.x + dxPct));
        const ny = Math.max(0, Math.min(100 - init.h, init.y + dyPct));
        setCropRect({ ...init, x: Number(nx.toFixed(2)), y: Number(ny.toFixed(2)) });
        return;
      }

      if (pctRatio === null) {
        let { x, y, w, h } = init;
        if (dir.includes('w')) {
          const maxLeft = init.x + init.w - minW;
          x = Math.max(0, Math.min(maxLeft, init.x + dxPct));
          w = init.w - (x - init.x);
        }
        if (dir.includes('e')) {
          w = Math.max(minW, Math.min(100 - init.x, init.w + dxPct));
        }
        if (dir.includes('n')) {
          const maxTop = init.y + init.h - minH;
          y = Math.max(0, Math.min(maxTop, init.y + dyPct));
          h = init.h - (y - init.y);
        }
        if (dir.includes('s')) {
          h = Math.max(minH, Math.min(100 - init.y, init.h + dyPct));
        }
        setCropRect({
          x: Number(x.toFixed(2)),
          y: Number(y.toFixed(2)),
          w: Number(w.toFixed(2)),
          h: Number(h.toFixed(2)),
        });
        return;
      }

      const isLeft = dir.includes('w');
      const isTop = dir.includes('n');
      const ax = isLeft ? init.x + init.w : init.x;
      const ay = isTop ? init.y + init.h : init.y;

      if (dir === 'n' || dir === 's') {
        const maxH = isTop ? ay : 100 - ay;
        const candH = isTop ? init.h - dyPct : init.h + dyPct;
        const cx = init.x + init.w / 2;
        const maxHalfW = Math.min(cx, 100 - cx);
        const hUpper = Math.min(maxH, (maxHalfW * 2) / pctRatio);
        const hLower = Math.max(minH, minW / pctRatio);
        const h = Math.max(hLower, Math.min(hUpper, candH));
        const w = h * pctRatio;
        const y = isTop ? ay - h : ay;
        const x = cx - w / 2;
        setCropRect({
          x: Number(x.toFixed(2)),
          y: Number(y.toFixed(2)),
          w: Number(w.toFixed(2)),
          h: Number(h.toFixed(2)),
        });
        return;
      }

      if (dir === 'w' || dir === 'e') {
        const maxW = isLeft ? ax : 100 - ax;
        const candW = isLeft ? init.w - dxPct : init.w + dxPct;
        const cy = init.y + init.h / 2;
        const maxHalfH = Math.min(cy, 100 - cy);
        const wUpper = Math.min(maxW, maxHalfH * 2 * pctRatio);
        const wLower = Math.max(minW, minH * pctRatio);
        const w = Math.max(wLower, Math.min(wUpper, candW));
        const h = w / pctRatio;
        const x = isLeft ? ax - w : ax;
        const y = cy - h / 2;
        setCropRect({
          x: Number(x.toFixed(2)),
          y: Number(y.toFixed(2)),
          w: Number(w.toFixed(2)),
          h: Number(h.toFixed(2)),
        });
        return;
      }

      const maxW = isLeft ? ax : 100 - ax;
      const maxH = isTop ? ay : 100 - ay;
      const candW = isLeft ? init.w - dxPct : init.w + dxPct;
      const candH = isTop ? init.h - dyPct : init.h + dyPct;
      const driverW = Math.abs(dxPct) >= Math.abs(dyPct) * pctRatio ? candW : candH * pctRatio;
      const wUpper = Math.min(maxW, maxH * pctRatio);
      const wLower = Math.max(minW, minH * pctRatio);
      const w = Math.max(wLower, Math.min(wUpper, driverW));
      const h = w / pctRatio;
      const x = isLeft ? ax - w : ax;
      const y = isTop ? ay - h : ay;
      setCropRect({
        x: Number(x.toFixed(2)),
        y: Number(y.toFixed(2)),
        w: Number(w.toFixed(2)),
        h: Number(h.toFixed(2)),
      });
    };

    const onUp = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  };

  const realW = Math.max(1, Math.round((cropRect.w / 100) * naturalSize.w));
  const realH = Math.max(1, Math.round((cropRect.h / 100) * naturalSize.h));
  const realRatioLabel = formatRatio(realW, realH);
  const nearestPreset = findNearestAspect(naturalSize.w, naturalSize.h);

  return (
    <div className="flow-modal-backdrop" onClick={onClose}>
      <div
        className="flow-modal-card crop-modal-card"
        role="dialog"
        aria-modal="true"
        aria-label={`裁切图片 ${asset.title}`}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="crop-modal-header">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
            <MaterialIcon name="crop" size={19} style={{ color: '#fdd663', flexShrink: 0 }} />
            <span
              style={{
                fontFamily: 'var(--font-display)',
                fontSize: 15.5,
                fontWeight: 500,
                whiteSpace: 'nowrap',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                maxWidth: 280,
              }}
              title={asset.title}
            >
              {asset.title}
            </span>
            <span className="forge-micro-badge">
              原图 {naturalSize.w}×{naturalSize.h}
            </span>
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

        {/* Shrink-wrapped Image Crop Stage (Zero Black Bars, Zero Caption Panel) */}
        <div className="crop-modal-stage">
          <div className="crop-stage-frame" ref={frameRef}>
            <img
              className="crop-modal-img"
              src={imgSrc}
              alt={asset.title}
              draggable={false}
              onLoad={(e) => {
                const img = e.currentTarget;
                if (img.naturalWidth && img.naturalHeight) {
                  setNaturalSize({ w: img.naturalWidth, h: img.naturalHeight });
                }
              }}
            />

            <div className="crop-scrim-clip" aria-hidden="true">
              <div
                className="crop-scrim-hole"
                style={{
                  left: `${cropRect.x}%`,
                  top: `${cropRect.y}%`,
                  width: `${cropRect.w}%`,
                  height: `${cropRect.h}%`,
                }}
              />
            </div>

            <div
              className="crop-box"
              onPointerDown={(e) => startDrag(e, 'move')}
              style={{
                left: `${cropRect.x}%`,
                top: `${cropRect.y}%`,
                width: `${cropRect.w}%`,
                height: `${cropRect.h}%`,
              }}
            >
              <div className="crop-grid" aria-hidden="true">
                <span className="grid-v1" />
                <span className="grid-v2" />
                <span className="grid-h1" />
                <span className="grid-h2" />
              </div>

              <div className="crop-readout">
                {realW} × {realH} px · {realRatioLabel}
              </div>

              {(['nw', 'ne', 'sw', 'se'] as const).map((dir) => (
                <span
                  key={dir}
                  className={`crop-corner corner-${dir}`}
                  onPointerDown={(e) => startDrag(e, dir)}
                />
              ))}

              {(['n', 's', 'w', 'e'] as const).map((dir) => (
                <span
                  key={dir}
                  className={`crop-edge edge-${dir}`}
                  onPointerDown={(e) => startDrag(e, dir)}
                />
              ))}
            </div>
          </div>
        </div>

        {/* Bottom Controls */}
        <div className="crop-modal-footer">
          <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexWrap: 'wrap' }}>
            {MODAL_PRESETS.map((p) => (
              <button
                key={p.id}
                type="button"
                className={`segmented-btn ${preset === p.id ? 'active' : ''}`}
                style={{ borderRadius: 999, padding: '0 9px', height: 28, fontSize: 12 }}
                onClick={() => handlePresetClick(p.id)}
              >
                {p.id === 'nearest' ? `最接近 (${nearestPreset.id})` : p.label}
              </button>
            ))}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginLeft: 'auto' }}>
            <button
              type="button"
              style={{ height: 30, padding: '0 10px', borderRadius: 999, background: 'rgba(255,255,255,0.08)', fontSize: 12 }}
              onClick={async () => {
                setSaving(true);
                try {
                  await onAutoCrop(asset.id);
                  onClose();
                } finally {
                  setSaving(false);
                }
              }}
            >
              自动裁切 ({nearestPreset.id})
            </button>
            {(asset.originalThumbnailUrl || asset.cropBox) && (
              <button
                type="button"
                style={{ height: 30, padding: '0 10px', borderRadius: 999, background: 'rgba(253,214,99,0.14)', fontSize: 12, color: '#fdd663' }}
                onClick={() => {
                  onRestoreCrop(asset.id);
                  onClose();
                }}
              >
                还原原图
              </button>
            )}
            <button
              type="button"
              style={{ height: 30, padding: '0 10px', fontSize: 12, color: 'rgba(255,255,255,0.75)' }}
              onClick={onClose}
            >
              取消
            </button>
            <button
              type="button"
              className="editor-primary-pill"
              style={{ height: 32 }}
              disabled={saving}
              onClick={handleApply}
            >
              {saving ? '处理中…' : '应用裁切'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
