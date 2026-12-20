import React, {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { MaterialIcon } from './MaterialIcon';

export interface FilterSelectOption {
  value: string;
  label: string;
}

export interface FilterSelectProps {
  value: string;
  onChange: (value: string) => void;
  options: FilterSelectOption[];
  placeholder?: string;
  className?: string;
  ariaLabel?: string;
  disabled?: boolean;
  style?: React.CSSProperties;
}

const OPTION_HEIGHT = 34;
const MAX_VISIBLE_OPTIONS = 8;
const PANEL_MARGIN = 8;

const normalize = (text: string): string => text.trim().toLowerCase();

export const FilterSelect: React.FC<FilterSelectProps> = ({
  value,
  onChange,
  options,
  placeholder = '请选择',
  className = '',
  ariaLabel,
  disabled = false,
  style,
}) => {
  const rootRef = useRef<HTMLSpanElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const [panelPos, setPanelPos] = useState<{
    left: number;
    width: number;
    top?: number;
    bottom?: number;
  } | null>(null);
  const [listMaxHeight, setListMaxHeight] = useState<number | undefined>(undefined);

  const selected = useMemo(
    () => options.find((option) => option.value === value) || null,
    [options, value]
  );

  const filtered = useMemo(() => {
    const needle = normalize(query);
    if (!needle) return options;
    return options.filter(
      (option) =>
        normalize(option.label).includes(needle) || normalize(option.value).includes(needle)
    );
  }, [options, query]);

  const close = useCallback(() => {
    setOpen(false);
    setQuery('');
    setActiveIndex(0);
    setPanelPos(null);
    setListMaxHeight(undefined);
    triggerRef.current?.focus({ preventScroll: true });
  }, []);

  const openPanel = useCallback(() => {
    if (disabled) return;
    setOpen(true);
    setQuery('');
    const selectedIndex = options.findIndex((option) => option.value === value);
    setActiveIndex(selectedIndex >= 0 ? selectedIndex : 0);
  }, [disabled, options, value]);

  useEffect(() => {
    if (!open) return;
    const selectedIndex = options.findIndex((option) => option.value === value);
    if (selectedIndex >= 0) setActiveIndex(selectedIndex);
  }, [open, options, value]);

  useLayoutEffect(() => {
    if (!open || !rootRef.current) return;
    const measure = () => {
      const trigger = triggerRef.current;
      if (!trigger) return;
      const rect = trigger.getBoundingClientRect();
      const searchHeight = 42;
      const desiredHeight = filtered.length * OPTION_HEIGHT + 12;
      const spaceBelow = window.innerHeight - rect.bottom - PANEL_MARGIN;
      const spaceAbove = rect.top - PANEL_MARGIN;
      const openUp = spaceBelow < desiredHeight + searchHeight + 72 && spaceAbove > spaceBelow;
      const available = (openUp ? spaceAbove : spaceBelow) - searchHeight;
      const width = Math.max(rect.width, 220);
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
      setListMaxHeight(Math.max(OPTION_HEIGHT * 3, Math.min(desiredHeight, available)));
    };
    measure();
    window.addEventListener('resize', measure);
    return () => window.removeEventListener('resize', measure);
  }, [open, filtered.length]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as HTMLElement | null;
      if (rootRef.current && target && rootRef.current.contains(target)) return;
      setOpen(false);
      setQuery('');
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
    const timer = window.setTimeout(() => searchRef.current?.focus({ preventScroll: true }), 0);
    return () => window.clearTimeout(timer);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const index = Math.min(activeIndex, Math.max(filtered.length - 1, 0));
    const node = listRef.current?.children[index] as HTMLElement | undefined;
    node?.scrollIntoView({ block: 'nearest' });
  }, [activeIndex, open, filtered.length]);

  const choose = useCallback(
    (option: FilterSelectOption) => {
      onChange(option.value);
      close();
    },
    [close, onChange]
  );

  const moveActive = useCallback(
    (delta: number) => {
      if (filtered.length === 0) return;
      setActiveIndex((prev) => {
        const next = prev + delta;
        if (next < 0) return filtered.length - 1;
        if (next >= filtered.length) return 0;
        return next;
      });
    },
    [filtered.length]
  );

  const onTriggerKeyDown = (event: React.KeyboardEvent) => {
    if (disabled) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp' || event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      if (!open) {
        openPanel();
        return;
      }
      if (event.key === 'ArrowDown') moveActive(1);
      else if (event.key === 'ArrowUp') moveActive(-1);
      else if (filtered[activeIndex]) choose(filtered[activeIndex]);
    }
  };

  const onSearchKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      moveActive(1);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      moveActive(-1);
    } else if (event.key === 'Enter') {
      event.preventDefault();
      if (filtered[activeIndex]) choose(filtered[activeIndex]);
    }
  };

  const triggerTitle = selected ? selected.label : placeholder;

  return (
    <span ref={rootRef} className={`filter-select ${className}`.trim()} style={style}>
      <button
        ref={triggerRef}
        type="button"
        className="filter-select-trigger"
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        disabled={disabled}
        title={triggerTitle}
        onClick={() => (open ? close() : openPanel())}
        onKeyDown={onTriggerKeyDown}
      >
        <span className={`filter-select-value ${selected ? '' : 'empty'}`}>{triggerTitle}</span>
        <MaterialIcon
          name="expand_more"
          size={16}
          className={`filter-select-caret ${open ? 'open' : ''}`}
        />
      </button>
      {open && (
        <div
          className="filter-select-panel flow-popover-panel"
          style={
            panelPos
              ? {
                  position: 'fixed',
                  left: panelPos.left,
                  width: panelPos.width,
                  top: panelPos.top,
                  bottom: panelPos.bottom,
                }
              : undefined
          }
          role="dialog"
          aria-label={ariaLabel || '选择选项'}
        >
          <div className="filter-select-search">
            <MaterialIcon name="search" size={15} />
            <input
              ref={searchRef}
              type="text"
              value={query}
              placeholder="搜索…"
              aria-label={ariaLabel ? `${ariaLabel}搜索` : '搜索选项'}
              onChange={(event) => {
                setQuery(event.target.value);
                setActiveIndex(0);
              }}
              onKeyDown={(event) => {
                if (event.key === 'Escape') {
                  event.preventDefault();
                  event.stopPropagation();
                  close();
                  return;
                }
                onSearchKeyDown(event);
              }}
            />
          </div>
          <div
            ref={listRef}
            className="filter-select-list"
            role="listbox"
            aria-label={ariaLabel || '选项列表'}
            style={listMaxHeight != null ? { maxHeight: listMaxHeight } : undefined}
          >
            {filtered.length === 0 && (
              <div className="filter-select-empty">无匹配选项</div>
            )}
            {filtered.map((option, index) => {
              const isSelected = option.value === value;
              const isActive = index === activeIndex;
              return (
                <button
                  key={option.value}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  className={`filter-select-option ${isSelected ? 'selected' : ''} ${
                    isActive ? 'active' : ''
                  }`}
                  onPointerEnter={() => setActiveIndex(index)}
                  onClick={() => choose(option)}
                >
                  <span className="filter-select-option-label">{option.label}</span>
                  {isSelected && <MaterialIcon name="check" size={15} />}
                </button>
              );
            })}
          </div>
        </div>
      )}
    </span>
  );
};
