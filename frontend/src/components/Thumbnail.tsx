import { forwardRef, useState, type ImgHTMLAttributes, type ReactNode } from 'react';
import styles from './Thumbnail.module.css';

export type ThumbnailFit = 'cover' | 'contain';
export type ThumbnailMedia = 'image' | 'video';
export type ThumbnailSurface = 'none' | 'media';

export interface ThumbnailProps extends Omit<ImgHTMLAttributes<HTMLImageElement>, 'src'> {
  /** Full-size URL. Also the default copy source when no separate copySrc is supplied. */
  src: string;
  /** Optional smaller preview URL; rendered instead of src while copySrc stays untouched. */
  thumb?: string | null;
  /** Original/high-resolution URL exposed for future context-menu copy flows. */
  copySrc?: string | null;
  fit?: ThumbnailFit;
  media?: ThumbnailMedia;
  surface?: ThumbnailSurface;
  /** Hide just the image when loading fails, leaving sibling play/badge overlays in place. */
  hideOnError?: boolean;
  /** Optional replacement when loading fails. Takes precedence over hideOnError. */
  fallback?: ReactNode;
}

/**
 * Single image rendering primitive for Studio thumbnails and preview images.
 * URL builders stay at the call site; events and ARIA/DOM props pass straight to <img>.
 */
export const Thumbnail = forwardRef<HTMLImageElement, ThumbnailProps>(function Thumbnail({
  src,
  thumb,
  copySrc,
  fit = 'cover',
  media = 'image',
  surface = 'none',
  hideOnError = false,
  fallback = null,
  loading = 'lazy',
  decoding = 'async',
  className = '',
  onError,
  ...rest
}, ref) {
  const displaySrc = thumb || src;
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const failed = failedSrc === displaySrc;

  if (failed) {
    if (fallback != null) return <>{fallback}</>;
    if (hideOnError) return null;
  }

  return (
    <img
      {...rest}
      ref={ref}
      src={displaySrc}
      loading={loading}
      decoding={decoding}
      className={`${styles.thumbnail} ${fit === 'contain' ? styles.contain : styles.cover} ${surface === 'media' ? styles.mediaSurface : ''} ${className}`.trim()}
      data-fit={fit}
      data-media={media === 'video' ? 'video' : undefined}
      data-copy-src={copySrc || src}
      data-failed={failed ? 'true' : undefined}
      onError={(event) => {
        setFailedSrc(displaySrc);
        onError?.(event);
      }}
    />
  );
});
