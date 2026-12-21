import React from 'react';
import { annotationBBox, clamp01 } from './geometry';
import type { OverlayItem, OverlayRect } from './types';

const OverlayLayer: React.FC<{ rect: OverlayRect | null; items: OverlayItem[] }> = ({
  rect,
  items,
}) => {
  if (!rect || rect.width <= 0 || rect.height <= 0) return null;
  return (
    <div
      className="privacy-overlay-layer"
      style={{
        left: `${rect.left}px`,
        top: `${rect.top}px`,
        width: `${rect.width}px`,
        height: `${rect.height}px`,
      }}
    >
      <svg
        className="privacy-overlay-svg"
        viewBox="0 0 1 1"
        preserveAspectRatio="none"
        aria-hidden="true"
      >
        {items.map((item) => {
          const geometry = item.geometry;
          if (
            geometry.kind === 'seg' &&
            Array.isArray(geometry.points) &&
            geometry.points.length >= 3
          ) {
            const points = geometry.points
              .map(([x, y]) => `${clamp01(Number(x))},${clamp01(Number(y))}`)
              .join(' ');
            return (
              <polygon
                key={item.key}
                points={points}
                className={`privacy-overlay-shape seg ${
                  item.selected ? 'selected' : ''
                } ${item.reviewed ? 'reviewed' : ''}`}
                vectorEffect="non-scaling-stroke"
                onClick={(event) => {
                  event.stopPropagation();
                  item.onClick?.();
                }}
              />
            );
          }
          const box = annotationBBox(geometry);
          if (!box) return null;
          return (
            <rect
              key={item.key}
              x={box.x}
              y={box.y}
              width={box.w}
              height={box.h}
              className={`privacy-overlay-shape bbox ${
                item.selected ? 'selected' : ''
              } ${item.reviewed ? 'reviewed' : ''}`}
              vectorEffect="non-scaling-stroke"
              onClick={(event) => {
                event.stopPropagation();
                item.onClick?.();
              }}
            />
          );
        })}
      </svg>
      {items.map((item) => {
        const box = annotationBBox(item.geometry);
        if (!box) return null;
        const kindClass = item.geometry.kind === 'seg' ? 'seg' : 'bbox';
        return (
          <button
            key={`label-${item.key}`}
            type="button"
            className={`privacy-overlay-label ${kindClass} ${
              item.selected ? 'selected' : ''
            } ${item.reviewed ? 'reviewed' : ''}`}
            style={{ left: `${box.x * 100}%`, top: `${box.y * 100}%` }}
            onClick={(event) => {
              event.stopPropagation();
              item.onClick?.();
            }}
          >
            <span className="privacy-overlay-label-name">{item.label}</span>
            {item.confidence != null && (
              <span className="privacy-overlay-label-conf">
                {Math.round(item.confidence * 100)}%
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
};

export { OverlayLayer };
