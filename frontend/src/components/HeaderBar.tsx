import React, { useEffect, useRef, useState } from 'react';
import { MaterialIcon } from './MaterialIcon';
import type {
  ActiveRoute,
  AppSettings,
} from '../types/flow';

interface HeaderBarProps {
  route: ActiveRoute;
  title: string;
  isCollectionView: boolean;
  appSettings: AppSettings;
  onBackOrHome: () => void;
  onTitleChange: (title: string) => void;
  onAppSettingsChange: (s: AppSettings) => void;
  onOpenTrash: () => void;
  onOpenServers: () => void;
  onOpenImport: () => void;
  onTriggerUpload: () => void;
  onCreateCollection: () => void;
  onCreatePairingProject: () => void;
  onCreateMergedDataset?: () => void;
  onToast: (msg: string) => void;
  onResetDemo: () => void;
}

type OpenPopover = null | 'project' | 'add' | 'settings' | 'more';

export const HeaderBar: React.FC<HeaderBarProps> = ({
  route,
  title,
  isCollectionView,
  appSettings,
  onBackOrHome,
  onTitleChange,
  onAppSettingsChange,
  onOpenTrash,
  onOpenServers,
  onOpenImport,
  onTriggerUpload,
  onCreateCollection,
  onCreatePairingProject,
  onCreateMergedDataset,
  onToast,
  onResetDemo,
}) => {
  const [openPopover, setOpenPopover] = useState<OpenPopover>(null);
  const [localTitle, setLocalTitle] = useState(title);
  const titleInputRef = useRef<HTMLInputElement>(null);
  const popoverRootRef = useRef<HTMLDivElement>(null);
  const cancelingTitleRef = useRef(false);

  useEffect(() => {
    setLocalTitle(title);
  }, [title]);

  useEffect(() => {
    if (!openPopover) return;
    const onDown = (e: PointerEvent) => {
      const target = e.target as HTMLElement;
      if (target.closest('[data-header-popover]') || target.closest('[data-header-trigger]')) {
        return;
      }
      setOpenPopover(null);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      setOpenPopover(null);
    };
    window.addEventListener('pointerdown', onDown);
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('pointerdown', onDown);
      window.removeEventListener('keydown', onKey, true);
    };
  }, [openPopover]);

  const togglePopover = (name: OpenPopover) => {
    setOpenPopover((prev) => (prev === name ? null : name));
  };

  const isSubPage =
    route === 'trash' ||
    route === 'pairing' ||
    route === 'import' ||
    isCollectionView;

  // The workspace home sits above any single workspace: the library-scoped
  // title editor, media filter capsule, and +/settings/more menus must not
  // leak onto it. Only the back/home button remains.
  const isHome = route === 'home';

  // 训练队列 and 服务在线 are top-level pages that sit ABOVE the workspace
  // layer (like the home page). They are not inside any workspace, so they
  // hide the workspace sidebar and offer a way back to home instead of back
  // into the library.
  const isTopLevel = route === 'home' || route === 'training' || route === 'servers';

  return (
    <header className="flow-header" ref={popoverRootRef}>
      {/* Left: Home/Back + Editable Title + Project Options */}
      <div className="header-left">
        {/* Home is the top of the hierarchy: there is nothing above it to go
            back to, so the back/home button only appears on lower levels.
            Top-level pages above a workspace (training/servers) get a
            dedicated back-to-home button below. */}
        {!isHome && !isTopLevel && (
          <button
            type="button"
            className="icon-btn"
            title={isSubPage ? '返回上一页' : '首页'}
            aria-label={isSubPage ? '返回上一页' : '首页'}
            onClick={onBackOrHome}
          >
            <MaterialIcon
              name={isSubPage ? 'arrow_back' : 'home'}
              size={20}
            />
          </button>
        )}
        {isTopLevel && !isHome && (
          <button
            type="button"
            className="icon-btn"
            title="返回主页"
            aria-label="返回主页"
            onClick={onBackOrHome}
          >
            <MaterialIcon name="arrow_back" size={20} />
          </button>
        )}

        {route === 'pairing' ? (
          <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
            图像配对
          </span>
        ) : route === 'training' ? (
          <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
            训练队列
          </span>
        ) : route === 'servers' ? (
          <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
            服务状态
          </span>
        ) : route === 'import' ? (
          <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
            导入数据
          </span>
        ) : route === 'trash' ? (
          <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
            归档
          </span>
        ) : isHome ? (
          <span
            style={{
              fontFamily: 'var(--font-display)',
              fontSize: 16,
              fontWeight: 500,
              letterSpacing: '0.01em',
            }}
          >
            潜像工坊
          </span>
        ) : (
          <>
            <input
              ref={titleInputRef}
              className="project-title-input"
              aria-label="可编辑文本"
              title={localTitle}
              style={{
                width: `${Math.min(44, Math.max(12, localTitle.length + 2))}ch`,
              }}
              value={localTitle}
              onChange={(e) => setLocalTitle(e.target.value)}
              onBlur={() => {
                if (cancelingTitleRef.current) {
                  cancelingTitleRef.current = false;
                  return;
                }
                onTitleChange(localTitle.trim() || title);
              }}
              onKeyDown={(e) => {
                if (e.nativeEvent.isComposing || e.keyCode === 229) return;
                if (e.key === 'Enter') {
                  onTitleChange(localTitle.trim() || title);
                  (e.target as HTMLInputElement).blur();
                } else if (e.key === 'Escape') {
                  e.preventDefault();
                  e.stopPropagation();
                  cancelingTitleRef.current = true;
                  setLocalTitle(title);
                  (e.target as HTMLInputElement).blur();
                }
              }}
            />
            <div style={{ position: 'relative' }}>
              <button
                type="button"
                className="icon-btn small"
                data-header-trigger
                title="更多项目选项"
                aria-label="更多项目选项"
                onClick={() => togglePopover('project')}
              >
                <MaterialIcon name="more_vert" size={18} />
              </button>
              {openPopover === 'project' && (
                <div
                  data-header-popover
                  className="flow-context-menu"
                  style={{ position: 'absolute', left: 0, top: 'calc(100% + 6px)', minWidth: 180 }}
                >
                  <button
                    type="button"
                    className="menu-item-btn"
                    onClick={() => {
                      setOpenPopover(null);
                      titleInputRef.current?.focus();
                      titleInputRef.current?.select();
                    }}
                  >
                    <MaterialIcon name="edit" size={18} />
                    <span>重命名</span>
                  </button>
                  <button
                    type="button"
                    className="menu-item-btn"
                    onClick={() => {
                      setOpenPopover(null);
                      onOpenTrash();
                    }}
                  >
                    <MaterialIcon name="archive" size={18} />
                    <span>查看归档</span>
                  </button>
                  <button
                    type="button"
                    className="menu-item-btn danger"
                    onClick={() => {
                      setOpenPopover(null);
                      onToast('演示模式暂不支持删除整个项目，已保留当前工作区');
                    }}
                  >
                    <MaterialIcon name="delete" size={18} />
                    <span>删除</span>
                  </button>
                </div>
              )}
            </div>
          </>
        )}
      </div>


      {/* Right: + / Settings / More (library-scoped; hidden on top-level pages) */}
      {!isTopLevel && (
      <div className="header-right">
        {route !== 'trash' &&
          route !== 'pairing' &&
          route !== 'import' && (
          <div style={{ position: 'relative' }}>
            <button
              type="button"
              data-header-trigger
              className="icon-btn"
              title="添加媒体"
              aria-label="添加媒体菜单"
              onClick={() => togglePopover('add')}
            >
              <MaterialIcon name="add" size={22} />
            </button>
            {openPopover === 'add' && (
              <div
                data-header-popover
                className="flow-context-menu"
                style={{ position: 'absolute', right: 0, top: 'calc(100% + 6px)', minWidth: 165 }}
              >
                <button
                  type="button"
                  className="menu-item-btn"
                  onClick={() => {
                    setOpenPopover(null);
                    onTriggerUpload();
                  }}
                >
                  <MaterialIcon name="upload" size={18} />
                  <span>上传素材</span>
                </button>
                <button
                  type="button"
                  className="menu-item-btn"
                  onClick={() => {
                    setOpenPopover(null);
                    onCreateCollection();
                  }}
                >
                  <MaterialIcon name="folder" size={18} />
                  <span>新建集合</span>
                </button>
                <button
                  type="button"
                  className="menu-item-btn"
                  onClick={() => {
                    setOpenPopover(null);
                    onCreatePairingProject();
                  }}
                >
                  <MaterialIcon name="compare" size={18} style={{ color: '#34d399' }} />
                  <span>新建 I2I 配对</span>
                </button>
                {onCreateMergedDataset && (
                  <button
                    type="button"
                    className="menu-item-btn"
                    onClick={() => {
                      setOpenPopover(null);
                      onCreateMergedDataset();
                    }}
                  >
                    <MaterialIcon name="link" size={18} style={{ color: '#a8c7fa' }} />
                    <span>新建合并数据集</span>
                  </button>
                )}
                <button
                  type="button"
                  className="menu-item-btn"
                  onClick={() => {
                    setOpenPopover(null);
                    onOpenImport();
                  }}
                >
                  <MaterialIcon name="folder_zip" size={18} />
                  <span>导入历史 / 本地数据</span>
                </button>
              </div>
            )}
          </div>
        )}

        <div style={{ position: 'relative' }}>
          <button
            type="button"
            data-header-trigger
            className="icon-btn"
            title="视图设置"
            aria-label="视图设置"
            onClick={() => togglePopover('settings')}
          >
            <MaterialIcon name="settings" size={20} />
          </button>
          {openPopover === 'settings' && (
            <div
              data-header-popover
              className="flow-popover-panel"
              style={{
                position: 'absolute',
                right: 0,
                top: 'calc(100% + 6px)',
                width: 290,
                padding: 16,
                display: 'flex',
                flexDirection: 'column',
                gap: 14,
              }}
            >
              <div>
                <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
                  视图模式
                </div>
                <div className="segmented-group" style={{ gridTemplateColumns: '1fr 1fr' }}>
                  <button
                    type="button"
                    className={`segmented-btn ${appSettings.viewMode === 'grid' ? 'active' : ''}`}
                    onClick={() => onAppSettingsChange({ ...appSettings, viewMode: 'grid' })}
                  >
                    <MaterialIcon name="grid_view" size={16} />
                    <span>网格</span>
                  </button>
                  <button
                    type="button"
                    className={`segmented-btn ${appSettings.viewMode === 'batch' ? 'active' : ''}`}
                    onClick={() => onAppSettingsChange({ ...appSettings, viewMode: 'batch' })}
                  >
                    <MaterialIcon name="view_agenda" size={16} />
                    <span>批量</span>
                  </button>
                </div>
              </div>

              <div>
                <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
                  网格大小
                </div>
                <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(3, 1fr)' }}>
                  {(
                    [
                      { id: 'small', label: '小' },
                      { id: 'medium', label: '中' },
                      { id: 'large', label: '大' },
                    ] as const
                  ).map((sz) => (
                    <button
                      key={sz.id}
                      type="button"
                      className={`segmented-btn ${appSettings.gridSize === sz.id ? 'active' : ''}`}
                      onClick={() => onAppSettingsChange({ ...appSettings, gridSize: sz.id })}
                    >
                      {sz.label}
                    </button>
                  ))}
                </div>
              </div>

              <hr className="menu-hr" aria-hidden="true" style={{ margin: 0 }} />

              {(
                [
                  { key: 'showTileDetails', label: '显示功能块详细信息' },
                  { key: 'clearPromptOnSubmit', label: '提交后清除提示' },
                ] as const
              ).map((sw) => {
                const checked = appSettings[sw.key];
                return (
                  <div
                    key={sw.key}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 12,
                    }}
                  >
                    <span style={{ fontSize: 13, color: 'rgba(255,255,255,0.88)' }}>{sw.label}</span>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={checked}
                      className={`toggle-switch ${checked ? 'on' : ''}`}
                      onClick={() =>
                        onAppSettingsChange({ ...appSettings, [sw.key]: !checked })
                      }
                    >
                      <span className="toggle-switch-dot" />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div style={{ position: 'relative' }}>
          <button
            type="button"
            data-header-trigger
            className="icon-btn"
            title="更多选项"
            aria-label="更多选项"
            onClick={() => togglePopover('more')}
          >
            <MaterialIcon name="more_vert" size={20} />
          </button>
          {openPopover === 'more' && (
            <div
              data-header-popover
              className="flow-context-menu"
              style={{ position: 'absolute', right: 0, top: 'calc(100% + 6px)', minWidth: 205 }}
            >
              <button
                type="button"
                className="menu-item-btn"
                onClick={() => {
                  setOpenPopover(null);
                  onOpenServers();
                }}
              >
                <MaterialIcon name="dns" size={18} />
                <span>连接训练与推理服务器</span>
              </button>
              <button
                type="button"
                className="menu-item-btn"
                onClick={() => {
                  setOpenPopover(null);
                  onOpenImport();
                }}
              >
                <MaterialIcon name="folder_zip" size={18} />
                <span>导入历史 / 本地数据</span>
              </button>
              <hr className="menu-hr" aria-hidden="true" />
              <button
                type="button"
                className="menu-item-btn"
                onClick={() => {
                  setOpenPopover(null);
                  onResetDemo();
                }}
              >
                <MaterialIcon name="restart_alt" size={18} />
                <span>重置演示数据</span>
              </button>
            </div>
          )}
        </div>
      </div>
      )}
    </header>
  );
};
