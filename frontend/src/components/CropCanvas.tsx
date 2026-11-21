import { useRef, useState } from 'react';
import { moveBox, resizeBox, type CropBox } from '../lib/crop';
import styles from './CropCanvas.module.css';

type Handle = 'nw' | 'ne' | 'sw' | 'se';

export function CropCanvas({
  src,
  width,
  height,
  box,
  aspect,
  onChange,
  alt = '',
}: {
  src: string;
  width: number;
  height: number;
  box: CropBox;
  aspect: number | null;
  onChange: (box: CropBox) => void;
  alt?: string;
}) {
  const [dragging, setDragging] = useState(false);
  const frameRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{
    mode: 'move' | Handle;
    startX: number;
    startY: number;
    box: CropBox;
    frame: DOMRect;
  } | null>(null);

  const begin = (event: React.PointerEvent, mode: 'move' | Handle) => {
    const frame = frameRef.current?.getBoundingClientRect();
    if (!frame) return;
    event.preventDefault();
    event.stopPropagation();
    (event.currentTarget as HTMLElement).setPointerCapture?.(event.pointerId);
    dragRef.current = { mode, startX: event.clientX, startY: event.clientY, box, frame };
    setDragging(true);
  };

  const move = (event: React.PointerEvent) => {
    const drag = dragRef.current;
    if (!drag) return;
    const dx = (event.clientX - drag.startX) / drag.frame.width;
    const dy = (event.clientY - drag.startY) / drag.frame.height;
    if (drag.mode === 'move') onChange(moveBox(drag.box, dx, dy));
    else onChange(resizeBox(drag.mode, drag.box, dx, dy, aspect, width, height));
  };

  const end = () => {
    dragRef.current = null;
    setDragging(false);
  };

  return (
    <div className={styles.stage}>
      <div className={`${styles.frame} ${dragging ? styles.dragging : ''}`} ref={frameRef}>
        <img src={src} alt={alt} width={width} height={height} draggable={false} />
        <div
          className={styles.box}
          style={{
            left: `${box.x * 100}%`,
            top: `${box.y * 100}%`,
            width: `${box.w * 100}%`,
            height: `${box.h * 100}%`,
          }}
          onPointerDown={(event) => begin(event, 'move')}
          onPointerMove={move}
          onPointerUp={end}
          onPointerCancel={end}
        >
          <span className={styles.gridLineVertical} />
          <span className={styles.gridLineHorizontal} />
          {(['nw', 'ne', 'sw', 'se'] as Handle[]).map((handle) => (
            <span
              key={handle}
              className={`${styles.handle} ${styles[handle]}`}
              onPointerDown={(event) => begin(event, handle)}
              onPointerMove={move}
              onPointerUp={end}
              onPointerCancel={end}
            />
          ))}
          <span className={styles.size}>{Math.round(box.w * width)} × {Math.round(box.h * height)}</span>
        </div>
      </div>
    </div>
  );
}
