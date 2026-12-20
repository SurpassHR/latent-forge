import { useCallback, useRef, useState } from 'react';
import type { MarqueeState } from '../types/flow';

export interface UseMarqueeSelectionOptions {
  /** 滚动容器 ref */
  containerRef: React.RefObject<HTMLElement | null>;
  /** 当前已选 ID 列表 */
  selectedIds: string[];
  /** 选择变更回调 */
  onSelect: (ids: string[]) => void;
  /** 碰撞检测时查询的 DOM selector，默认 '[data-selectable-id]' */
  selectableSelector?: string;
  /** 忽略 marquee 启动的 CSS selector 列表 */
  ignoreSelectors?: string[];
  /** 拖拽移动阈值（px），超过才视为 marquee，默认 4 */
  moveThreshold?: number;
  /** 是否启用边缘 auto-scroll（WorkspaceCanvas 需要） */
  autoScroll?: boolean;
  /** marquee 结束后是否抑制下一次 click */
  suppressClickAfterMarquee?: boolean;
}

export interface UseMarqueeSelectionReturn {
  /** marquee 状态，用于渲染选择矩形 overlay */
  marquee: MarqueeState;
  /** 绑定到容器的 onPointerDown handler */
  onPointerDown: (e: React.PointerEvent) => void;
  /** ref: 是否应抑制下一次 click（marquee 刚结束时为 true） */
  suppressNextClickRef: React.RefObject<boolean>;
}

const IDLE_MARQUEE: MarqueeState = {
  active: false,
  startX: 0,
  startY: 0,
  currentX: 0,
  currentY: 0,
  additive: false,
};

const DEFAULT_IGNORE_SELECTORS = ['button', 'input', 'textarea', '[data-no-marquee]'];

export function useMarqueeSelection(
  options: UseMarqueeSelectionOptions
): UseMarqueeSelectionReturn {
  const {
    containerRef,
    selectedIds,
    onSelect,
    selectableSelector = '[data-selectable-id]',
    ignoreSelectors = DEFAULT_IGNORE_SELECTORS,
    moveThreshold = 4,
    autoScroll = false,
    suppressClickAfterMarquee = true,
  } = options;

  const [marquee, setMarquee] = useState<MarqueeState>(IDLE_MARQUEE);
  const initialSelectedBeforeMarquee = useRef<string[]>([]);
  const suppressNextClickRef = useRef(false);

  // Keep latest values so pointer listeners registered on pointerdown stay fresh
  // without re-subscribing during a drag.
  const latest = useRef({ selectedIds, onSelect });
  latest.current = { selectedIds, onSelect };

  const onPointerDown = useCallback(
    (e: React.PointerEvent) => {
      if (e.button !== 0) return;
      const target = e.target as HTMLElement;
      if (target.closest('[data-tile-root]')) return;
      if (ignoreSelectors.some((selector) => target.closest(selector))) return;

      const container = containerRef.current;
      if (!container) return;

      const additive = e.shiftKey || e.metaKey || e.ctrlKey;
      initialSelectedBeforeMarquee.current = additive ? [...latest.current.selectedIds] : [];
      const initRect = container.getBoundingClientRect();
      const startContentX = e.clientX - initRect.left + container.scrollLeft;
      const startContentY = e.clientY - initRect.top + container.scrollTop;
      let lastClientX = e.clientX;
      let lastClientY = e.clientY;
      let moved = false;
      let dragging = true;
      let rafId: number | null = null;

      const computeMarqueeIntersections = (
        cLeft: number,
        cTop: number,
        cRight: number,
        cBottom: number,
        additiveNow: boolean
      ) => {
        const cRect = container.getBoundingClientRect();
        const left = Math.min(cLeft, cRight);
        const right = Math.max(cLeft, cRight);
        const top = Math.min(cTop, cBottom);
        const bottom = Math.max(cTop, cBottom);

        const tiles = container.querySelectorAll<HTMLElement>(selectableSelector);
        const hitIds: string[] = [];
        tiles.forEach((el) => {
          const id = el.dataset.selectableId;
          if (!id) return;
          const r = el.getBoundingClientRect();
          const elLeft = r.left - cRect.left + container.scrollLeft;
          const elRight = r.right - cRect.left + container.scrollLeft;
          const elTop = r.top - cRect.top + container.scrollTop;
          const elBottom = r.bottom - cRect.top + container.scrollTop;
          const intersects = !(
            elRight < left ||
            elLeft > right ||
            elBottom < top ||
            elTop > bottom
          );
          if (intersects) hitIds.push(id);
        });

        const uniqueHitIds = Array.from(new Set(hitIds));
        if (additiveNow) {
          const merged = Array.from(
            new Set([...initialSelectedBeforeMarquee.current, ...uniqueHitIds])
          );
          latest.current.onSelect(merged);
        } else {
          latest.current.onSelect(uniqueHitIds);
        }
      };

      const updateMarquee = () => {
        const cRect = container.getBoundingClientRect();
        const curContentX = lastClientX - cRect.left + container.scrollLeft;
        const curContentY = lastClientY - cRect.top + container.scrollTop;
        if (
          !moved &&
          Math.hypot(curContentX - startContentX, curContentY - startContentY) >
            moveThreshold
        ) {
          moved = true;
        }

        const anchorViewX = startContentX - container.scrollLeft + cRect.left;
        const anchorViewY = startContentY - container.scrollTop + cRect.top;
        const visLeft = Math.max(cRect.left, Math.min(anchorViewX, lastClientX));
        const visRight = Math.min(cRect.right, Math.max(anchorViewX, lastClientX));
        const visTop = Math.max(cRect.top, Math.min(anchorViewY, lastClientY));
        const visBottom = Math.min(cRect.bottom, Math.max(anchorViewY, lastClientY));

        setMarquee({
          active: moved,
          startX: visLeft,
          startY: visTop,
          currentX: visRight,
          currentY: visBottom,
          additive,
        });

        if (moved) {
          computeMarqueeIntersections(
            startContentX,
            startContentY,
            curContentX,
            curContentY,
            additive
          );
        }
      };

      const stepAutoScroll = () => {
        if (!dragging) return;
        if (moved) {
          const cRect = container.getBoundingClientRect();
          let delta = 0;
          if (lastClientY < cRect.top + 56) {
            delta = -Math.ceil(((cRect.top + 56 - lastClientY) / 56) * 18) - 4;
          } else if (lastClientY > cRect.bottom - 100) {
            delta = Math.ceil(((lastClientY - (cRect.bottom - 100)) / 100) * 18) + 4;
          }
          if (delta !== 0) {
            const prevTop = container.scrollTop;
            container.scrollTop += delta;
            if (container.scrollTop !== prevTop) {
              updateMarquee();
            }
          }
        }
        rafId = window.requestAnimationFrame(stepAutoScroll);
      };

      const onMove = (ev: PointerEvent) => {
        lastClientX = ev.clientX;
        lastClientY = ev.clientY;
        updateMarquee();
      };

      const onScroll = () => {
        if (dragging && moved) {
          updateMarquee();
        }
      };

      const onUp = () => {
        dragging = false;
        if (rafId !== null) {
          window.cancelAnimationFrame(rafId);
          rafId = null;
        }
        setMarquee((prev) => ({ ...prev, active: false }));
        if (moved) {
          if (suppressClickAfterMarquee) {
            suppressNextClickRef.current = true;
            window.setTimeout(() => {
              suppressNextClickRef.current = false;
            }, 0);
          }
        } else if (!additive) {
          latest.current.onSelect([]);
        }
        window.removeEventListener('pointermove', onMove);
        container.removeEventListener('scroll', onScroll);
        window.removeEventListener('pointerup', onUp);
        window.removeEventListener('pointercancel', onUp);
        window.removeEventListener('blur', onUp);
      };

      window.addEventListener('pointermove', onMove);
      container.addEventListener('scroll', onScroll, { passive: true });
      window.addEventListener('pointerup', onUp);
      window.addEventListener('pointercancel', onUp);
      window.addEventListener('blur', onUp);
      if (autoScroll) {
        rafId = window.requestAnimationFrame(stepAutoScroll);
      }
    },
    [
      containerRef,
      ignoreSelectors,
      moveThreshold,
      selectableSelector,
      autoScroll,
      suppressClickAfterMarquee,
    ]
  );

  return { marquee, onPointerDown, suppressNextClickRef };
}
