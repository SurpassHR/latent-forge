import React from 'react';
import type { RemoteTrainingHistoryRun } from '../../types/flow';
import { MaterialIcon } from '../MaterialIcon';
import { formatFullTimestamp, formatRunDuration, formatTimestamp } from './trainingFormatters';

interface TrainingRemoteHistoryProps {
  remoteHistoryRuns: RemoteTrainingHistoryRun[];
  historyExpanded: boolean;
  setHistoryExpanded: React.Dispatch<React.SetStateAction<boolean>>;
  deletingRemoteKey: string | null;
  onDeleteRemoteRun: (item: RemoteTrainingHistoryRun) => Promise<void>;
}

export const TrainingRemoteHistory: React.FC<TrainingRemoteHistoryProps> = ({
  remoteHistoryRuns,
  historyExpanded,
  setHistoryExpanded,
  deletingRemoteKey,
  onDeleteRemoteRun,
}) => {
  if (remoteHistoryRuns.length === 0) return null;

  return (
        <div className="train-remote-history">
          <button
            type="button"
            className="train-remote-history-toggle"
            onClick={() => setHistoryExpanded((prev) => !prev)}
          >
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <MaterialIcon name={historyExpanded ? 'expand_less' : 'expand_more'} size={18} />
              <span>Fizgig 远端历史 Runs（{remoteHistoryRuns.length}）</span>
            </span>
            <span style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.52)' }}>
              {historyExpanded ? '收起' : '展开管理 / 清理重名运行'}
            </span>
          </button>

          {historyExpanded && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 10 }}>
              {remoteHistoryRuns.map((item) => {
                const key = `${item.serverId}:${item.id}`;
                const deleting = deletingRemoteKey === key;
                return (
                  <div key={key} className="train-remote-history-row">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <span style={{ fontWeight: 600, fontSize: 13.5 }}>{item.loraName}</span>
                      <span className="forge-micro-badge">{item.serverName}</span>
                      <span className="forge-micro-badge">
                        {item.family ? `${item.family} · ` : ''}
                        r{item.rank} · {item.currentEpoch}/{item.epochs}e · {item.megapixels} MP
                      </span>
                      <span className="forge-micro-badge">{item.result}</span>
                      {item.canContinue && (
                        <span
                          className="forge-micro-badge"
                          style={{ color: '#a8c7fa', borderColor: 'rgba(168,199,250,0.4)' }}
                        >
                          可续训
                        </span>
                      )}
                      {item.startedAt > 0 && (
                        <span
                          className="forge-micro-badge"
                          title={formatFullTimestamp(item.startedAt)}
                        >
                          {formatTimestamp(item.startedAt)}
                          {item.endedAt > item.startedAt
                            ? ` · ${formatRunDuration(item.startedAt, item.endedAt)}`
                            : ''}
                        </span>
                      )}
                    </div>

                    <button
                      type="button"
                      className="mini-icon-btn"
                      disabled={deleting}
                      title="删除远端历史记录及 checkpoint"
                      onClick={() => void onDeleteRemoteRun(item)}
                    >
                      <MaterialIcon name="delete" size={16} />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
  );
};
