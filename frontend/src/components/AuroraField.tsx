import { useEffect, useRef } from 'react';
import styles from './AuroraField.module.css';

/** 亮绿色极光：6 个利萨如轨道冷光斑，screen 混色 + 模糊 + 胶片颗粒。 */
const AURORA_ORBS = [
  { color: 'rgba(66, 232, 180, 1)', fx: 0.43, fy: 0.31, px: 1.1, py: 2.4, ampX: 0.82, ampY: 0.7, radius: 0.46, pulseF: 0.61 },
  { color: 'rgba(108, 240, 196, .96)', fx: 0.27, fy: 0.39, px: 3.4, py: 0.7, ampX: 0.95, ampY: 0.62, radius: 0.54, pulseF: 0.47 },
  { color: 'rgba(32, 208, 154, .94)', fx: 0.34, fy: 0.52, px: 5.2, py: 3.1, ampX: 0.7, ampY: 0.92, radius: 0.42, pulseF: 0.72 },
  { color: 'rgba(142, 255, 218, .9)', fx: 0.51, fy: 0.23, px: 2.8, py: 4.6, ampX: 0.88, ampY: 0.76, radius: 0.48, pulseF: 0.56 },
  { color: 'rgba(24, 178, 136, .86)', fx: 0.21, fy: 0.47, px: 4.4, py: 1.8, ampX: 0.73, ampY: 0.84, radius: 0.36, pulseF: 0.83 },
  { color: 'rgba(86, 250, 205, .92)', fx: 0.38, fy: 0.29, px: 0.4, py: 5.5, ampX: 0.9, ampY: 0.58, radius: 0.4, pulseF: 0.68 },
] as const;

/**
 * The green aurora that sits over an image while it is being processed.
 * `fadeOutAt` is a `performance.now()` stamp: from there the field fades over
 * 900 ms so the finished pixels can show through.
 */
export function AuroraField({ fadeOutAt }: { fadeOutAt?: number }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const fadeOutRef = useRef(fadeOutAt);
  fadeOutRef.current = fadeOutAt;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const size = 240;
    canvas.width = size;
    canvas.height = size;
    const buffer = document.createElement('canvas');
    buffer.width = size;
    buffer.height = size;
    const auroraCtx = buffer.getContext('2d');
    if (!auroraCtx) return;

    const grain = document.createElement('canvas');
    grain.width = 64;
    grain.height = 64;
    const grainCtx = grain.getContext('2d');
    let grainPattern: CanvasPattern | null = null;
    if (grainCtx) {
      const pixels = grainCtx.createImageData(64, 64);
      for (let index = 0; index < pixels.data.length; index += 4) {
        const value = 100 + Math.random() * 155;
        pixels.data[index] = value;
        pixels.data[index + 1] = value;
        pixels.data[index + 2] = value;
        pixels.data[index + 3] = Math.random() * 255;
      }
      grainCtx.putImageData(pixels, 0, 0);
      grainPattern = ctx.createPattern(grain, 'repeat');
    }

    let frame = 0;
    let raf = 0;
    const started = performance.now();
    const draw = (now: number) => {
      const fadeStart = fadeOutRef.current;
      const fadeProgress = fadeStart == null ? 0 : Math.min(1, Math.max(0, (now - fadeStart) / 900));
      canvas.style.opacity = String((1 - fadeProgress) * 0.9);
      const flowTime = (now - started) / 1000;
      auroraCtx.clearRect(0, 0, size, size);
      auroraCtx.globalCompositeOperation = 'screen';
      for (const orb of AURORA_ORBS) {
        const cx = 120 + Math.sin(flowTime * orb.fx + orb.px) * 120 * orb.ampX;
        const cy = 120 + Math.cos(flowTime * orb.fy + orb.py) * 120 * orb.ampY;
        const radius = 240 * orb.radius * (0.9 + 0.14 * Math.sin(flowTime * orb.pulseF));
        const gradient = auroraCtx.createRadialGradient(cx, cy, 0, cx, cy, radius);
        gradient.addColorStop(0, orb.color);
        gradient.addColorStop(0.38, orb.color);
        gradient.addColorStop(1, 'rgba(11, 12, 14, 0)');
        auroraCtx.fillStyle = gradient;
        auroraCtx.fillRect(0, 0, size, size);
      }

      ctx.clearRect(0, 0, size, size);
      ctx.globalCompositeOperation = 'screen';
      ctx.filter = 'blur(11px) saturate(145%)';
      ctx.globalAlpha = 0.96;
      ctx.drawImage(buffer, -size * 0.12, -size * 0.12, size * 1.24, size * 1.24);
      ctx.filter = 'none';

      const reveal = 0.86 + 0.14 * Math.sin(flowTime * 0.72);
      ctx.globalAlpha = 0.035 * (1 - reveal * 0.25);
      if (grainPattern) {
        ctx.fillStyle = grainPattern;
        ctx.fillRect(0, 0, size, size);
      }
      ctx.globalAlpha = 1;
      frame += 1;
      if (frame % 90 === 0) grainPattern = grainPattern && ctx.createPattern(grain, 'repeat');
      raf = window.requestAnimationFrame(draw);
    };
    raf = window.requestAnimationFrame(draw);
    return () => window.cancelAnimationFrame(raf);
  }, []);

  return <canvas ref={canvasRef} className={styles.aurora} aria-hidden="true" />;
}

/** Blurred backdrop + aurora together: what「正在处理这张图」looks like. */
export function ProcessingOverlay({ fadeOutAt, veil = true }: { fadeOutAt?: number; veil?: boolean }) {
  return (
    <>
      {veil && <span className={styles.veil} aria-hidden="true" />}
      <AuroraField fadeOutAt={fadeOutAt} />
    </>
  );
}
