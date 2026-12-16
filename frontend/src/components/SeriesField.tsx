import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
} from 'react';
import { createPortal } from 'react-dom';
import { Field, Icon } from '@xmsthc/studio-ui';
import styles from './SeriesField.module.css';

export const SERIES_MAX_LENGTH = 64;

export function seriesNameError(value: string): string {
  if (/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/.test(value)) return '系列名称不能包含换行或控制字符';
  const series = value.trim();
  if (!series) return '';
  if (series.length > SERIES_MAX_LENGTH) return `系列名称最多 ${SERIES_MAX_LENGTH} 个字符`;
  if (/[/\\]/.test(series) || series.includes('..')) return '系列名称不能包含 /、\\ 或 ..';
  return '';
}

function normalizeSeriesOptions(options: string[]): string[] {
  const names = new Set<string>();
  for (const option of options) {
    const series = option.trim();
    if (series) names.add(series);
  }
  return [...names].sort((a, b) => a.localeCompare(b, 'zh'));
}

export function collectSeriesOptions(datasets: Array<{ series?: string }> | undefined): string[] {
  return normalizeSeriesOptions((datasets ?? []).map((dataset) => dataset.series ?? ''));
}

type SeriesMenuOption = {
  kind: 'clear' | 'create' | 'existing';
  value: string;
  label: string;
  meta?: string;
  selected: boolean;
};

type MenuPosition = {
  left: number;
  width: number;
  maxHeight: number;
  placement: 'top' | 'bottom';
  top?: number;
  bottom?: number;
};

function initialOptionIndex(rawValue: string, options: string[]): number {
  const trimmed = rawValue.trim();
  if (!trimmed) return 0;
  const existingIndex = options.indexOf(trimmed);
  if (existingIndex >= 0) return 1 + existingIndex;
  if (!seriesNameError(rawValue)) return 1;
  return -1;
}

export function SeriesField({
  value,
  onChange,
  options,
  hint = '可选；可从已有系列选择或输入新名称，留空表示未分组。仅用于数据集库分组，不会移动目录。',
  placeholder = '例如 miku_series',
  disabled = false,
  required = false,
}: {
  value: string;
  onChange: (value: string) => void;
  options: string[];
  hint?: string;
  placeholder?: string;
  disabled?: boolean;
  required?: boolean;
}) {
  const inputId = useId();
  const listId = useId();
  const controlRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const pointerInsideMenuRef = useRef(false);
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const [position, setPosition] = useState<MenuPosition | null>(null);

  const validationError = seriesNameError(value);
  const trimmed = value.trim();
  const error = validationError || (required && !trimmed ? '请选择或输入系列' : '');
  const normalizedOptions = useMemo(() => normalizeSeriesOptions(options), [options]);
  const createCandidate = Boolean(trimmed) && !validationError && !normalizedOptions.includes(trimmed);
  const menuOptions: SeriesMenuOption[] = [
    { kind: 'clear', value: '', label: '未分组', meta: '清空系列', selected: !trimmed },
    ...(createCandidate ? [{ kind: 'create' as const, value: trimmed, label: `使用新名称「${trimmed}」`, meta: '新建系列', selected: false }] : []),
    ...normalizedOptions.map((option) => ({
      kind: 'existing' as const,
      value: option,
      label: option,
      selected: trimmed === option,
    })),
  ];

  const optionId = (index: number) => `${listId}-option-${index}`;
  const describedBy = [hint ? `${inputId}-hint` : '', error ? `${inputId}-error` : ''].filter(Boolean).join(' ') || undefined;

  const closeMenu = useCallback(() => {
    setOpen(false);
    setActiveIndex(-1);
    setPosition(null);
  }, []);

  const openMenu = useCallback((nextValue = value) => {
    if (disabled) return;
    inputRef.current?.focus();
    setOpen(true);
    setActiveIndex(initialOptionIndex(nextValue, normalizedOptions));
  }, [disabled, normalizedOptions, value]);

  const chooseOption = useCallback((option: SeriesMenuOption) => {
    onChange(option.kind === 'clear' ? '' : option.value);
    closeMenu();
    inputRef.current?.focus();
  }, [closeMenu, onChange]);

  useEffect(() => {
    if (!disabled) return;
    closeMenu();
  }, [closeMenu, disabled]);

  useEffect(() => {
    if (!open) return;
    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (listRef.current?.contains(target)) {
        pointerInsideMenuRef.current = true;
        return;
      }
      pointerInsideMenuRef.current = false;
      if (controlRef.current?.contains(target)) return;
      closeMenu();
    };
    const handlePointerUp = () => {
      pointerInsideMenuRef.current = false;
    };
    document.addEventListener('pointerdown', handlePointerDown);
    document.addEventListener('pointerup', handlePointerUp);
    document.addEventListener('pointercancel', handlePointerUp);
    return () => {
      document.removeEventListener('pointerdown', handlePointerDown);
      document.removeEventListener('pointerup', handlePointerUp);
      document.removeEventListener('pointercancel', handlePointerUp);
    };
  }, [closeMenu, open]);

  useEffect(() => {
    if (!open) return;
    setActiveIndex((current) => current >= menuOptions.length ? Math.max(-1, menuOptions.length - 1) : current);
  }, [menuOptions.length, open]);

  useLayoutEffect(() => {
    if (!open) return;
    const updatePosition = () => {
      const anchor = controlRef.current;
      if (!anchor) return;
      const rect = anchor.getBoundingClientRect();
      const viewportWidth = window.innerWidth || document.documentElement.clientWidth || 1024;
      const viewportHeight = window.innerHeight || document.documentElement.clientHeight || 768;
      const gutter = 8;
      const gap = 4;
      const width = Math.min(rect.width || 280, Math.max(0, viewportWidth - gutter * 2));
      const left = Math.min(
        Math.max(gutter, rect.left),
        Math.max(gutter, viewportWidth - width - gutter),
      );
      const spaceBelow = viewportHeight - rect.bottom - gap - gutter;
      const spaceAbove = rect.top - gap - gutter;
      const desiredHeight = Math.min(320, menuOptions.length * 33 + 8);
      const placement = spaceBelow < desiredHeight && spaceAbove > spaceBelow ? 'top' : 'bottom';
      const maxHeight = Math.max(0, Math.min(320, placement === 'top' ? spaceAbove : spaceBelow));
      setPosition(placement === 'top'
        ? { left, width, maxHeight, placement, bottom: viewportHeight - rect.top + gap }
        : { left, width, maxHeight, placement, top: rect.bottom + gap });
    };
    updatePosition();
    window.addEventListener('resize', updatePosition);
    window.addEventListener('scroll', updatePosition, true);
    let observer: ResizeObserver | undefined;
    if (typeof ResizeObserver !== 'undefined' && controlRef.current) {
      observer = new ResizeObserver(updatePosition);
      observer.observe(controlRef.current);
    }
    return () => {
      window.removeEventListener('resize', updatePosition);
      window.removeEventListener('scroll', updatePosition, true);
      observer?.disconnect();
    };
  }, [menuOptions.length, open]);

  const menuReady = open && position !== null;
  useEffect(() => {
    if (!menuReady || activeIndex < 0) return;
    document.getElementById(optionId(activeIndex))?.scrollIntoView?.({ block: 'nearest' });
  }, [activeIndex, menuReady]);

  const moveActive = (direction: 1 | -1) => {
    if (!open) {
      if (disabled) return;
      inputRef.current?.focus();
      setOpen(true);
      const initial = initialOptionIndex(value, normalizedOptions);
      setActiveIndex(initial >= 0 ? initial : (direction === 1 ? 0 : menuOptions.length - 1));
      return;
    }
    setActiveIndex((current) => {
      if (!menuOptions.length) return -1;
      if (current < 0) return direction === 1 ? 0 : menuOptions.length - 1;
      return Math.max(0, Math.min(menuOptions.length - 1, current + direction));
    });
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (disabled) return;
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
    if (event.key === 'Enter') {
      event.preventDefault();
      if (open) {
        const active = activeIndex >= 0 ? menuOptions[activeIndex] : undefined;
        if (active) {
          chooseOption(active);
        } else if (trimmed && !error) {
          onChange(trimmed);
          closeMenu();
        }
      } else if (trimmed && !error && trimmed !== value) {
        onChange(trimmed);
      }
      return;
    }
    if (event.key === 'Escape') {
      if (open) {
        event.preventDefault();
        event.stopPropagation();
        closeMenu();
      }
      return;
    }
    if (event.key === 'Tab') {
      closeMenu();
    }
  };

  const menuStyle: CSSProperties | undefined = position ? {
    left: position.left,
    width: position.width,
    maxHeight: position.maxHeight,
    ...(position.placement === 'top' ? { bottom: position.bottom } : { top: position.top }),
  } : undefined;

  return (
    <>
      <Field label="系列" htmlFor={inputId} hint={hint} error={error || undefined}>
        <div
          ref={controlRef}
          className={`${styles.control} ${disabled ? styles.controlDisabled : ''} ${open ? styles.controlOpen : ''}`}
        >
          <input
            ref={inputRef}
            id={inputId}
            className={styles.input}
            role="combobox"
            aria-autocomplete="list"
            aria-haspopup="listbox"
            aria-expanded={open}
            aria-controls={open ? listId : undefined}
            aria-activedescendant={open && activeIndex >= 0 ? optionId(activeIndex) : undefined}
            aria-describedby={describedBy}
            aria-invalid={error ? 'true' : undefined}
            aria-required={required || undefined}
            value={value}
            onChange={(event) => {
              const next = event.target.value;
              onChange(next);
              if (!disabled) {
                setOpen(true);
                setActiveIndex(initialOptionIndex(next, normalizedOptions));
              }
            }}
            onClick={() => {
              if (!open) openMenu();
            }}
            onBlur={(event) => {
              const next = event.relatedTarget as Node | null;
              if (pointerInsideMenuRef.current
                || (next && (controlRef.current?.contains(next) || listRef.current?.contains(next)))) return;
              closeMenu();
            }}
            onKeyDown={handleKeyDown}
            placeholder={placeholder}
            disabled={disabled}
            required={required}
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
          />
          <button
            type="button"
            className={`${styles.chevron} ${open ? styles.chevronOpen : ''}`}
            tabIndex={-1}
            aria-label={open ? '收起系列选项' : '展开系列选项'}
            disabled={disabled}
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => {
              if (open) closeMenu();
              else openMenu();
            }}
          >
            <Icon name="chevron-down" size={14} />
          </button>
        </div>
      </Field>
      {open && position && typeof document !== 'undefined' && createPortal(
        <div
          ref={listRef}
          id={listId}
          className={`${styles.menu} studio-portal`}
          style={menuStyle}
          role="listbox"
          aria-label="系列选项"
        >
          {menuOptions.map((option, index) => (
            <div
              key={`${option.kind}:${option.value}`}
              id={optionId(index)}
              role="option"
              aria-selected={option.selected}
              className={`${styles.option} ${index === activeIndex ? styles.optionActive : ''} ${option.selected ? styles.optionSelected : ''}`}
              onMouseDown={(event) => event.preventDefault()}
              onMouseEnter={() => setActiveIndex(index)}
              onClick={() => chooseOption(option)}
            >
              <span className={styles.optionCheck} aria-hidden="true">
                {option.selected && <Icon name="check" size={13} />}
              </span>
              <span className={styles.optionLabel}>{option.label}</span>
              {option.meta && <span className={styles.optionMeta} aria-hidden="true">{option.meta}</span>}
            </div>
          ))}
        </div>,
        document.body,
      )}
    </>
  );
}
