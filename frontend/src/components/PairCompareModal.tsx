import React, { useEffect, useRef, useState } from 'react';
import type { MediaAsset } from '../types/flow';
import { MaterialIcon } from './MaterialIcon';

function fullMediaUrl(asset: MediaAsset): string {
  const raw = asset.thumbnailUrl || '';
  if (raw.startsWith('/media/')) {
    const qIdx = raw.indexOf('?');
    const path = qIdx >= 0 ? raw.slice(0, qIdx) : raw;
    const qs = qIdx >= 0 ? raw.slice(qIdx) : '';
    const stripped = path.replace(/\/thumb\/?$/, '');
    return `${stripped}${qs}`;
  }
  return raw;
}

function computeRatioDiffPct(startAsset: MediaAsset, endAsset: MediaAsset): number {
  const rA = Number(startAsset.numericRatio) || 1;
  const rB = Number(endAsset.numericRatio) || 1;
  const maxR = Math.max(rA, rB, 0.001);
  return Math.round((Math.abs(rA - rB) / maxR) * 1000) / 10;
}

export interface PairCompareModalProps {
  isPending?: boolean;
  backdropClassName?: string;
  pairNumber?: string;
  title?: string;
  subtitle?: string;
  leftLabel?: string;
  rightLabel?: string;
  hideRatioMeta?: boolean;
  singleImageOnly?: boolean;
  defaultCompareLayout?: 'slider' | 'side-by-side';
  readOnlyInstruction?: boolean;
  primaryActionLabel?: string;
  compareModeLabel?: string;
  onToggleCompareMode?: () => void;
  counterLabel?: string;
  onPrev?: () => void;
  onNext?: () => void;
  startAsset: MediaAsset;
  endAsset: MediaAsset;
  ratioDiffPct?: number;
  instruction: string;
  busy?: boolean;
  onClose: () => void;
  onSave: (instruction: string) => Promise<void> | void;
  onUnpair?: () => Promise<void> | void;
}

export const PairCompareModal: React.FC<PairCompareModalProps> = ({
  isPending = false,
  backdropClassName = '',
  pairNumber = '',
  title,
  subtitle,
  leftLabel = 'Start 原图',
  rightLabel = 'End 目标',
  hideRatioMeta = false,
  singleImageOnly = false,
  defaultCompareLayout = 'slider',
  readOnlyInstruction = false,
  primaryActionLabel,
  compareModeLabel,
  onToggleCompareMode,
  counterLabel,
  onPrev,
  onNext,
  startAsset,
  endAsset,
  ratioDiffPct,
  instruction,
  busy = false,
  onClose,
  onSave,
  onUnpair,
}) => {
  const [sliderPct, setSliderPct] = useState(50);
  const [flashStart, setFlashStart] = useState(false);
  const [compareLayout, setCompareLayout] = useState<'slider' | 'side-by-side'>(
    defaultCompareLayout
  );
  const [draftInstruction, setDraftInstruction] = useState(instruction);
  const compareStageRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setCompareLayout(defaultCompareLayout);
  }, [defaultCompareLayout]);

  useEffect(() => {
    setDraftInstruction(instruction || '');
    setSliderPct(50);
    setFlashStart(false);
  }, [instruction, startAsset.id, endAsset.id, pairNumber]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      onClose();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [onClose]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName;
      const isEditing =
        tag === 'INPUT' || tag === 'TEXTAREA' || target?.isContentEditable === true;

      if (isEditing) return;

      if (e.key === 'ArrowLeft' && onPrev) {
        e.preventDefault();
        onPrev();
        return;
      }
      if (e.key === 'ArrowRight' && onNext) {
        e.preventDefault();
        onNext();
        return;
      }

      if (e.code === 'Space' && !singleImageOnly && compareLayout === 'slider') {
        e.preventDefault();
        setFlashStart(true);
      }
    };

    const onKeyUp = (e: KeyboardEvent) => {
      if (e.code === 'Space' && !singleImageOnly && compareLayout === 'slider') {
        setFlashStart(false);
      }
    };

    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('keyup', onKeyUp);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
    };
  }, [onClose, onPrev, onNext, singleImageOnly, compareLayout]);

  const updateSliderFromPointer = (clientX: number) => {
    const el = compareStageRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0) return;
    const pct = Math.max(0, Math.min(100, ((clientX - rect.left) / rect.width) * 100));
    setSliderPct(pct);
  };

  const resolvedDiffPct = ratioDiffPct ?? computeRatioDiffPct(startAsset, endAsset);

  return (
    <div
      className={`flow-modal-backdrop${backdropClassName ? ` ${backdropClassName}` : ''}`}
      onClick={onClose}
    >
      <div
        className="flow-modal-card pairing-compare-modal"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="pairing-compare-head">
          <div>
            <div className="pairing-compare-title">
              {title || (isPending ? '确认配对 · 对比与指令' : `配对对比 · #${pairNumber}`)}
            </div>
            <div className="pairing-compare-sub">
              {subtitle || `${startAsset.title} → ${endAsset.title}`}
            </div>
          </div>
          <div className="pairing-compare-head-actions">
            {(onPrev || onNext) && (
              <>
                <button
                  type="button"
                  className="mini-icon-btn"
                  aria-label="上一张"
                  disabled={!onPrev}
                  onClick={onPrev}
                >
                  <MaterialIcon name="chevron_left" size={18} />
                </button>
                {counterLabel && (
                  <span style={{ fontSize: 12, color: 'rgba(255,255,255,0.68)', minWidth: 36, textAlign: 'center' }}>
                    {counterLabel}
                  </span>
                )}
                <button
                  type="button"
                  className="mini-icon-btn"
                  aria-label="下一张"
                  disabled={!onNext}
                  onClick={onNext}
                >
                  <MaterialIcon name="chevron_right" size={18} />
                </button>
              </>
            )}
            {onToggleCompareMode && compareModeLabel && (
              <button
                type="button"
                className="pairing-btn"
                onClick={onToggleCompareMode}
              >
                {compareModeLabel}
              </button>
            )}
            {!singleImageOnly && (
              <div className="pairing-compare-layout-toggle" role="group" aria-label="对比模式">
                <button
                  type="button"
                  className={compareLayout === 'side-by-side' ? 'active' : ''}
                  onClick={() => {
                    setFlashStart(false);
                    setCompareLayout('side-by-side');
                  }}
                >
                  并排
                </button>
                <button
                  type="button"
                  className={compareLayout === 'slider' ? 'active' : ''}
                  onClick={() => setCompareLayout('slider')}
                >
                  滑块
                </button>
              </div>
            )}
            {!singleImageOnly && compareLayout === 'slider' && (
              <button
                type="button"
                className="pairing-btn"
                onPointerDown={(e) => {
                  e.preventDefault();
                  setFlashStart(true);
                }}
                onPointerUp={() => setFlashStart(false)}
                onPointerLeave={() => setFlashStart(false)}
                onPointerCancel={() => setFlashStart(false)}
              >
                按住看原图 (Space)
              </button>
            )}
            {!isPending && onUnpair && (
              <button
                type="button"
                className="pairing-btn"
                disabled={busy}
                onClick={onUnpair}
              >
                拆开此对
              </button>
            )}
            <button
              type="button"
              className="mini-icon-btn"
              aria-label="关闭"
              onClick={onClose}
            >
              <MaterialIcon name="close" size={18} />
            </button>
          </div>
        </div>

        <div
          ref={compareStageRef}
          className="pairing-compare-stage"
          style={singleImageOnly || compareLayout === 'side-by-side' ? { cursor: 'default' } : undefined}
          onPointerDown={(e) => {
            if (singleImageOnly || compareLayout === 'side-by-side') return;
            e.currentTarget.setPointerCapture(e.pointerId);
            updateSliderFromPointer(e.clientX);
          }}
          onPointerMove={(e) => {
            if (!singleImageOnly && compareLayout === 'slider' && e.buttons === 1) {
              updateSliderFromPointer(e.clientX);
            }
          }}
        >
          {!singleImageOnly && compareLayout === 'side-by-side' ? (
            <div className="pairing-compare-side-by-side">
              <div className="pairing-compare-pane">
                <img
                  src={fullMediaUrl(startAsset)}
                  alt={startAsset.title}
                  draggable={false}
                />
                <span className="pairing-compare-pill left">{leftLabel}</span>
              </div>
              <div className="pairing-compare-pane">
                <img
                  src={fullMediaUrl(endAsset)}
                  alt={endAsset.title}
                  draggable={false}
                />
                <span className="pairing-compare-pill right">{rightLabel}</span>
              </div>
            </div>
          ) : (
            <>
              <img
                src={fullMediaUrl(endAsset)}
                alt={endAsset.title}
                className="pairing-compare-img"
                draggable={false}
              />
              {!singleImageOnly && (
                <>
                  <div
                    className="pairing-compare-start-layer"
                    style={{
                      clipPath: `inset(0 ${100 - (flashStart ? 100 : sliderPct)}% 0 0)`,
                    }}
                  >
                    <img
                      src={fullMediaUrl(startAsset)}
                      alt={startAsset.title}
                      className="pairing-compare-img"
                      draggable={false}
                    />
                  </div>
                  <span className="pairing-compare-pill left">
                    {flashStart ? `${leftLabel}（闪切中）` : leftLabel}
                  </span>
                </>
              )}
              <span className="pairing-compare-pill right">{rightLabel}</span>
              {!singleImageOnly && !flashStart && (
                <div className="pairing-compare-divider" style={{ left: `${sliderPct}%` }}>
                  <div className="pairing-compare-knob">↔</div>
                </div>
              )}
            </>
          )}
        </div>

        <div className="pairing-compare-footer">
          <div className="pairing-compare-hint">
            <span>
              {singleImageOnly
                ? '使用 ← / → 切换采样图，Esc 关闭'
                : compareLayout === 'side-by-side'
                  ? `左右并排对比原图与输出，点击上方「滑块」可切换重叠对比；${(onPrev || onNext) ? '支持 ← / → 切换，' : ''}Esc 关闭`
                  : isPending
                    ? `拖动滑块或按住 Space 对比，确认无误后点「确认配对」；直接关闭不会配对${(onPrev || onNext) ? '；← / → 切换' : ''}`
                    : `拖动滑块或按住 Space 原地闪切对比${(onPrev || onNext) ? '；← / → 切换上一对 / 下一对，Esc 关闭' : ''}`}
            </span>
            {!hideRatioMeta && (
              <span>
                比例差 {resolvedDiffPct}% · {startAsset.dimensions || ''} /{' '}
                {endAsset.dimensions || ''}
              </span>
            )}
          </div>
          <div className="pairing-compare-inst-row">
            <input
              type="text"
              autoFocus={!readOnlyInstruction}
              readOnly={readOnlyInstruction}
              className="pairing-compare-input"
              value={draftInstruction}
              onChange={(e) => {
                if (!readOnlyInstruction) setDraftInstruction(e.target.value);
              }}
              onKeyDown={(e) => {
                if (!readOnlyInstruction && e.key === 'Enter' && !busy) {
                  onSave(draftInstruction);
                }
              }}
              placeholder={
                readOnlyInstruction
                  ? '该采样图未记录 Prompt / 编辑指令'
                  : '输入编辑指令（留空则导出时回退到 End 图打标内容）…'
              }
            />
            {isPending && (
              <button
                type="button"
                className="pairing-btn"
                style={{ height: 36 }}
                onClick={onClose}
              >
                取消
              </button>
            )}
            <button
              type="button"
              className="editor-primary-pill"
              style={{ height: 36, padding: '0 16px', fontSize: 12.5 }}
              disabled={busy}
              onClick={() => onSave(draftInstruction)}
            >
              {primaryActionLabel || (isPending ? '确认配对' : '保存指令')}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
