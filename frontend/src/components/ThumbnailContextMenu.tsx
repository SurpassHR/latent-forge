import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import styles from './ThumbnailContextMenu.module.css';

export interface ContextMenuItem {
  id: string;
  label: ReactNode;
  onSelect: () => void;
  disabled?: boolean;
  title?: string;
}

export interface ThumbnailContextMenuProps {
  open: boolean;
  x: number;
  y: number;
  items: ContextMenuItem[];
  label?: string;
  onClose: () => void;
}

const EDGE_GAP = 8;
const FALLBACK_WIDTH = 168;
const FALLBACK_ROW_HEIGHT = 34;

export function clampMenuPosition(
  x: number,
  y: number,
  width: number,
  height: number,
  viewportWidth: number,
  viewportHeight: number,
): { left: number; top: number } {
  const maxLeft = Math.max(EDGE_GAP, viewportWidth - width - EDGE_GAP);
  const maxTop = Math.max(EDGE_GAP, viewportHeight - height - EDGE_GAP);
  return {
    left: Math.max(EDGE_GAP, Math.min(x, maxLeft)),
    top: Math.max(EDGE_GAP, Math.min(y, maxTop)),
  };
}

/** Shared portal context menu for thumbnail actions and blank-area paste actions. */
export function ThumbnailContextMenu({
  open,
  x,
  y,
  items,
  label = '图片操作',
  onClose,
}: ThumbnailContextMenuProps) {
  const menuRef = useRef<HTMLDivElement>(null);
  const [measured, setMeasured] = useState({ width: 0, height: 0 });

  useLayoutEffect(() => {
    if (!open || !menuRef.current) {
      setMeasured({ width: 0, height: 0 });
      return;
    }
    const rect = menuRef.current.getBoundingClientRect();
    const width = rect.width || FALLBACK_WIDTH;
    const height = rect.height || Math.max(1, items.length) * FALLBACK_ROW_HEIGHT + 10;
    if (width !== measured.width || height !== measured.height) {
      setMeasured({ width, height });
    }
  }, [items.length, measured.height, measured.width, open]);

  useEffect(() => {
    if (!open) return;
    const closeOutside = (event: MouseEvent | TouchEvent) => {
      if (menuRef.current && event.target instanceof Node && menuRef.current.contains(event.target)) return;
      onClose();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopImmediatePropagation();
      onClose();
    };
    const closeOnViewportChange = () => onClose();
    document.addEventListener('mousedown', closeOutside, true);
    document.addEventListener('touchstart', closeOutside, true);
    document.addEventListener('contextmenu', closeOutside, true);
    document.addEventListener('keydown', onKeyDown, true);
    window.addEventListener('resize', closeOnViewportChange);
    window.addEventListener('blur', closeOnViewportChange);
    return () => {
      document.removeEventListener('mousedown', closeOutside, true);
      document.removeEventListener('touchstart', closeOutside, true);
      document.removeEventListener('contextmenu', closeOutside, true);
      document.removeEventListener('keydown', onKeyDown, true);
      window.removeEventListener('resize', closeOnViewportChange);
      window.removeEventListener('blur', closeOnViewportChange);
    };
  }, [onClose, open]);

  if (!open || typeof document === 'undefined') return null;

  const viewportWidth = typeof window !== 'undefined' ? window.innerWidth : 1024;
  const viewportHeight = typeof window !== 'undefined' ? window.innerHeight : 768;
  const width = measured.width || FALLBACK_WIDTH;
  const height = measured.height || Math.max(1, items.length) * FALLBACK_ROW_HEIGHT + 10;
  const position = clampMenuPosition(x, y, width, height, viewportWidth, viewportHeight);

  return createPortal(
    <div
      ref={menuRef}
      className={`${styles.menu} studio-portal`}
      role="menu"
      aria-label={label}
      style={{ left: position.left, top: position.top }}
      onClick={(event) => event.stopPropagation()}
      onMouseDown={(event) => event.stopPropagation()}
      onPointerDown={(event) => event.stopPropagation()}
      onContextMenu={(event) => {
        event.preventDefault();
        event.stopPropagation();
      }}
    >
      {items.map((item) => (
        <button
          key={item.id}
          type="button"
          role="menuitem"
          className={styles.item}
          disabled={item.disabled}
          aria-disabled={item.disabled ? 'true' : undefined}
          title={item.title}
          onClick={(event) => {
            event.stopPropagation();
            if (item.disabled) return;
            onClose();
            item.onSelect();
          }}
        >
          {item.label}
        </button>
      ))}
    </div>,
    document.body,
  );
}
