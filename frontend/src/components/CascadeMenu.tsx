import React, {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { MaterialIcon } from './MaterialIcon';

export interface CascadeMenuItem {
  id: string;
  label: string;
  children?: CascadeMenuItem[];
}

export interface CascadeMenuProps {
  value: string;
  onChange: (value: string) => void;
  items: CascadeMenuItem[];
  placeholder?: string;
  className?: string;
  ariaLabel?: string;
  disabled?: boolean;
  style?: React.CSSProperties;
  /** Optional override for the trigger text; defaults to the item's label path. */
  valueLabel?: string;
  /** Allow branch items to be selected while still expanding to reveal children. */
  selectableBranches?: boolean;
}

const PANEL_MARGIN = 8;
const ITEM_HEIGHT = 34;
const FIXED_VISIBLE_ROWS = 8;

interface FlatRow {
  item: CascadeMenuItem;
  depth: number;
  hasChildren: boolean;
  expanded: boolean;
  path: string;
}

function findLabelPath(items: CascadeMenuItem[], id: string): string[] | null {
  for (const item of items) {
    if (item.id === id) return [item.label];
    if (item.children?.length) {
      const childPath = findLabelPath(item.children, id);
      if (childPath) return [item.label, ...childPath];
    }
  }
  return null;
}

function collectLeafIds(items: CascadeMenuItem[]): string[] {
  const result: string[] = [];
  const walk = (list: CascadeMenuItem[]) => {
    for (const item of list) {
      if (item.children?.length) walk(item.children);
      else result.push(item.id);
    }
  };
  walk(items);
  return result;
}

export const CascadeMenu: React.FC<CascadeMenuProps> = ({
  value,
  onChange,
  items,
  placeholder = '请选择',
  className = '',
  ariaLabel,
  disabled = false,
  style,
  valueLabel,
  selectableBranches = false,
}) => {
  const rootRef = useRef<HTMLSpanElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set());
  const [activeIndex, setActiveIndex] = useState(0);
  const [panelPos, setPanelPos] = useState<{
    left: number;
    width: number;
    top?: number;
    bottom?: number;
  } | null>(null);
  const [listMaxHeight, setListMaxHeight] = useState<number | undefined>(undefined);

  const selectedLabel = useMemo(() => {
    const path = findLabelPath(items, value);
    return path ? path.join(' / ') : '';
  }, [items, value]);
  const displayLabel = valueLabel ?? selectedLabel;

  const rows = useMemo<FlatRow[]>(() => {
    const result: FlatRow[] = [];
    const walk = (list: CascadeMenuItem[], depth: number, parentPath: string) => {
      for (const item of list) {
        const hasChildren = Boolean(item.children?.length);
        const expanded = expandedIds.has(item.id);
        const path = parentPath ? `${parentPath} / ${item.label}` : item.label;
        result.push({ item, depth, hasChildren, expanded, path });
        if (hasChildren && expanded) walk(item.children!, depth + 1, path);
      }
    };
    walk(items, 0, '');
    return result;
  }, [items, expandedIds]);

  const close = useCallback(() => {
    setOpen(false);
    setActiveIndex(0);
    setPanelPos(null);
    setListMaxHeight(undefined);
    triggerRef.current?.focus({ preventScroll: true });
  }, []);

  const openPanel = useCallback(() => {
    if (disabled) return;
    const initialExpanded = new Set<string>();
    const path = findLabelPath(items, value);
    if (path && path.length > 1) {
      let cursor: CascadeMenuItem[] = items;
      for (let i = 0; i < path.length - 1; i += 1) {
        const match = cursor.find((item) => item.label === path[i]);
        if (!match) break;
        initialExpanded.add(match.id);
        cursor = match.children || [];
      }
    }
    setExpandedIds(initialExpanded);
    setOpen(true);
    const selectedIndex = rows.findIndex((row) => row.item.id === value);
    setActiveIndex(selectedIndex >= 0 ? selectedIndex : 0);
  }, [disabled, items, value]);

  useLayoutEffect(() => {
    if (!open || !rootRef.current) return;
    const measure = () => {
      const trigger = triggerRef.current;
      if (!trigger) return;
      const rect = trigger.getBoundingClientRect();
      const desiredHeight = ITEM_HEIGHT * FIXED_VISIBLE_ROWS + 12;
      const spaceBelow = window.innerHeight - rect.bottom - PANEL_MARGIN;
      const spaceAbove = rect.top - PANEL_MARGIN;
      const openUp = spaceBelow < desiredHeight + 72 && spaceAbove > spaceBelow;
      const available = openUp ? spaceAbove : spaceBelow;
      const panelHeight = Math.max(
        ITEM_HEIGHT * 3 + 12,
        Math.min(desiredHeight, available)
      );
      const width = Math.max(rect.width, 240);
      let left = rect.left;
      if (left + width > window.innerWidth - PANEL_MARGIN) {
        left = Math.max(PANEL_MARGIN, window.innerWidth - width - PANEL_MARGIN);
      }
      setPanelPos({
        left,
        width,
        ...(openUp
          ? { bottom: window.innerHeight - rect.top + 6 }
          : { top: rect.bottom + 6 }),
      });
      setListMaxHeight(panelHeight);
    };
    measure();
    window.addEventListener('resize', measure);
    return () => window.removeEventListener('resize', measure);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as HTMLElement | null;
      if (rootRef.current && target && rootRef.current.contains(target)) return;
      setOpen(false);
      setActiveIndex(0);
      setPanelPos(null);
      setListMaxHeight(undefined);
    };
    window.addEventListener('pointerdown', onPointerDown);
    return () => window.removeEventListener('pointerdown', onPointerDown);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.isComposing || event.keyCode === 229) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      close();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [open, close]);

  useEffect(() => {
    if (!open) return;
    const index = Math.min(activeIndex, Math.max(rows.length - 1, 0));
    const node = panelRef.current?.querySelectorAll('.cascade-menu-row')[index] as
      | HTMLElement
      | undefined;
    node?.scrollIntoView({ block: 'nearest' });
  }, [activeIndex, open, rows.length]);

  const toggleExpand = useCallback((id: string) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const choose = useCallback(
    (row: FlatRow) => {
      if (row.hasChildren && !selectableBranches) {
        toggleExpand(row.item.id);
        return;
      }
      onChange(row.item.id);
      close();
    },
    [close, onChange, selectableBranches, toggleExpand]
  );

  const moveActive = useCallback(
    (delta: number) => {
      if (rows.length === 0) return;
      setActiveIndex((prev) => {
        const next = prev + delta;
        if (next < 0) return rows.length - 1;
        if (next >= rows.length) return 0;
        return next;
      });
    },
    [rows.length]
  );

  const handleOpenKeys = (event: React.KeyboardEvent) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      moveActive(1);
      return;
    }
    if (event.key === 'ArrowUp') {
      event.preventDefault();
      moveActive(-1);
      return;
    }
    if (event.key === 'ArrowRight') {
      const row = rows[activeIndex];
      if (row?.hasChildren && !row.expanded) {
        event.preventDefault();
        toggleExpand(row.item.id);
      }
      return;
    }
    if (event.key === 'ArrowLeft') {
      const row = rows[activeIndex];
      if (row?.hasChildren && row.expanded) {
        event.preventDefault();
        toggleExpand(row.item.id);
      }
      return;
    }
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      const row = rows[activeIndex];
      if (row) choose(row);
    }
  };

  const onTriggerKeyDown = (event: React.KeyboardEvent) => {
    if (disabled) return;
    if (
      event.key === 'ArrowDown' ||
      event.key === 'ArrowUp' ||
      event.key === 'Enter' ||
      event.key === ' ' ||
      (open && (event.key === 'ArrowRight' || event.key === 'ArrowLeft'))
    ) {
      event.preventDefault();
      if (!open) {
        openPanel();
        return;
      }
      handleOpenKeys(event);
    }
  };

  const onPanelKeyDown = handleOpenKeys;

  const hasSelectableLeaves = useMemo(() => collectLeafIds(items).length > 0, [items]);

  return (
    <span ref={rootRef} className={`cascade-menu ${className}`.trim()} style={style}>
      <button
        ref={triggerRef}
        type="button"
        className="cascade-menu-trigger"
        aria-label={ariaLabel}
        aria-haspopup="tree"
        aria-expanded={open}
        disabled={disabled}
        title={displayLabel || placeholder}
        onClick={() => (open ? close() : openPanel())}
        onKeyDown={onTriggerKeyDown}
      >
        <span className={`cascade-menu-value ${displayLabel ? '' : 'empty'}`}>
          {displayLabel || placeholder}
        </span>
        <MaterialIcon
          name="expand_more"
          size={16}
          className={`cascade-menu-caret ${open ? 'open' : ''}`}
        />
      </button>
      {open && (
        <div
          ref={panelRef}
          className="cascade-menu-panel flow-popover-panel"
          style={
            panelPos
              ? {
                  position: 'fixed',
                  left: panelPos.left,
                  width: panelPos.width,
                  top: panelPos.top,
                  bottom: panelPos.bottom,
                  height: listMaxHeight != null ? listMaxHeight : undefined,
                  maxHeight: listMaxHeight != null ? listMaxHeight : undefined,
                }
              : undefined
          }
          role="tree"
          aria-label={ariaLabel || '层级选项'}
          onKeyDown={onPanelKeyDown}
        >
          {rows.length === 0 && <div className="cascade-menu-empty">暂无可选项</div>}
          {rows.map((row, index) => {
            const isSelected = row.item.id === value;
            const isActive = index === activeIndex;
            const branchSelectable = row.hasChildren && selectableBranches;
            return (
              <button
                key={row.item.id}
                type="button"
                role="treeitem"
                aria-selected={isSelected}
                aria-expanded={row.hasChildren ? row.expanded : undefined}
                className={`cascade-menu-row ${row.depth > 0 ? 'nested' : ''} ${
                  isSelected ? 'selected' : ''
                } ${isActive ? 'active' : ''} ${row.hasChildren ? 'branch' : ''} ${
                  branchSelectable ? 'branch-selectable' : ''
                }`}
                style={{ paddingLeft: 10 + row.depth * 16 }}
                onPointerEnter={() => setActiveIndex(index)}
                onClick={(event) => {
                  if (branchSelectable) {
                    const target = event.target as HTMLElement;
                    if (target.closest('.cascade-menu-chevron-toggle')) {
                      toggleExpand(row.item.id);
                      return;
                    }
                  }
                  choose(row);
                }}
              >
                {row.hasChildren ? (
                  branchSelectable ? (
                    <span
                      className="cascade-menu-chevron-toggle"
                      title={row.expanded ? '收起子目录' : '展开子目录'}
                    >
                      <MaterialIcon
                        name={row.expanded ? 'expand_less' : 'chevron_right'}
                        size={15}
                        className="cascade-menu-chevron"
                      />
                    </span>
                  ) : (
                    <MaterialIcon
                      name={row.expanded ? 'expand_less' : 'chevron_right'}
                      size={15}
                      className="cascade-menu-chevron"
                    />
                  )
                ) : (
                  <span className="cascade-menu-leaf-dot" aria-hidden="true" />
                )}
                <span className="cascade-menu-row-label" title={row.path}>
                  {row.item.label}
                </span>
                {isSelected && (!row.hasChildren || selectableBranches) && (
                  <MaterialIcon name="check" size={15} />
                )}
              </button>
            );
          })}
          {!hasSelectableLeaves && rows.length > 0 && (
            <div className="cascade-menu-empty">该菜单仅供展开浏览</div>
          )}
        </div>
      )}
    </span>
  );
};
