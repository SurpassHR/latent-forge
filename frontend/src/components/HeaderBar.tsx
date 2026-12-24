import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { MaterialIcon } from './MaterialIcon';
import type {
  ActiveRoute,
  AppSettings,
  WorkspaceItem,
} from '../types/flow';

interface HeaderBarProps {
  route: ActiveRoute;
  title: string;
  isCollectionView: boolean;
  appSettings: AppSettings;
  /** Every registered workspace; the home button doubles as the switcher. */
  workspaces: WorkspaceItem[];
  activeWorkspaceId: string | null;
  /** True when 返回上一页 has a recorded page to go back to. */
  canGoBack: boolean;
  onGoBack: () => void;
  onGoHome: () => void;
  onSwitchWorkspace: (workspaceId: string) => void;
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

type OpenPopover = null | 'project' | 'workspaces' | 'add' | 'settings' | 'more';

export const HeaderBar: React.FC<HeaderBarProps> = ({
  route,
  title,
  isCollectionView,
  appSettings,
  workspaces,
  activeWorkspaceId,
  canGoBack,
  onGoBack,
  onGoHome,
  onSwitchWorkspace,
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
  /** Mirror of `openPopover` for pointer handlers, which must not re-bind on
   * every open/close. */
  const openPopoverRef = useRef<OpenPopover>(null);
  useEffect(() => {
    openPopoverRef.current = openPopover;
  }, [openPopover]);
  const [localTitle, setLocalTitle] = useState(title);
  const titleInputRef = useRef<HTMLInputElement>(null);
  const homeBtnRef = useRef<HTMLButtonElement>(null);
  /** Viewport coordinates for the workspace switcher menu (the base menu class
   * is `position: fixed`, so it cannot rely on the wrapper's box). `flip` moves
   * the menu above the trigger when it would otherwise run past the viewport
   * bottom, which is what happened with nine workspaces. */
  const [homeMenuPos, setHomeMenuPos] = useState<{
    left: number;
    top: number;
    flip: boolean;
  }>({ left: 0, top: 0, flip: false });
  const homeMenuRef = useRef<HTMLDivElement>(null);
  const homeMenuItemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const [homeMenuIndex, setHomeMenuIndex] = useState(0);
  /** The menu stays open while the pointer is anywhere inside the icon+menu
   * region, and closes the moment it leaves that region — no delay, no
   * `relatedTarget` guessing. The menu is `position: fixed`, so it is not a DOM
   * child of the home icon and a plain pointerleave on the wrapper fires on the
   * way over; measuring both rectangles is what makes the whole area one hover
   * target. */
  const isInsideHomeHotZone = useCallback((x: number, y: number) => {
    const inside = (rect: DOMRect | undefined | null) =>
      !!rect && x >= rect.left && x <= rect.right && y >= rect.top && y <= rect.bottom;
    if (inside(homeBtnRef.current?.getBoundingClientRect())) return true;
    if (openPopoverRef.current !== 'workspaces') return false;
    // The union of the icon box and the menu box, including the gap between
    // them: the pointer crosses that gap on its way down, and counting it as
    // "outside" closed the menu before it could be reached.
    const icon = homeBtnRef.current?.getBoundingClientRect();
    const menu = homeMenuRef.current?.getBoundingClientRect();
    if (!icon || !menu) return false;
    const left = Math.min(icon.left, menu.left);
    const right = Math.max(icon.right, menu.right);
    const top = Math.min(icon.top, menu.top);
    const bottom = Math.max(icon.bottom, menu.bottom);
    return x >= left && x <= right && y >= top && y <= bottom;
  }, []);

  const closeWorkspaceMenuIfAway = useCallback(
    (e: React.PointerEvent<HTMLElement>) => {
      if (isInsideHomeHotZone(e.clientX, e.clientY)) return;
      setOpenPopover((prev) => (prev === 'workspaces' ? null : prev));
    },
    [isInsideHomeHotZone]
  );

  // The menu height depends on the workspace count, so it is measured after the
  // menu mounts instead of being guessed from a fixed max-height.
  const [homeMenuSize, setHomeMenuSize] = useState<{ width: number; height: number }>({
    width: 0,
    height: 0,
  });
  useLayoutEffect(() => {
    if (openPopover !== 'workspaces') return;
    const node = homeMenuRef.current;
    if (!node) return;
    const rect = node.getBoundingClientRect();
    setHomeMenuSize({ width: rect.width, height: rect.height });
  }, [openPopover, workspaces.length]);

  const openWorkspaceMenu = useCallback(
    (anchorLeft: number, anchorTop: number) => {
      const idx = Math.max(
        0,
        workspaces.findIndex((w) => w.id === activeWorkspaceId)
      );
      setHomeMenuIndex(idx);
      // Measure the anchor first, then place: a menu taller than the space
      // below the header must open upwards, and a wide one must not spill off
      // the right edge.
      const margin = 8;
      const gap = 4;
      const anchor = homeBtnRef.current?.getBoundingClientRect();
      const anchorWidth = anchor ? anchor.width : 0;
      const viewportWidth = window.innerWidth || 1024;
      const viewportHeight = window.innerHeight || 768;
      const measuredHeight = homeMenuSize.height || 0;
      const estimatedHeight = measuredHeight > 0
        ? measuredHeight
        : Math.min(workspaces.length, 8) * 38 + 16;
      const flip =
        measuredHeight > 0 &&
        anchorTop + gap + estimatedHeight > viewportHeight - margin &&
        anchorTop > estimatedHeight + gap;
      const left = Math.min(
        Math.max(margin, anchorLeft),
        Math.max(margin, viewportWidth - margin - Math.max(homeMenuSize.width, 200))
      );
      setHomeMenuPos({
        left,
        top: flip ? Math.max(margin, anchorTop - gap - estimatedHeight) : anchorTop + gap,
        flip,
      });
      setOpenPopover('workspaces');
    },
    [workspaces, activeWorkspaceId, homeMenuSize.height]
  );

  // Roving focus: Arrow keys move DOM focus between the menu items and Enter
  // activates the focused one, which is what a native menu does.
  useEffect(() => {
    if (openPopover !== 'workspaces') return;
    const onKey = (e: KeyboardEvent) => {
      const items = homeMenuItemRefs.current.filter(Boolean) as HTMLButtonElement[];
      if (items.length === 0) return;
      const activeIdx = Math.min(Math.max(0, homeMenuIndex), items.length - 1);
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        e.stopPropagation();
        const delta = e.key === 'ArrowDown' ? 1 : -1;
        const next = (activeIdx + delta + items.length) % items.length;
        setHomeMenuIndex(next);
        items[next]?.focus();
        return;
      }
      if (e.key === 'Home' || e.key === 'End') {
        e.preventDefault();
        const next = e.key === 'Home' ? 0 : items.length - 1;
        setHomeMenuIndex(next);
        items[next]?.focus();
        return;
      }
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        e.stopPropagation();
        items[activeIdx]?.click();
        return;
      }
      if (e.key === 'Escape' || e.key === 'Tab') {
        setOpenPopover(null);
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [openPopover, homeMenuIndex]);
  const popoverRootRef = useRef<HTMLDivElement>(null);
  const cancelingTitleRef = useRef(false);

  useEffect(() => {
    setLocalTitle(title);
  }, [title]);

  // While the workspace menu is open, follow the pointer: the icon and the menu
  // are separate boxes, so only a pointer that leaves BOTH can close the menu.
  useEffect(() => {
    if (openPopover !== 'workspaces') return;
    const onMove = (e: PointerEvent) => {
      if (isInsideHomeHotZone(e.clientX, e.clientY)) return;
      setOpenPopover((prev) => (prev === 'workspaces' ? null : prev));
    };
    window.addEventListener('pointermove', onMove, true);
    return () => window.removeEventListener('pointermove', onMove, true);
  }, [openPopover, isInsideHomeHotZone]);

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

  // The workspace home sits above any single workspace: the library-scoped
  // title editor, media filter capsule, and +/settings/more menus must not
  // leak onto it. Only the back/home button remains.
  const isHome = route === 'home';

  // 训练模板 / 训练队列 / 服务在线 are top-level pages that sit ABOVE the
  // workspace layer (like the home page). They are not inside any workspace, so
  // they hide the workspace sidebar and offer a way back to home instead of
  // back into the library.
  const isTopLevel =
    route === 'home' ||
    route === 'prompt-templates' ||
    route === 'templates' ||
    route === 'training' ||
    route === 'servers';

  return (
    <header className="flow-header" ref={popoverRootRef}>
      {/* Left: Back + Home (workspace switcher) + Editable Title + Options */}
      <div className="header-left">
        {/* 返回上一页 is always present: it walks the recorded page history, so it
            is disabled (not hidden) when there is nothing behind the user. */}
        <button
          type="button"
          className="icon-btn"
          title={canGoBack ? '返回上一页' : '没有上一页'}
          aria-label="返回上一页"
          disabled={!canGoBack}
          data-header-trigger
          onClick={onGoBack}
        >
          <MaterialIcon name="arrow_back" size={20} />
        </button>

        {/* Home is always present and doubles as the workspace switcher: hover
            to pick another workspace, click to enter it. */}
        <div
          className="header-home-wrap"
          onPointerEnter={() => {
            if (workspaces.length <= 1) return;
            const rect = homeBtnRef.current?.getBoundingClientRect();
            if (rect) openWorkspaceMenu(rect.left, rect.bottom + 4);
          }}
          onPointerLeave={closeWorkspaceMenuIfAway}
        >
          <button
            ref={homeBtnRef}
            type="button"
            className="icon-btn header-home-btn"
            title={
              workspaces.length > 1
                ? `进入工作区${
                    workspaces[homeMenuIndex]?.name
                      ? `：${workspaces[homeMenuIndex].name}`
                      : ''
                  } · 悬停可切换`
                : '主页'
            }
            aria-label={workspaces.length > 1 ? '切换工作区' : '主页'}
            aria-haspopup={workspaces.length > 1 ? 'menu' : undefined}
            aria-expanded={openPopover === 'workspaces'}
            data-header-trigger
            onClick={() => {
              // The menu is open because the pointer is here, so a click means
              // "enter the highlighted workspace". Keyboard users reach the
              // same menu with ArrowDown / Shift+Enter and activate an entry
              // with Enter, which goes through the menu item's own handler.
              const target =
                workspaces[homeMenuIndex] ||
                workspaces.find((w) => w.id === activeWorkspaceId);
              setOpenPopover(null);
              if (target && target.id !== activeWorkspaceId) {
                onSwitchWorkspace(target.id);
                return;
              }
              onGoHome();
            }}
            onKeyDown={(e) => {
              // Keyboard parity with the hover switcher: ArrowDown/ArrowUp/Enter
              // on the home icon opens the workspace menu instead of navigating.
              if (workspaces.length <= 1) return;
              if (
                e.key === 'ArrowDown' ||
                e.key === 'ArrowUp' ||
                (e.key === 'Enter' && e.shiftKey)
              ) {
                e.preventDefault();
                const rect = e.currentTarget.getBoundingClientRect();
                openWorkspaceMenu(rect.left, rect.bottom + 4);
              }
            }}
          >
            <MaterialIcon name="home" size={20} filled={isHome} />
          </button>
          {openPopover === 'workspaces' && workspaces.length > 1 && (
            <div
              ref={homeMenuRef}
              data-header-popover
              className="flow-context-menu header-workspace-menu"
              role="menu"
              aria-label="切换工作区"
              style={{
                left: homeMenuPos.left,
                top: homeMenuPos.top,
                transformOrigin: homeMenuPos.flip ? 'bottom left' : 'top left',
              }}
            >
              {workspaces.map((ws, index) => {
                const active = ws.id === activeWorkspaceId;
                return (
                  <button
                    key={ws.id}
                    ref={(el) => {
                      homeMenuItemRefs.current[index] = el;
                    }}
                    type="button"
                    role="menuitem"
                    tabIndex={index === homeMenuIndex ? 0 : -1}
                    onFocus={() => setHomeMenuIndex(index)}
                    className={`menu-item-btn ${active ? 'active' : ''}`}
                    onClick={() => {
                      // Clicking a row enters that workspace, including the one
                      // already active: the row is a link, not a radio option.
                      setOpenPopover(null);
                      onSwitchWorkspace(ws.id);
                    }}
                  >
                    <MaterialIcon name={active ? "folder" : "folder_open"} size={18} />
                    <span>{ws.name}</span>
                    {active ? <span className="ws-menu-current">当前</span> : null}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {route === 'pairing' ? (
          <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
            图像配对
          </span>
        ) : route === 'prompt-templates' ? (
          <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
            提示词模板
          </span>
        ) : route === 'templates' ? (
          <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
            训练模板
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
        ) : route === 'mask' ? (
          <span style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 500 }}>
            遮一下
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
                  { key: 'showPromptComposer', label: '显示底部创作对话框' },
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
