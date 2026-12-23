import React, { useEffect, useRef, useState } from 'react';

const TRANSPARENT_IMAGE =
  'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==';

export interface LazyImageProps
  extends Omit<React.ImgHTMLAttributes<HTMLImageElement>, 'src'> {
  src?: string | null;
  rootMargin?: string;
  eager?: boolean;
}

export const LazyImage: React.FC<LazyImageProps> = ({
  src,
  rootMargin = '260px 0px',
  eager = false,
  loading,
  decoding,
  className,
  onLoad,
  onError,
  ...rest
}) => {
  const ref = useRef<HTMLImageElement>(null);
  const [shouldLoad, setShouldLoad] = useState(eager);
  const [loaded, setLoaded] = useState(!src);

  useEffect(() => {
    setLoaded(!src);
  }, [src]);

  useEffect(() => {
    if (!src) return;
    if (eager || typeof window === 'undefined' || typeof IntersectionObserver === 'undefined') {
      setShouldLoad(true);
      return;
    }
    const el = ref.current;
    if (!el) {
      setShouldLoad(true);
      return;
    }
    const rect = el.getBoundingClientRect();
    const vh = window.innerHeight || document.documentElement.clientHeight;
    const vw = window.innerWidth || document.documentElement.clientWidth;
    if (rect.bottom > -260 && rect.top < vh + 260 && rect.right > 0 && rect.left < vw) {
      setShouldLoad(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setShouldLoad(true);
          observer.disconnect();
        }
      },
      { rootMargin }
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [src, eager, rootMargin]);

  return (
    <img
      ref={ref}
      src={shouldLoad && src ? src : TRANSPARENT_IMAGE}
      className={`lf-lazy-image ${loaded ? 'is-loaded' : ''} ${className || ''}`.trim()}
      loading={loading ?? (eager ? 'eager' : 'lazy')}
      decoding={decoding ?? 'async'}
      onLoad={(event) => {
        if (shouldLoad && src) setLoaded(true);
        onLoad?.(event);
      }}
      onError={(event) => {
        if (shouldLoad && src) setLoaded(true);
        onError?.(event);
      }}
      {...rest}
    />
  );
};
