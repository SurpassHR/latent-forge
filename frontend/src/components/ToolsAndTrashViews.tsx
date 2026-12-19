import React from 'react';
import type { CollectionItem, MediaAsset } from '../types/flow';
import { MaterialIcon } from './MaterialIcon';

interface TrashViewProps {
  trashedAssets: MediaAsset[];
  trashedCollections: CollectionItem[];
  onRestoreAll: () => void;
  onEmptyTrash: () => void;
  onRestoreOne: (id: string) => void;
  onRestoreCollection: (id: string) => void;
}

export const TrashView: React.FC<TrashViewProps> = ({
  trashedAssets,
  trashedCollections,
  onRestoreAll,
  onEmptyTrash,
  onRestoreOne,
  onRestoreCollection,
}) => {
  const totalCount = trashedAssets.length + trashedCollections.length;

  return (
    <div className="workspace-scroll" style={{ paddingBottom: 120 }}>
      {totalCount === 0 ? (
        <div
          style={{
            height: 'calc(100vh - 240px)',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            gap: 10,
            color: 'rgba(255,255,255,0.52)',
          }}
        >
          <MaterialIcon name="delete" size={40} />
          <span style={{ fontSize: 15 }}>回收站是空的</span>
        </div>
      ) : (
        <div className="fluid-grid">
          {trashedCollections.map((c) => (
            <div
              key={c.id}
              className="flow-tile-container"
              style={{ width: 180, height: 240 }}
            >
              <div className="tile-inner">
                <div
                  style={{
                    width: '100%',
                    height: '100%',
                    background: 'var(--collection-stack-empty-fill)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    color: 'rgba(255,255,255,0.35)',
                  }}
                >
                  <MaterialIcon name="folder" size={44} />
                </div>
                <div className="tile-scrim" />
                <div className="tile-hover-top" style={{ opacity: 1, pointerEvents: 'auto' }}>
                  <div className="tile-pill-group">
                    <button
                      type="button"
                      className="tile-overlay-btn"
                      title="恢复此集合及内容"
                      onClick={() => onRestoreCollection(c.id)}
                    >
                      <MaterialIcon name="restore_from_trash" size={16} />
                    </button>
                  </div>
                </div>
                <div className="tile-bottom-bar">
                  <span className="tile-title-btn">{c.name}</span>
                </div>
              </div>
            </div>
          ))}
          {trashedAssets.map((a) => (
            <div
              key={a.id}
              className="flow-tile-container"
              style={{ width: 180, height: 240 }}
            >
              <div className="tile-inner">
                <img className="tile-img" src={a.thumbnailUrl} alt={a.title} />
                <div className="tile-scrim" />
                <div className="tile-hover-top" style={{ opacity: 1, pointerEvents: 'auto' }}>
                  <div className="tile-pill-group">
                    <button
                      type="button"
                      className="tile-overlay-btn"
                      title="恢复此项目"
                      onClick={() => onRestoreOne(a.id)}
                    >
                      <MaterialIcon name="restore_from_trash" size={16} />
                    </button>
                  </div>
                </div>
                <div className="tile-bottom-bar">
                  <span className="tile-title-btn">{a.title}</span>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Floating Trash Capsule */}
      <div className="prompt-bar-anchor" style={{ bottom: 26 }}>
        <div
          className="base-prompt-box"
          style={{
            width: 'auto',
            maxWidth: 'none',
            padding: '8px 16px',
            flexDirection: 'row',
            alignItems: 'center',
            gap: 14,
          }}
        >
          <span style={{ fontSize: 13, color: 'rgba(255,255,255,0.78)' }}>
            回收站中有 {totalCount} 项内容
          </span>
          <div className="filter-divider" />
          <button
            type="button"
            disabled={totalCount === 0}
            style={{
              fontSize: 13,
              fontWeight: 500,
              opacity: totalCount === 0 ? 0.4 : 1,
            }}
            onClick={onRestoreAll}
          >
            全部恢复
          </button>
          <button
            type="button"
            disabled={totalCount === 0}
            style={{
              fontSize: 13,
              fontWeight: 500,
              color: 'var(--foreground-danger)',
              opacity: totalCount === 0 ? 0.4 : 1,
            }}
            onClick={onEmptyTrash}
          >
            全部删除
          </button>
        </div>
      </div>
    </div>
  );
};
