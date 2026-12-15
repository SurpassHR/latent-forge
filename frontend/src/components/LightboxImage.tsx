import { useState, type ReactNode } from 'react';
import { MediaLightbox } from './MediaPreview';
import { Thumbnail } from './Thumbnail';
import styles from './LightboxImage.module.css';

export function LightboxImage({
  src,
  thumb,
  copySrc,
  alt,
  caption,
  className = '',
  imageClassName = '',
  onClick,
  openOnClick = true,
  children,
}: {
  src: string;
  thumb?: string;
  copySrc?: string;
  alt: string;
  caption?: string;
  className?: string;
  imageClassName?: string;
  onClick?: () => void;
  openOnClick?: boolean;
  children?: ReactNode;
}) {
  const [open, setOpen] = useState(false);

  return (
    <>
      <button
        type="button"
        className={`${styles.thumb} ${className}`}
        aria-label={openOnClick ? `查看大图 ${alt}` : `选中 ${alt}`}
        onClick={() => {
          onClick?.();
          if (openOnClick) setOpen(true);
        }}
      >
        <Thumbnail
          className={imageClassName}
          src={src}
          thumb={thumb}
          copySrc={copySrc || src}
          alt={alt}
          fit="cover"
        />
        {children}
      </button>
      <MediaLightbox open={open} src={src} alt={alt} copySrc={copySrc || src} title={alt} onClose={() => setOpen(false)}>
        {caption !== undefined && (
          <div className={styles.caption}>
            <span>Caption</span>
            <p>{caption || '（空描述）'}</p>
          </div>
        )}
      </MediaLightbox>
    </>
  );
}
