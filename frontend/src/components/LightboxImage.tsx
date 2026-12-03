import { useState, type ReactNode } from 'react';
import { Modal } from '@xmsthc/studio-ui';
import styles from './LightboxImage.module.css';

export function LightboxImage({
  src,
  thumb,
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
        <img className={imageClassName} src={thumb || src} alt={alt} loading="lazy" decoding="async" />
        {children}
      </button>
      <Modal open={open} wide title={alt} onClose={() => setOpen(false)}>
        <div className={styles.detail}>
          <div className={styles.lightbox}>
            <img src={src} alt={alt} />
          </div>
          {caption !== undefined && (
            <div className={styles.caption}>
              <span>Caption</span>
              <p>{caption || '（空描述）'}</p>
            </div>
          )}
        </div>
      </Modal>
    </>
  );
}
