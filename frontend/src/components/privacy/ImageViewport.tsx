import React, { useCallback, useEffect, useRef, useState } from 'react';
import { MaterialIcon } from '../MaterialIcon';
import { OverlayLayer } from './OverlayLayer';
import type { OverlayItem, OverlayRect } from './types';

const ImageViewport: React.FC<{
  imageUrl: string;
  alt: string;
  overlayItems: OverlayItem[];
  onStageClick?: () => void;
  emptyMessage?: string;
  errorMessage?: string;
}> = ({ imageUrl, alt, overlayItems, onStageClick, emptyMessage, errorMessage }) => {
  const stageRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const [rect, setRect] = useState<OverlayRect | null>(null);
  const [loadedUrl, setLoadedUrl] = useState<string | null>(null);
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const imgLoaded = Boolean(imageUrl) && loadedUrl === imageUrl;
  const imgFailed = Boolean(imageUrl) && failedUrl === imageUrl;

  const updateRect = useCallback(() => {
    const img = imgRef.current;
    const stage = stageRef.current;
    if (!img || !stage) return;
    const imgRect = img.getBoundingClientRect();
    const stageRect = stage.getBoundingClientRect();
    if (imgRect.width <= 0 || imgRect.height <= 0) {
      setRect(null);
      return;
    }
    setRect({
      left: imgRect.left - stageRect.left,
      top: imgRect.top - stageRect.top,
      width: imgRect.width,
      height: imgRect.height,
    });
  }, []);

  useEffect(() => {
    setRect(null);
    if (!imageUrl) return;
    const img = imgRef.current;
    if (img?.complete) {
      if (img.naturalWidth > 0) {
        setLoadedUrl(imageUrl);
        setFailedUrl(null);
      } else {
        setFailedUrl(imageUrl);
        setLoadedUrl(null);
      }
    }
    const raf = window.requestAnimationFrame(updateRect);
    const stage = stageRef.current;
    let observer: ResizeObserver | null = null;
    if (img && stage && typeof ResizeObserver !== 'undefined') {
      observer = new ResizeObserver(updateRect);
      observer.observe(img);
      observer.observe(stage);
    }
    window.addEventListener('resize', updateRect);
    return () => {
      window.cancelAnimationFrame(raf);
      observer?.disconnect();
      window.removeEventListener('resize', updateRect);
    };
  }, [imageUrl, updateRect]);

  return (
    <div
      className="privacy-canvas-stage"
      ref={stageRef}
      onClick={() => onStageClick?.()}
    >
      {!imageUrl ? (
        <div className="privacy-canvas-placeholder">
          <MaterialIcon name="hide_image" size={34} />
          <span>当前图片没有可用预览</span>
        </div>
      ) : imgFailed ? (
        <div className="privacy-canvas-placeholder error">
          <MaterialIcon name="broken_image" size={34} />
          <span>图片预览加载失败</span>
        </div>
      ) : (
        <>
          {!imgLoaded && <div className="privacy-canvas-loading">加载图片…</div>}
          <img
            key={imageUrl}
            ref={imgRef}
            src={imageUrl}
            alt={alt}
            className="privacy-canvas-img"
            onLoad={() => {
              setLoadedUrl(imageUrl);
              setFailedUrl(null);
              updateRect();
              window.requestAnimationFrame(updateRect);
            }}
            onError={() => {
              setFailedUrl(imageUrl);
              setLoadedUrl(null);
            }}
          />
          {imgLoaded && <OverlayLayer rect={rect} items={overlayItems} />}
        </>
      )}
      {emptyMessage && <div className="privacy-canvas-note">{emptyMessage}</div>}
      {errorMessage && <div className="privacy-canvas-error">{errorMessage}</div>}
    </div>
  );
};

export { ImageViewport };
