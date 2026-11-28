import { useState, type ReactNode } from 'react';
import { Modal } from '@xmsthc/studio-ui';
import styles from './LightboxImage.module.css';

export function LightboxImage({
  src,
  thumb,
  alt,
  className = '',
  imageClassName = '',
  onClick,
  children,
}: {
  src: string;
  thumb?: string;
  alt: string;
  className?: string;
  imageClassName?: string;
  onClick?: () => void;
  children?: ReactNode;
}) {
  const [open, setOpen] = useState(false);

  return (
    <>
      <button
        type="button"
        className={`${styles.thumb} ${className}`}
        aria-label={`查看大图 ${alt}`}
        onClick={() => {
          onClick?.();
          setOpen(true);
        }}
      >
        <img className={imageClassName} src={thumb || src} alt={alt} loading="lazy" decoding="async" />
        {children}
      </button>
      <Modal open={open} wide title={alt} onClose={() => setOpen(false)}>
        <div className={styles.lightbox}>
          <img src={src} alt={alt} />
        </div>
      </Modal>
    </>
  );
}
