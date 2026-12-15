import { useEffect, useId, useRef, useState, type MouseEvent as ReactMouseEvent, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { Icon, useStudioLabels } from '@xmsthc/studio-ui';
import { Thumbnail, type ThumbnailProps } from './Thumbnail';
import styles from './MediaPreview.module.css';

export interface MediaViewportProps extends Omit<ThumbnailProps, 'fit' | 'className' | 'surface'> {
  className?: string;
  imageClassName?: string;
  fit?: ThumbnailProps['fit'];
  surface?: 'deep' | 'none';
  children?: ReactNode;
}

/** Shared contained/cover media surface used inside preview dialogs and editors. */
export function MediaViewport({
  src,
  thumb,
  copySrc,
  alt,
  fit = 'contain',
  surface = 'deep',
  loading = 'eager',
  decoding = 'async',
  className = '',
  imageClassName = '',
  children,
  ...imageProps
}: MediaViewportProps) {
  return (
    <div className={`${styles.viewport} ${surface === 'deep' ? styles.viewportDeep : ''} ${className}`.trim()}>
      <Thumbnail
        {...imageProps}
        src={src}
        thumb={thumb}
        copySrc={copySrc}
        alt={alt}
        fit={fit}
        loading={loading}
        decoding={decoding}
        className={`${styles.viewportImage} ${imageClassName}`.trim()}
      />
      {children}
    </div>
  );
}

export interface MediaLightboxProps {
  open: boolean;
  src: string;
  alt: string;
  thumb?: string | null;
  copySrc?: string | null;
  title?: ReactNode;
  onClose: () => void;
  closeLabel?: string;
  variant?: 'dialog' | 'bare';
  className?: string;
  imageClassName?: string;
  children?: ReactNode;
}

/**
 * Shared full-image preview shell. Both variants own backdrop click, Escape,
 * aria-modal focus behavior, scroll locking and contained image display.
 */
export function MediaLightbox({
  open,
  src,
  alt,
  thumb,
  copySrc,
  title,
  onClose,
  closeLabel,
  variant = 'dialog',
  className = '',
  imageClassName = '',
  children,
}: MediaLightboxProps) {
  const labels = useStudioLabels();
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  const [mounted, setMounted] = useState(false);
  closeRef.current = onClose;

  useEffect(() => setMounted(true), []);

  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        closeRef.current();
        return;
      }
      if (event.key !== 'Tab' || !panelRef.current) return;
      const focusable = [...panelRef.current.querySelectorAll<HTMLElement>(
        'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex]:not([tabindex="-1"])',
      )];
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (document.activeElement === panelRef.current) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      } else if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    const focusTimer = window.setTimeout(() => {
      const panel = panelRef.current;
      if (!panel) return;
      const first = panel.querySelector<HTMLElement>(
        'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex]:not([tabindex="-1"])',
      );
      (first ?? panel).focus();
    }, 0);
    return () => {
      window.clearTimeout(focusTimer);
      document.removeEventListener('keydown', onKeyDown);
      document.body.style.overflow = previousOverflow;
      previous?.focus();
    };
  }, [open]);

  if (!open || !mounted || typeof document === 'undefined') return null;

  const closeButtonLabel = closeLabel ?? labels.close;
  const closeBackdrop = (event: ReactMouseEvent<HTMLDivElement>) => {
    if (event.target === event.currentTarget) onClose();
  };

  if (variant === 'bare') {
    return createPortal(
      <div
        ref={panelRef}
        className={`${styles.overlay} ${styles.bareOverlay} studio-portal`}
        role="dialog"
        aria-modal="true"
        aria-label={alt}
        tabIndex={-1}
        data-media-lightbox="bare"
        onClick={closeBackdrop}
      >
        <button
          type="button"
          className={`${styles.close} ${styles.bareClose}`}
          aria-label={closeButtonLabel}
          onClick={onClose}
        >×</button>
        <MediaViewport
          src={src}
          thumb={thumb}
          copySrc={copySrc ?? src}
          alt={alt}
          fit="contain"
          surface="none"
          loading="eager"
          className={styles.bareViewport}
          imageClassName={`${styles.bareImage} ${imageClassName}`.trim()}
        />
        {children}
      </div>,
      document.body,
    );
  }

  return createPortal(
    <div
      className={`${styles.overlay} ${styles.dialogOverlay} studio-portal`}
      data-media-lightbox="dialog"
      onClick={closeBackdrop}
    >
      <div
        ref={panelRef}
        className={`${styles.dialog} ${className}`.trim()}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
      >
        <div className={styles.dialogHeader}>
          <h2 id={titleId}>{title ?? alt}</h2>
          <button type="button" className={styles.close} onClick={onClose} aria-label={closeButtonLabel}>
            <Icon name="close" size={16} />
          </button>
        </div>
        <div className={styles.dialogBody}>
          <div className={styles.detail}>
            <MediaViewport
              src={src}
              thumb={thumb}
              copySrc={copySrc ?? src}
              alt={alt}
              fit="contain"
              surface="deep"
              loading="eager"
              className={styles.lightbox}
              imageClassName={`${styles.lightboxImage} ${imageClassName}`.trim()}
            />
            {children}
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
}
