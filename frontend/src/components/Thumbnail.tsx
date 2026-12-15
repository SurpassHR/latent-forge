import { forwardRef, useState, type ImgHTMLAttributes, type MouseEvent, type ReactNode } from 'react';
import { useToast } from '@xmsthc/studio-ui';
import { clipboardUserMessage, copyImageUrlToClipboard } from '../lib/clipboard';
import styles from './Thumbnail.module.css';
import { ThumbnailContextMenu } from './ThumbnailContextMenu';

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

function useOptionalToast() {
  try {
    return useToast();
  } catch {
    return null;
  }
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
  alt,
  onClick,
  onContextMenu,
  onError,
  ...rest
}, ref) {
  const displaySrc = thumb || src;
  const resolvedCopySrc = media === 'video' && thumb && (!copySrc || copySrc === src)
    ? thumb
    : (copySrc || src);
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const [copying, setCopying] = useState(false);
  const toast = useOptionalToast();
  const failed = failedSrc === displaySrc;

  const copyImage = async () => {
    if (copying) return;
    setCopying(true);
    try {
      await copyImageUrlToClipboard(resolvedCopySrc);
      toast?.pushToast({ message: '已复制图片', tone: 'success' });
    } catch (error) {
      toast?.pushToast({ message: clipboardUserMessage(error, 'copy'), tone: 'danger' });
    } finally {
      setCopying(false);
    }
  };

  if (failed) {
    if (fallback != null) return <>{fallback}</>;
    if (hideOnError) return null;
  }

  const handleContextMenu = (event: MouseEvent<HTMLImageElement>) => {
    onContextMenu?.(event);
    event.preventDefault();
    setMenu({ x: event.clientX, y: event.clientY });
  };

  return (
    <>
      <img
        {...rest}
        ref={ref}
        src={displaySrc}
        alt={alt}
        loading={loading}
        decoding={decoding}
        className={`${styles.thumbnail} ${fit === 'contain' ? styles.contain : styles.cover} ${surface === 'media' ? styles.mediaSurface : ''} ${className}`.trim()}
        data-fit={fit}
        data-media={media === 'video' ? 'video' : undefined}
        data-copy-src={resolvedCopySrc}
        data-failed={failed ? 'true' : undefined}
        onClick={(event) => {
          if (event.button !== 0) {
            event.preventDefault();
            event.stopPropagation();
            return;
          }
          onClick?.(event);
        }}
        onContextMenu={handleContextMenu}
        onError={(event) => {
          setFailedSrc(displaySrc);
          setMenu(null);
          onError?.(event);
        }}
      />
      <ThumbnailContextMenu
        open={Boolean(menu)}
        x={menu?.x ?? 0}
        y={menu?.y ?? 0}
        label={alt ? `${alt} 操作` : '图片操作'}
        items={[{
          id: 'copy-image',
          label: '复制图片',
          disabled: copying,
          onSelect: () => void copyImage(),
        }]}
        onClose={() => setMenu(null)}
      />
    </>
  );
});
