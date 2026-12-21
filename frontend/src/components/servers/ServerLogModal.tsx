import type React from 'react';
import { useEffect, useRef, useState } from 'react';
import type { ServerInstance } from '../../types/flow';
import { MaterialIcon } from '../MaterialIcon';
import { STATUS_LABELS } from './serverConfigDefaults';

interface ServerLogModalProps {
  server: ServerInstance;
  onClose: () => void;
}

export const ServerLogModal: React.FC<ServerLogModalProps> = ({ server, onClose }) => {
  const [logCopied, setLogCopied] = useState(false);
  const logPreRef = useRef<HTMLPreElement | null>(null);
  const logModalLines = server.runtime?.logs || [];

  useEffect(() => {
    if (!logPreRef.current) return;
    const el = logPreRef.current;
    el.scrollTop = el.scrollHeight;
  }, [server.id, logModalLines.length]);

  return (
    <div
      className="flow-modal-backdrop"
      onClick={onClose}
    >
      <div
        className="flow-modal-card server-log-modal"
        role="dialog"
        aria-modal="true"
        aria-label={`${server.name} CLI 日志`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="server-log-modal-header">
          <div className="server-log-modal-title">
            <MaterialIcon name="terminal" size={18} style={{ color: '#a8c7fa', flexShrink: 0 }} />
            <h3>{server.name} · CLI 日志</h3>
            <span
              className="forge-micro-badge"
              style={{ color: STATUS_LABELS[server.status].color, flexShrink: 0 }}
            >
              {STATUS_LABELS[server.status].label}
            </span>
          </div>
          <div className="server-log-modal-actions">
            <button
              type="button"
              className="server-config-btn"
              disabled={logModalLines.length === 0}
              onClick={() => {
                const text = logModalLines.join('\n');
                navigator.clipboard
                  ?.writeText(text)
                  .then(() => {
                    setLogCopied(true);
                    window.setTimeout(() => setLogCopied(false), 1600);
                  })
                  .catch(() => {});
              }}
            >
              <MaterialIcon name={logCopied ? 'check' : 'content_copy'} size={14} />
              <span>{logCopied ? '已复制' : '复制'}</span>
            </button>
            <button
              type="button"
              className="mini-icon-btn"
              onClick={onClose}
              aria-label="关闭日志窗口"
            >
              <MaterialIcon name="close" size={18} />
            </button>
          </div>
        </div>

        <div className="server-log-modal-meta">
          <span>阶段：{server.runtime?.phase || '—'}</span>
          {server.runtime?.detail && (
            <span
              style={{
                color: server.runtime?.error ? '#f28b82' : 'rgba(255,255,255,0.72)',
              }}
            >
              {server.runtime.detail}
            </span>
          )}
        </div>

        {logModalLines.length > 0 ? (
          <pre ref={logPreRef} className="modal-runtime-logs server-log-modal-pre">
            {logModalLines.join('\n')}
          </pre>
        ) : (
          <div className="server-log-modal-empty">暂无 CLI 日志输出</div>
        )}

        <div className="server-create-footer">
          <span style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.5)' }}>
            共 {logModalLines.length} 行 · 实时同步（按 Esc 关闭）
          </span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {logModalLines.length > 0 && (
              <button
                type="button"
                className="server-config-btn"
                onClick={() => {
                  if (logPreRef.current) {
                    logPreRef.current.scrollTop = logPreRef.current.scrollHeight;
                  }
                }}
              >
                <MaterialIcon name="vertical_align_bottom" size={14} />
                <span>滚动到底部</span>
              </button>
            )}
            <button
              type="button"
              className="server-config-btn"
              onClick={onClose}
            >
              关闭
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
