import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { apiClient, subscribeWorkspaceEvents } from '../services/apiClient';
import type {
  TrainingJob,
  TrainingJobTelemetry,
  TrainingLogLine,
  TrainingLossPoint,
  TrainingSystemStats,
} from '../types/flow';
import { MaterialIcon } from './MaterialIcon';
import { RollingNumber } from './training/RollingNumber';

interface TrainingJobDetailModalProps {
  job: TrainingJob | null;
  phaseLabel: string;
  phaseColor: string;
  nowMs: number;
  onClose: () => void;
  onPause?: (jobId: string) => void;
  onStop: (jobId: string) => void;
  onRetry: (jobId: string) => void;
  onOpenSample: (sampleIndex: number) => void;
  onSaveTemplate?: (job: TrainingJob) => void;
  onToast: (msg: string) => void;
  disableEscape?: boolean;
}

const SPEED_UNIT_RE = /^([0-9]+(?:\.[0-9]+)?)\s*(s\/it|it\/s)$/i;

export function formatTrainingSpeed(
  speedItPerSec?: number | null,
  speedText?: string | null
): string {
  const text = (speedText || '').trim();
  if (text) {
    const m = SPEED_UNIT_RE.exec(text);
    if (m) {
      const val = Number(m[1]);
      const unit = m[2].toLowerCase();
      if (unit === 'it/s' && Number.isFinite(val) && val > 0 && val < 1) {
        return `${(1 / val).toFixed(2)} s/it`;
      }
      if (unit === 's/it' && Number.isFinite(val) && val > 0 && val < 1) {
        return `${(1 / val).toFixed(2)} it/s`;
      }
    }
    return text;
  }
  const num = Number(speedItPerSec ?? 0);
  if (!Number.isFinite(num) || num <= 0) return '0 it/s';
  if (num < 1) return `${(1 / num).toFixed(2)} s/it`;
  return `${Number(num.toFixed(2))} it/s`;
}

export function formatEpochRemainingSteps(
  job: Pick<TrainingJob, 'currentEpoch' | 'epochs' | 'step' | 'totalSteps'>
): string {
  const stepsPerEpoch =
    job.epochs > 0 && job.totalSteps > 0 ? Math.max(1, Math.round(job.totalSteps / job.epochs)) : 0;
  if (stepsPerEpoch <= 0) return '—';
  let epochStep = 0;
  if (job.step > 0) {
    const offset = job.currentEpoch >= 1 ? job.step - (job.currentEpoch - 1) * stepsPerEpoch : -1;
    epochStep = offset >= 1 && offset <= stepsPerEpoch ? offset : ((job.step - 1) % stepsPerEpoch) + 1;
  }
  const remaining = Math.max(0, stepsPerEpoch - epochStep);
  return `${remaining} / ${stepsPerEpoch}`;
}

const GIB = 1024 ** 3;

function fmtGb(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0.0';
  return (bytes / GIB).toFixed(1);
}

function resourceBarColor(pct: number): string {
  if (pct >= 95) return '#f28b82';
  if (pct >= 85) return '#fdd663';
  return '#4f8ff7';
}

export const ResourceStatsBar: React.FC<{
  stats?: TrainingSystemStats | null;
  live?: boolean;
}> = ({ stats, live = false }) => {
  if (!stats) return null;
  const hasAny =
    stats.vramTotal > 0 || stats.ramTotal > 0 || stats.diskTotal > 0 || stats.diskFree > 0;
  if (!hasAny) return null;

  const vramPct =
    stats.vramTotal > 0 ? Math.min(100, Math.max(0, (stats.vramUsed / stats.vramTotal) * 100)) : 0;
  const vramPeakPct =
    stats.vramTotal > 0 && stats.vramPeak > 0
      ? Math.min(100, Math.max(0, (stats.vramPeak / stats.vramTotal) * 100))
      : 0;
  const ramPct =
    stats.ramTotal > 0 ? Math.min(100, Math.max(0, (stats.ramUsed / stats.ramTotal) * 100)) : 0;
  const ramPeakPct =
    stats.ramTotal > 0 && stats.ramPeak > 0
      ? Math.min(100, Math.max(0, (stats.ramPeak / stats.ramTotal) * 100))
      : 0;
  const diskPct =
    stats.diskTotal > 0 ? Math.min(100, Math.max(0, (stats.diskUsed / stats.diskTotal) * 100)) : 0;

  const sensorItems: Array<{ label: string; value: string; hot?: boolean; warm?: boolean }> = [];
  const gpuTemp = stats.gpuTemp || 0;
  const cpuTemp = stats.cpuTemp || 0;
  const gpuFan = stats.gpuFan || 0;
  const fanRpm = stats.fanRpm || 0;
  const gpuUtil = stats.gpuUtil || 0;
  const gpuPower = stats.gpuPower || 0;
  const gpuPowerLimit = stats.gpuPowerLimit || 0;
  if (gpuTemp > 0) {
    sensorItems.push({
      label: 'GPU 温度',
      value: `${Math.round(gpuTemp)}°C`,
      hot: gpuTemp >= 85,
      warm: gpuTemp >= 75,
    });
  }
  if (cpuTemp > 0) {
    sensorItems.push({
      label: 'CPU 温度',
      value: `${Math.round(cpuTemp)}°C`,
      hot: cpuTemp >= 90,
      warm: cpuTemp >= 80,
    });
  }
  if (gpuFan > 0) {
    sensorItems.push({ label: 'GPU 风扇', value: `${Math.round(gpuFan)}%` });
  }
  if (fanRpm > 0) {
    sensorItems.push({ label: '系统风扇', value: `${Math.round(fanRpm)} RPM` });
  }
  if (gpuUtil > 0) {
    sensorItems.push({ label: 'GPU 负载', value: `${Math.round(gpuUtil)}%` });
  }
  if (gpuPower > 0) {
    sensorItems.push({
      label: 'GPU 功耗',
      value:
        gpuPowerLimit > 0
          ? `${Math.round(gpuPower)} / ${Math.round(gpuPowerLimit)} W`
          : `${Math.round(gpuPower)} W`,
    });
  }

  const timeLabel = stats.updatedAt ? fmtTs(stats.updatedAt).slice(6) : '';

  return (
    <div className="train-resource-bar">
      <div className="train-resource-head">
        <span className="train-resource-device">
          <MaterialIcon name="memory" size={14} style={{ color: '#a8c7fa' }} />
          <span>{stats.deviceName || '训练机资源'}</span>
        </span>
        <span style={{ fontSize: 11, color: live ? '#34d399' : 'rgba(255,255,255,0.46)' }}>
          {live ? `实时${timeLabel ? ` · ${timeLabel}` : ''}` : `最后快照${timeLabel ? ` · ${timeLabel}` : ''}`}
        </span>
      </div>
      <div className="train-resource-grid">
        {stats.vramTotal > 0 && (
          <div
            className="train-resource-item"
            title={
              stats.vramPeak > 0
                ? `VRAM 峰值 ${fmtGb(stats.vramPeak)} / ${fmtGb(stats.vramTotal)} GB (${vramPeakPct.toFixed(0)}%)`
                : undefined
            }
          >
            <div className="train-resource-label">
              <span>VRAM</span>
              <strong>
                {fmtGb(stats.vramUsed)} / {fmtGb(stats.vramTotal)} GB
              </strong>
            </div>
            <div className="train-resource-track">
              <div
                className="train-resource-fill"
                style={{ width: `${vramPct}%`, background: resourceBarColor(vramPct) }}
              />
              {vramPeakPct > 0 && (
                <div className="train-resource-peak" style={{ left: `calc(${vramPeakPct}% - 1px)` }} />
              )}
            </div>
          </div>
        )}
        {stats.ramTotal > 0 && (
          <div
            className="train-resource-item"
            title={
              stats.ramPeak > 0
                ? `RAM 峰值 ${fmtGb(stats.ramPeak)} / ${fmtGb(stats.ramTotal)} GB`
                : undefined
            }
          >
            <div className="train-resource-label">
              <span>RAM</span>
              <strong>
                {fmtGb(stats.ramUsed)} / {fmtGb(stats.ramTotal)} GB
              </strong>
            </div>
            <div className="train-resource-track">
              <div
                className="train-resource-fill"
                style={{ width: `${ramPct}%`, background: resourceBarColor(ramPct) }}
              />
              {ramPeakPct > 0 && (
                <div className="train-resource-peak" style={{ left: `calc(${ramPeakPct}% - 1px)` }} />
              )}
            </div>
          </div>
        )}
        {(stats.diskTotal > 0 || stats.diskFree > 0) && (
          <div
            className="train-resource-item"
            title={
              stats.diskTotal > 0
                ? `Disk 已用 ${fmtGb(stats.diskUsed)} / ${fmtGb(stats.diskTotal)} GB`
                : undefined
            }
          >
            <div className="train-resource-label">
              <span>Disk</span>
              <strong>
                {stats.diskFree > 0
                  ? `${fmtGb(stats.diskFree)} GB free`
                  : `${fmtGb(stats.diskUsed)} / ${fmtGb(stats.diskTotal)} GB`}
              </strong>
            </div>
            <div className="train-resource-track">
              <div
                className="train-resource-fill"
                style={{ width: `${diskPct}%`, background: resourceBarColor(diskPct) }}
              />
            </div>
          </div>
        )}
      </div>
      {sensorItems.length > 0 && (
        <div className="train-resource-sensors">
          {sensorItems.map((item) => (
            <span
              key={item.label}
              className={`train-resource-sensor${item.hot ? ' is-hot' : item.warm ? ' is-warm' : ''}`}
            >
              <span>{item.label}</span>
              <strong>{item.value}</strong>
            </span>
          ))}
        </div>
      )}
    </div>
  );
};

function isRunningPhase(phase: TrainingJob['phase']): boolean {
  return phase === 'training';
}

function fmtTs(ms?: number | null): string {
  if (!ms || ms <= 0) return '—';
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return '—';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function fmtDuration(startMs?: number | null, endMs?: number | null, nowMs?: number): string {
  if (!startMs || startMs <= 0) return '—';
  const end = endMs && endMs > 0 ? endMs : nowMs ?? Date.now();
  const sec = Math.max(0, Math.round((end - startMs) / 1000));
  if (sec < 60) return `${sec}s`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m ${sec % 60}s`;
  return `${Math.floor(sec / 3600)}h ${String(Math.floor((sec % 3600) / 60)).padStart(2, '0')}m`;
}

function logLineClass(text: string): string {
  const lower = text.toLowerCase();
  if (
    lower.includes('traceback') ||
    lower.includes('error:') ||
    lower.includes('exception') ||
    lower.includes('oom') ||
    lower.includes('failed')
  ) {
    return 'train-log-line is-error';
  }
  if (lower.includes('warning') || lower.includes('warn:')) {
    return 'train-log-line is-warn';
  }
  if (
    lower.includes('epoch ') ||
    lower.includes('saving ') ||
    lower.includes('saved ') ||
    lower.includes('sample')
  ) {
    return 'train-log-line is-highlight';
  }
  return 'train-log-line';
}

const LossSparkline: React.FC<{ points: TrainingLossPoint[] }> = ({ points }) => {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [minHovered, setMinHovered] = useState(false);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [wrapWidth, setWrapWidth] = useState<number>(680);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const update = () => {
      const next = Math.round(el.clientWidth);
      if (next > 0) setWrapWidth(next);
    };
    update();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  if (points.length < 2) return null;

  const w = Math.max(320, wrapWidth);
  const h = 160;
  const padLeft = 52;
  const padRight = 14;
  const padTop = 12;
  const padBottom = 24;
  const plotW = w - padLeft - padRight;
  const plotH = h - padTop - padBottom;

  const minStep = 0;
  const maxStep = Math.max(1, points[points.length - 1].step);
  const stepSpan = Math.max(1, maxStep - minStep);

  const losses = points.map((p) => p.loss);
  const minLoss = Math.min(...losses);
  const maxLoss = Math.max(...losses);
  const lossSpan = Math.max(1e-6, maxLoss - minLoss);

  const toX = (step: number) => padLeft + ((step - minStep) / stepSpan) * plotW;
  const toY = (loss: number) => padTop + plotH - ((loss - minLoss) / lossSpan) * plotH;

  const minPoint = points[losses.indexOf(minLoss)];
  const minX = toX(minPoint.step);
  const minY = toY(minPoint.loss);
  const minLabel = `最低 ${minLoss.toFixed(4)} · ${
    minPoint.epoch > 0 ? `Epoch ${minPoint.epoch} 检查点` : '未知 Epoch 检查点'
  }`;
  const minLabelWidth = Array.from(minLabel).reduce(
    (sum, ch) => sum + (ch.charCodeAt(0) > 127 ? 10.2 : 5.9),
    0
  ) + 16;
  const minLabelX = Math.min(
    Math.max(padLeft + 2, minX - minLabelWidth / 2),
    w - padRight - minLabelWidth - 2
  );
  const minLabelY = minY - 11 < padTop + 15 ? minY + 21 : minY - 11;

  const path = points
    .map((p, idx) => `${idx === 0 ? 'M' : 'L'} ${toX(p.step).toFixed(1)} ${toY(p.loss).toFixed(1)}`)
    .join(' ');

  const yTicks = [0, 1, 2, 3].map((i) => {
    const val = minLoss + (lossSpan * (3 - i)) / 3;
    return { val, y: padTop + (plotH * i) / 3 };
  });

  const xTickCount = 5;
  const xTicks = Array.from({ length: xTickCount + 1 }, (_, i) => {
    const stepVal = Math.round(minStep + (stepSpan * i) / xTickCount);
    return { step: stepVal, x: padLeft + (plotW * i) / xTickCount };
  });

  const hoveredPoint = hoverIdx !== null && points[hoverIdx] ? points[hoverIdx] : null;
  const latest = points[points.length - 1];

  return (
    <div className="train-detail-section">
      <div className="train-detail-section-head">
        <span>Loss 曲线（{points.length} 个采样点）</span>
        <span style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.56)' }}>
          {hoveredPoint
            ? `Step ${hoveredPoint.step}${hoveredPoint.epoch ? ` (e${hoveredPoint.epoch})` : ''} · Loss ${hoveredPoint.loss.toFixed(4)}`
            : `最低 ${minLoss.toFixed(4)}${
                minPoint.epoch > 0 ? ` (Epoch ${minPoint.epoch} 检查点)` : ''
              } · 最高 ${maxLoss.toFixed(4)} · 最新 ${latest.loss.toFixed(4)} (Step ${latest.step})`}
        </span>
      </div>
      <div
        ref={wrapRef}
        className="train-loss-chart-wrap"
        onPointerMove={(e) => {
          const svgEl = svgRef.current;
          const ctm = svgEl?.getScreenCTM();
          let relSvgX: number;
          let relSvgY: number;
          if (ctm) {
            const pt = new DOMPoint(e.clientX, e.clientY).matrixTransform(ctm.inverse());
            relSvgX = pt.x;
            relSvgY = pt.y;
          } else {
            const rect = e.currentTarget.getBoundingClientRect();
            relSvgX = ((e.clientX - rect.left) / Math.max(1, rect.width)) * w;
            relSvgY = ((e.clientY - rect.top) / Math.max(1, rect.height)) * h;
          }
          const targetStep = minStep + ((relSvgX - padLeft) / plotW) * stepSpan;
          let bestIdx = 0;
          let bestDist = Infinity;
          for (let i = 0; i < points.length; i++) {
            const d = Math.abs(points[i].step - targetStep);
            if (d < bestDist) {
              bestDist = d;
              bestIdx = i;
            }
          }
          setHoverIdx(bestIdx);
          setMinHovered(Math.hypot(relSvgX - minX, relSvgY - minY) <= 10);
        }}
        onPointerLeave={() => {
          setHoverIdx(null);
          setMinHovered(false);
        }}
      >
        <svg ref={svgRef} viewBox={`0 0 ${w} ${h}`} className="train-loss-chart">
          {yTicks.map((t, i) => (
            <g key={i}>
              <line
                x1={padLeft}
                x2={w - padRight}
                y1={t.y}
                y2={t.y}
                stroke="rgba(255,255,255,0.08)"
                strokeDasharray="3 3"
              />
              <text
                x={padLeft - 6}
                y={t.y + 3.5}
                textAnchor="end"
                fill="rgba(255,255,255,0.48)"
                fontSize="10"
                fontFamily="var(--font-mono, monospace)"
              >
                {t.val.toFixed(3)}
              </text>
            </g>
          ))}
          {xTicks.map((t, i) => (
            <g key={i}>
              <line
                x1={t.x}
                x2={t.x}
                y1={padTop}
                y2={padTop + plotH}
                stroke="rgba(255,255,255,0.05)"
              />
              <text
                x={t.x}
                y={h - 7}
                textAnchor={i === 0 ? 'start' : i === xTicks.length - 1 ? 'end' : 'middle'}
                fill="rgba(255,255,255,0.48)"
                fontSize="10"
                fontFamily="var(--font-mono, monospace)"
              >
                {t.step}
              </text>
            </g>
          ))}
          <path d={path} fill="none" stroke="#34d399" strokeWidth="1.8" strokeLinejoin="round" />
          <g className="train-loss-min-marker">
            <circle cx={minX} cy={minY} r="6" fill="rgba(253,214,99,0.18)" />
            <circle
              cx={minX}
              cy={minY}
              r="3.5"
              fill="#fdd663"
              stroke="#111318"
              strokeWidth="1.5"
            />
            <circle
              cx={minX}
              cy={minY}
              r="10"
              fill="transparent"
              pointerEvents="all"
              style={{ cursor: 'pointer' }}
            />
            {minHovered && (
              <g pointerEvents="none">
                <rect
                  x={minLabelX}
                  y={minLabelY - 10}
                  width={minLabelWidth}
                  height="16"
                  rx="4"
                  fill="rgba(17,19,24,0.92)"
                  stroke="rgba(253,214,99,0.45)"
                />
                <text
                  x={minLabelX + minLabelWidth / 2}
                  y={minLabelY + 1.5}
                  textAnchor="middle"
                  fill="#fdd663"
                  fontSize="10"
                  fontFamily="var(--font-mono, monospace)"
                >
                  {minLabel}
                </text>
              </g>
            )}
          </g>
          {hoveredPoint && (
            <g>
              <line
                x1={toX(hoveredPoint.step)}
                x2={toX(hoveredPoint.step)}
                y1={padTop}
                y2={padTop + plotH}
                stroke="rgba(168,199,250,0.45)"
                strokeDasharray="2 2"
              />
              <circle
                cx={toX(hoveredPoint.step)}
                cy={toY(hoveredPoint.loss)}
                r="3.5"
                fill="#34d399"
                stroke="#111318"
                strokeWidth="1.5"
              />
            </g>
          )}
        </svg>
      </div>
    </div>
  );
};

export const TrainingJobDetailModal: React.FC<TrainingJobDetailModalProps> = ({
  job,
  phaseLabel,
  phaseColor,
  nowMs,
  onClose,
  onPause,
  onStop,
  onRetry,
  onOpenSample,
  onSaveTemplate,
  onToast,
  disableEscape = false,
}) => {
  const [lines, setLines] = useState<TrainingLogLine[]>([]);
  const [cursor, setCursor] = useState(0);
  const [syncing, setSyncing] = useState(false);
  const [paused, setPaused] = useState(false);
  const [autoScroll, setAutoScroll] = useState(true);
  const [blockedReason, setBlockedReason] = useState('');
  const [fetchError, setFetchError] = useState('');
  const [telemetry, setTelemetry] = useState<TrainingJobTelemetry | null>(null);
  const [totalBuffered, setTotalBuffered] = useState(0);

  const cursorRef = useRef(0);
  const logBoxRef = useRef<HTMLDivElement | null>(null);

  const jobId = job?.id || '';
  const jobIsRunning = job ? isRunningPhase(job.phase) : false;

  const applyLogPayload = useCallback(
    (payload: {
      lines?: TrainingLogLine[];
      next?: number;
      totalBuffered?: number;
      telemetry?: TrainingJobTelemetry | null;
      reset?: boolean;
    }) => {
      if (!jobId) return;
      if (payload.telemetry) setTelemetry(payload.telemetry);
      if (typeof payload.totalBuffered === 'number') setTotalBuffered(payload.totalBuffered);
      const incoming = payload.lines || [];
      const streamReset =
        payload.reset ||
        (typeof payload.next === 'number' && payload.next < cursorRef.current);
      if (streamReset) {
        setLines(incoming);
      } else if (incoming.length > 0) {
        setLines((prev) => {
          const seen = new Set(prev.map((x) => x.line));
          const merged = [...prev];
          for (const item of incoming) {
            if (item.line > 0 && seen.has(item.line)) continue;
            merged.push(item);
            if (item.line > 0) seen.add(item.line);
          }
          return merged.length > 800 ? merged.slice(-800) : merged;
        });
      }
      if (typeof payload.next === 'number' && (streamReset || payload.next >= cursorRef.current)) {
        cursorRef.current = payload.next;
        setCursor(payload.next);
      }
    },
    [jobId]
  );

  const pullLogs = useCallback(
    async (reset = false, refresh = false) => {
      if (!jobId) return;
      const sinceVal = reset ? 0 : cursorRef.current;
      if (refresh) setSyncing(true);
      try {
        const res = await apiClient.getTrainingJobLogs(jobId, sinceVal, refresh);
        const streamReset = !reset && res.next < cursorRef.current;
        const hasNew =
          reset ||
          streamReset ||
          res.next > cursorRef.current ||
          (res.lines && res.lines.length > 0);
        if (hasNew) {
          if (streamReset) {
            const full = await apiClient.getTrainingJobLogs(jobId, 0, false);
            applyLogPayload({
              lines: full.lines || [],
              next: full.next,
              totalBuffered: full.totalBuffered || 0,
              telemetry: full.telemetry || null,
              reset: true,
            });
          } else {
            applyLogPayload({
              lines: res.lines || [],
              next: res.next,
              totalBuffered: res.totalBuffered || 0,
              telemetry: res.telemetry || null,
              reset,
            });
          }
        }
        setBlockedReason(res.blocked ? res.reason || '任务未在运行中，仅显示已缓存日志' : '');
        setFetchError(res.error || '');
      } catch (err) {
        setFetchError(err instanceof Error ? err.message : String(err));
      } finally {
        if (refresh) setSyncing(false);
      }
    },
    [jobId, applyLogPayload]
  );

  // Lazy open: immediately read locally cached logs + Loss curve (zero Modal HTTP hit).
  useEffect(() => {
    if (!jobId) return;
    cursorRef.current = 0;
    setCursor(0);
    setLines([]);
    setPaused(false);
    setBlockedReason('');
    setFetchError('');
    setTelemetry(null);
    void pullLogs(true, false);
  }, [jobId, pullLogs]);

  // SSE push from the backend log worker: one event refreshes metrics, loss curve and logs together.
  useEffect(() => {
    if (!jobId || !jobIsRunning || paused) return;
    const unsubscribe = subscribeWorkspaceEvents(
      (ev) => {
        if (ev.type !== 'training.log_updated') return;
        const payload = ev.payload as {
          jobId?: string;
          lines?: TrainingLogLine[];
          next?: number;
          totalBuffered?: number;
          telemetry?: TrainingJobTelemetry | null;
        };
        if (payload.jobId !== jobId) return;
        applyLogPayload(payload);
      },
      () => {
        void pullLogs(false, false);
      }
    );
    return unsubscribe;
  }, [jobId, jobIsRunning, paused, applyLogPayload, pullLogs]);

  // Safety-net local-cache polling (SSE is primary); only applies when a new log line exists.
  useEffect(() => {
    if (!jobId || !jobIsRunning || paused) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      void pullLogs(false, false);
    }, 5000);
    return () => window.clearInterval(timer);
  }, [jobId, jobIsRunning, paused, pullLogs]);

  // Auto-scroll to bottom when new lines arrive
  useEffect(() => {
    if (!autoScroll || !logBoxRef.current) return;
    logBoxRef.current.scrollTop = logBoxRef.current.scrollHeight;
  }, [lines.length, autoScroll]);

  // Escape to close
  useEffect(() => {
    if (!job || disableEscape) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      onClose();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [job, disableEscape, onClose]);

  const hfFileCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const f of job?.hfBackup?.files || []) {
      const k = String(f.kind || 'other');
      counts[k] = (counts[k] || 0) + 1;
    }
    return counts;
  }, [job?.hfBackup?.files]);

  if (!job) return null;

  const activeRunTime =
    job.phase === 'modal_starting' ||
    job.phase === 'uploading' ||
    job.phase === 'training';
  const startMs = job.startedAt || (activeRunTime ? job.createdAt : null);
  const sampleCfg = (job.sampleConfig || {}) as Record<string, unknown>;
  const remoteDatasetPath = String(sampleCfg.remoteDatasetPath || '');
  const remoteControlPath = String(sampleCfg.remoteControlPath || '');
  const remoteRefsDir = String(sampleCfg.remoteRefsDir || '');
  const samplingActive = job.phase === 'training' && telemetry?.stage === '采样';
  const latestLossPoint =
    telemetry?.lossHistory && telemetry.lossHistory.length > 0
      ? telemetry.lossHistory[telemetry.lossHistory.length - 1]
      : null;
  const liveStep = telemetry?.step && telemetry.step > 0 ? telemetry.step : job.step;
  const liveTotalSteps =
    telemetry?.totalSteps && telemetry.totalSteps > 0 ? telemetry.totalSteps : job.totalSteps;
  const liveEpoch = telemetry?.epoch && telemetry.epoch > 0 ? telemetry.epoch : job.currentEpoch;
  const liveEpochs = telemetry?.epochs && telemetry.epochs > 0 ? telemetry.epochs : job.epochs;
  const displayLoss =
    telemetry?.loss && telemetry.loss > 0
      ? telemetry.loss
      : latestLossPoint
        ? latestLossPoint.loss
        : job.loss;
  const liveLr = telemetry?.lr || job.lr;
  const liveSpeedItPerSec =
    telemetry?.speedItPerSec && telemetry.speedItPerSec > 0
      ? telemetry.speedItPerSec
      : job.speedItPerSec;
  const liveEtaSec = telemetry?.etaSec && telemetry.etaSec > 0 ? telemetry.etaSec : job.etaSec;
  const liveMetricJob = {
    currentEpoch: liveEpoch,
    epochs: liveEpochs,
    step: liveStep,
    totalSteps: liveTotalSteps,
  };
  const pct = liveTotalSteps > 0 ? Math.round((liveStep / liveTotalSteps) * 100) : 0;
  const headerPhaseLabel = samplingActive ? '采样中' : phaseLabel;
  const headerPhaseColor = samplingActive ? '#fdd663' : phaseColor;

  const handleCopyLogs = async () => {
    const text = lines.map((l) => l.text).join('\n');
    try {
      await navigator.clipboard.writeText(text);
      onToast(`已复制 ${lines.length} 行日志`);
    } catch {
      onToast('复制日志失败，请检查剪贴板权限');
    }
  };

  return createPortal(
    <div className="flow-modal-backdrop" onClick={onClose}>
      <div
        className="train-detail-modal"
        role="dialog"
        aria-modal="true"
        aria-label={`训练任务详情 ${job.loraName || job.datasetName}`}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="train-detail-header">
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, minWidth: 0 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <span className="train-detail-title">{job.loraName || job.datasetName}</span>
              <span className="forge-micro-badge">{job.id}</span>
              {job.fizgigRunId && <span className="forge-micro-badge">run: {job.fizgigRunId}</span>}
              {job.targetLora && job.targetLora !== job.loraName && (
                <span
                  className="forge-micro-badge"
                  style={{ color: '#a8c7fa', borderColor: 'rgba(168,199,250,0.35)' }}
                >
                  仓库组：{job.targetLora}
                </span>
              )}
              <span
                className="forge-micro-badge"
                style={{ color: headerPhaseColor, borderColor: `${headerPhaseColor}55` }}
              >
                {headerPhaseLabel}
              </span>
            </div>
            <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.58)' }}>
              训练集：{job.datasetName} · 节点：{job.serverName} ·{' '}
              {telemetry?.systemStats?.deviceName || job.systemStats?.deviceName || job.gpu}
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
            {onSaveTemplate && (
              <button
                type="button"
                className="train-hf-link-pill"
                style={{ height: 30 }}
                title="将当前训练任务参数保存为训练模板"
                onClick={() => onSaveTemplate(job)}
              >
                <MaterialIcon name="save" size={13} />
                <span>存为模板</span>
              </button>
            )}
            {activeRunTime && onPause && (
              <button
                type="button"
                className="train-hf-link-pill"
                style={{ height: 30, background: 'rgba(253,214,99,0.16)', color: '#fdd663' }}
                title="调用 Fizgig 在当前 epoch 结束时保存 state 并暂停"
                onClick={() => onPause(job.id)}
              >
                <MaterialIcon name="pause" size={13} />
                <span>暂停</span>
              </button>
            )}
            {activeRunTime && (
              <button
                type="button"
                className="train-hf-link-pill"
                style={{ height: 30, background: 'rgba(242,139,130,0.16)', color: '#f28b82' }}
                onClick={() => onStop(job.id)}
              >
                停止
              </button>
            )}
            {(job.phase === 'stopped' || job.phase === 'failed' || job.phase === 'blocked') && (
              <button
                type="button"
                className="train-hf-link-pill"
                style={{ height: 30 }}
                onClick={() => onRetry(job.id)}
              >
                重试
              </button>
            )}
            <button type="button" className="mini-icon-btn" onClick={onClose} aria-label="关闭详情">
              <MaterialIcon name="close" size={18} />
            </button>
          </div>
        </div>

        {/* Scrollable body */}
        <div className="train-detail-body">
          {/* Progress + Metrics */}
          <div className="train-detail-section">
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 12,
                fontSize: 12,
                color: 'rgba(255,255,255,0.72)',
                marginBottom: 6,
              }}
            >
              <span style={{ flexShrink: 0, whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>
                Step {liveStep}/{liveTotalSteps} ({pct}%)
              </span>
              <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                开始 {fmtTs(startMs)} · 结束 {activeRunTime ? '进行中' : fmtTs(job.endedAt)} ·{' '}
                {activeRunTime ? '已运行' : '总时长'}{' '}
                {fmtDuration(startMs, activeRunTime ? null : job.endedAt, nowMs)}
              </span>
            </div>
            <div className="train-progress-track">
              <div className="train-progress-fill" style={{ width: `${pct}%` }} />
            </div>
            <div className="train-metric-grid" style={{ marginTop: 10 }}>
              <div className="train-metric-box">
                <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>Epoch</div>
                <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                  <RollingNumber value={`${liveEpoch}/${liveEpochs}`} />
                </div>
              </div>
              <div className="train-metric-box">
                <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>Loss</div>
                <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                  <RollingNumber value={displayLoss} />
                </div>
              </div>
              <div className="train-metric-box">
                <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>学习率 LR</div>
                <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                  <RollingNumber value={liveLr} />
                </div>
              </div>
              <div className="train-metric-box">
                <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>训练速度</div>
                <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                  <RollingNumber value={formatTrainingSpeed(liveSpeedItPerSec, telemetry?.speedText)} />
                </div>
              </div>
              <div className="train-metric-box">
                <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>本轮剩余步数</div>
                <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                  <RollingNumber value={formatEpochRemainingSteps(liveMetricJob)} />
                </div>
              </div>
              <div className="train-metric-box">
                <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.52)' }}>预计剩余 ETA</div>
                <div style={{ fontSize: 14, fontWeight: 600, marginTop: 2 }}>
                  <RollingNumber
                    value={
                      telemetry?.etaText ||
                      (liveEtaSec > 0
                        ? `${Math.floor(liveEtaSec / 60)}m ${liveEtaSec % 60}s`
                        : job.phase === 'completed'
                          ? '已完成'
                          : '—')
                    }
                  />
                </div>
              </div>
            </div>
          </div>

          {/* Machine Resource Usage */}
          <ResourceStatsBar
            stats={telemetry?.systemStats || job.systemStats}
            live={jobIsRunning}
          />

          {/* Loss Curve */}
          {telemetry?.lossHistory && telemetry.lossHistory.length >= 2 && (
            <LossSparkline points={telemetry.lossHistory} />
          )}

          {/* Error Callout */}
          {job.error && (
            <div className="train-job-error">
              <MaterialIcon name="error_outline" size={15} />
              <span>{job.error}</span>
            </div>
          )}

          {/* Incremental Fizgig Console Log */}
          <div className="train-detail-section">
            <div className="train-detail-section-head" style={{ flexWrap: 'wrap', gap: 8 }}>
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <span>Fizgig 训练日志</span>
                <span
                  className="forge-micro-badge"
                  style={{
                    color: jobIsRunning ? (paused ? '#fdd663' : '#34d399') : 'rgba(255,255,255,0.58)',
                    borderColor: jobIsRunning
                      ? paused
                        ? 'rgba(253,214,99,0.4)'
                        : 'rgba(52,211,153,0.4)'
                      : 'rgba(255,255,255,0.16)',
                  }}
                >
                  {jobIsRunning
                    ? paused
                      ? `已暂停 · 游标 #${cursor}`
                      : `增量拉取中 · 游标 #${cursor}`
                    : '未运行 · 禁止远端拉取'}
                </span>
                <span style={{ fontSize: 11, color: 'rgba(255,255,255,0.45)' }}>
                  {lines.length}/{totalBuffered} 行
                </span>
              </div>

              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                <label className="train-log-toggle">
                  <input
                    type="checkbox"
                    checked={autoScroll}
                    onChange={(e) => setAutoScroll(e.target.checked)}
                  />
                  <span>自动滚底</span>
                </label>
                {jobIsRunning && (
                  <>
                    <button
                      type="button"
                      className="train-hf-link-pill"
                      onClick={() => setPaused((v) => !v)}
                    >
                      <MaterialIcon name={paused ? 'play_arrow' : 'pause'} size={13} />
                      <span>{paused ? '继续' : '暂停'}</span>
                    </button>
                    <button
                      type="button"
                      className="train-hf-link-pill"
                      disabled={syncing}
                      onClick={() => void pullLogs(true, true)}
                    >
                      <MaterialIcon name="refresh" size={13} />
                      <span>{syncing ? '同步中…' : '立即拉取'}</span>
                    </button>
                  </>
                )}
                <button
                  type="button"
                  className="train-hf-link-pill"
                  disabled={lines.length === 0}
                  onClick={() => void handleCopyLogs()}
                >
                  <MaterialIcon name="content_copy" size={12} />
                  <span>复制</span>
                </button>
                <button
                  type="button"
                  className="train-hf-link-pill"
                  disabled={lines.length === 0}
                  onClick={() => setLines([])}
                >
                  清屏
                </button>
              </div>
            </div>

            {blockedReason && (
              <div className="train-log-notice">{blockedReason}</div>
            )}
            {fetchError && (
              <div className="train-log-notice is-error">日志拉取异常：{fetchError}</div>
            )}

            <div className="train-log-console" ref={logBoxRef}>
              {lines.length === 0 ? (
                <div className="train-log-empty">
                  {jobIsRunning
                    ? totalBuffered > 0
                      ? `后端已缓存 ${totalBuffered} 行日志，正在同步到前端…（可点右上角「立即拉取」）`
                      : '等待后端后台任务同步日志…（可点右上角「立即拉取」）'
                    : '当前无已缓存日志记录'}
                </div>
              ) : (
                lines.map((entry, idx) => (
                  <div key={`${entry.line}-${idx}`} className={logLineClass(entry.text)}>
                    <span className="train-log-ln">{entry.line || idx + 1}</span>
                    <span className="train-log-txt">{entry.text}</span>
                  </div>
                ))
              )}
            </div>
          </div>

          {/* Training Config & Remote Paths */}
          <div className="train-detail-section">
            <div className="train-detail-section-head">
              <span>训练配置与远端路径</span>
            </div>
            <div className="train-detail-kv-grid">
              <div>
                <span>基座 / 模式</span>
                <strong>
                  {job.family || '—'} · {job.trainMode.toUpperCase()}
                </strong>
              </div>
              <div>
                <span>Rank / Epochs / 分辨率</span>
                <strong>
                  r{job.rank} · {job.epochs}e · {job.megapixels || sampleCfg.megapixels as string || '1.0'} MP
                </strong>
              </div>
              <div>
                <span>触发词</span>
                <strong>{job.triggerWord || '未配置'}</strong>
              </div>
              <div>
                <span>数据集 ID</span>
                <code>
                  {job.datasetId || '—'}
                  {job.datasetSnapshotName && job.datasetSnapshotName !== job.datasetName
                    ? `（创建时快照：${job.datasetSnapshotName}）`
                    : ''}
                </code>
              </div>
              <div>
                <span>验证集 / 采样策略</span>
                <strong>
                  {String(sampleCfg.valCollectionName || '无')} · 每{' '}
                  {String(sampleCfg.everyNEpochs || '默认')}e · 首轮
                  {(job.sampleAtFirst ?? Boolean(sampleCfg.sampleAtFirst ?? false)) ? '开' : '关'}
                </strong>
              </div>
              <div>
                <span>创建时间</span>
                <strong>{fmtTs(job.createdAt)}</strong>
              </div>
              <div>
                <span>HF 归档</span>
                <strong>
                  {job.hfBackup?.repo
                    ? `${job.hfBackup.repo}${job.hfBackup.prefix ? `/${job.hfBackup.prefix}` : ''} (${job.hfBackup.state})`
                    : '尚未归档'}
                  {Object.keys(hfFileCounts).length > 0 &&
                    ` · ${Object.entries(hfFileCounts)
                      .map(([k, n]) => `${k}:${n}`)
                      .join(' / ')}`}
                </strong>
              </div>
              {Boolean(sampleCfg.preset) && (
                <div>
                  <span>训练预设</span>
                  <strong>{String(sampleCfg.preset)}</strong>
                </div>
              )}
              {Boolean(
                sampleCfg.overrides &&
                  typeof sampleCfg.overrides === 'object' &&
                  Object.keys(sampleCfg.overrides as Record<string, unknown>).length > 0
              ) && (
                  <div style={{ gridColumn: '1 / -1' }}>
                    <span>自定义高级参数</span>
                    <code>
                      {Object.entries(sampleCfg.overrides as Record<string, unknown>)
                        .map(([k, v]) => `${k}=${String(v)}`)
                        .join(' · ')}
                    </code>
                  </div>
                )}
              {remoteDatasetPath && (
                <div style={{ gridColumn: '1 / -1' }}>
                  <span>远端训练集目录</span>
                  <code>{remoteDatasetPath}</code>
                </div>
              )}
              {remoteControlPath && (
                <div style={{ gridColumn: '1 / -1' }}>
                  <span>远端 i2i 对照图目录</span>
                  <code>{remoteControlPath}</code>
                </div>
              )}
              {remoteRefsDir && (
                <div style={{ gridColumn: '1 / -1' }}>
                  <span>远端验证参考图目录</span>
                  <code>{remoteRefsDir}</code>
                </div>
              )}
            </div>
          </div>

          {/* Sample Previews */}
          {job.samples.length > 0 && (
            <div className="train-detail-section">
              <div className="train-detail-section-head">
                <span>Epoch 采样预览（{job.samples.length} 张，点击放大对比）</span>
              </div>
              <div style={{ display: 'flex', gap: 10, overflowX: 'auto', paddingBottom: 4 }}>
                {job.samples.map((smp, idx) => (
                  <button
                    key={smp.id}
                    type="button"
                    onClick={() => onOpenSample(idx)}
                    style={{
                      width: 104,
                      height: 124,
                      borderRadius: 10,
                      overflow: 'hidden',
                      position: 'relative',
                      border: '1px solid rgba(255,255,255,0.14)',
                      flexShrink: 0,
                    }}
                  >
                    <img
                      src={smp.thumbnailUrl}
                      alt={smp.prompt}
                      style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                    />
                    <div
                      style={{
                        position: 'absolute',
                        inset: 'auto 0 0 0',
                        padding: '12px 6px 4px',
                        background: 'linear-gradient(transparent, rgba(0,0,0,0.82))',
                        fontSize: 10.5,
                        textAlign: 'left',
                      }}
                    >
                      Epoch {smp.epoch}
                    </div>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>,
    document.body
  );
};
