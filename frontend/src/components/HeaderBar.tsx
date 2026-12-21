import React, { useEffect, useRef, useState } from 'react';
import { MaterialIcon } from './MaterialIcon';
import type {
  ActiveRoute,
  AdvancedFilters,
  AppSettings,
  FilterTab,
  ForgeFilterState,
  SortMode,
} from '../types/flow';

interface HeaderBarProps {
  route: ActiveRoute;
  title: string;
  isCollectionView: boolean;
  filterTab: FilterTab;
  searchOpen: boolean;
  searchQuery: string;
  advancedFilters: AdvancedFilters;
  resultCount: number;
  appSettings: AppSettings;
  onBackOrHome: () => void;
  onTitleChange: (title: string) => void;
  onFilterTabChange: (tab: FilterTab) => void;
  onSearchToggle: (open: boolean) => void;
  onSearchQueryChange: (q: string) => void;
  onAdvancedFiltersChange: (f: AdvancedFilters) => void;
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

type OpenPopover = null | 'project' | 'filters' | 'add' | 'settings' | 'more';

export const HeaderBar: React.FC<HeaderBarProps> = ({
  route,
  title,
  isCollectionView,
  filterTab,
  searchOpen,
  searchQuery,
  advancedFilters,
  resultCount,
  appSettings,
  onBackOrHome,
  onTitleChange,
  onFilterTabChange,
  onSearchToggle,
  onSearchQueryChange,
  onAdvancedFiltersChange,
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
  const searchInputRef = useRef<HTMLInputElement>(null);
  const popoverRootRef = useRef<HTMLDivElement>(null);
  const cancelingTitleRef = useRef(false);

  useEffect(() => {
    setLocalTitle(title);
  }, [title]);

  useEffect(() => {
    if (searchOpen) {
      setTimeout(() => searchInputRef.current?.focus(), 20);
    }
  }, [searchOpen]);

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

  const hasActiveAdvanced =
    advancedFilters.types.length > 0 ||
    advancedFilters.orientations.length > 0 ||
    advancedFilters.origins.length > 0 ||
    advancedFilters.durations.length > 0 ||
    advancedFilters.resolutions.length > 0 ||
    (advancedFilters.forgeStates?.length ?? 0) > 0 ||
    advancedFilters.sortBy !== 'newest';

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

  const toggleArrayFilter = <T,>(arr: T[], item: T): T[] =>
    arr.includes(item) ? arr.filter((x) => x !== item) : [...arr, item];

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

      {/* Center: Media Filter Capsule (library-scoped; hidden on top-level pages) */}
      {!isTopLevel && (
      <div className="filter-capsule" role="group" aria-label="媒体过滤器">
          {searchOpen ? (
            <div className="capsule-search-wrap">
              <MaterialIcon name="search" size={18} style={{ color: 'rgba(255,255,255,0.6)' }} />
              <input
                ref={searchInputRef}
                className="capsule-search-input"
                placeholder="搜索提示词、打标或文件名…"
                value={searchQuery}
                onChange={(e) => onSearchQueryChange(e.target.value)}
                onKeyDown={(e) => {
                  if (e.nativeEvent.isComposing || e.keyCode === 229) return;
                  if (e.key === 'Escape') {
                    e.preventDefault();
                    e.stopPropagation();
                    onSearchQueryChange('');
                    onSearchToggle(false);
                  }
                }}
              />
              <button
                type="button"
                className="mini-icon-btn"
                title="关闭搜索"
                onClick={() => {
                  onSearchQueryChange('');
                  onSearchToggle(false);
                }}
              >
                <MaterialIcon name="close" size={16} />
              </button>
            </div>
          ) : (
            <button
              type="button"
              className="filter-capsule-btn"
              title="搜索"
              aria-label="搜索"
              onClick={() => onSearchToggle(true)}
            >
              <MaterialIcon name="search" size={18} />
            </button>
          )}

          {route !== 'trash' && (
            <>
              <div className="filter-divider" />
              {(
                [
                  { id: 'all', icon: 'dashboard', label: '所有媒体' },
                  { id: 'image', icon: 'image', label: '图片' },
                  { id: 'uploaded', icon: 'drive_folder_upload', label: '上传的内容' },
                ] as const
              ).map((seg) => (
                <button
                  key={seg.id}
                  type="button"
                  title={seg.label}
                  aria-label={seg.label}
                  aria-pressed={filterTab === seg.id}
                  className={`filter-capsule-btn ${filterTab === seg.id ? 'active' : ''}`}
                  onClick={() => onFilterTabChange(seg.id)}
                >
                  <MaterialIcon name={seg.icon} size={18} filled={filterTab === seg.id} />
                </button>
              ))}
            </>
          )}

          <div className="filter-divider" />

          <div style={{ position: 'relative' }}>
            <button
              type="button"
              data-header-trigger
              title="高级过滤器"
              aria-label="高级过滤器"
              className={`filter-capsule-btn ${openPopover === 'filters' || hasActiveAdvanced ? 'active' : ''}`}
              onClick={() => togglePopover('filters')}
            >
              <MaterialIcon name="filter_list" size={18} />
              {hasActiveAdvanced && (
                <span
                  style={{
                    width: 6,
                    height: 6,
                    borderRadius: 999,
                    background: '#a8c7fa',
                    position: 'absolute',
                    top: 6,
                    right: 7,
                  }}
                />
              )}
            </button>

            {openPopover === 'filters' && (
              <div
                data-header-popover
                className="flow-popover-panel"
                role="dialog"
                aria-label="过滤条件"
                style={{
                  position: 'fixed',
                  top: 68,
                  left: '50%',
                  transform: 'translateX(-50%)',
                  width: 396,
                  maxWidth: 'calc(100vw - 32px)',
                  padding: '16px 18px',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 14,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                  <span style={{ fontFamily: 'var(--font-display)', fontSize: 15, fontWeight: 500 }}>
                    过滤条件
                  </span>
                  <button
                    type="button"
                    className="mini-icon-btn"
                    onClick={() => setOpenPopover(null)}
                  >
                    <MaterialIcon name="close" size={18} />
                  </button>
                </div>

                {/* 类型 */}
                <div>
                  <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>类型</div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                    {(
                      [
                        { id: 'image', label: '图片' },
                        { id: 'video', label: '视频' },
                        { id: 'collection', label: '集合' },
                      ] as const
                    ).map((t) => {
                      const active = advancedFilters.types.includes(t.id);
                      return (
                        <button
                          key={t.id}
                          type="button"
                          onClick={() =>
                            onAdvancedFiltersChange({
                              ...advancedFilters,
                              types: toggleArrayFilter(advancedFilters.types, t.id),
                            })
                          }
                          style={{
                            padding: '5px 11px',
                            borderRadius: 999,
                            fontSize: 12,
                            background: active ? '#fff' : 'rgba(255,255,255,0.08)',
                            color: active ? '#000' : 'rgba(255,255,255,0.85)',
                            fontWeight: active ? 600 : 400,
                          }}
                        >
                          {t.label}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* 宽高比 & 状态 */}
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
                  <div>
                    <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>宽高比</div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                      {(
                        [
                          { id: 'landscape', label: '横向' },
                          { id: 'portrait', label: '纵向' },
                          { id: 'free', label: '自由格式' },
                        ] as const
                      ).map((o) => {
                        const active = advancedFilters.orientations.includes(o.id);
                        return (
                          <button
                            key={o.id}
                            type="button"
                            onClick={() =>
                              onAdvancedFiltersChange({
                                ...advancedFilters,
                                orientations: toggleArrayFilter(advancedFilters.orientations, o.id),
                              })
                            }
                            style={{
                              padding: '4px 10px',
                              borderRadius: 999,
                              fontSize: 12,
                              background: active ? '#fff' : 'rgba(255,255,255,0.08)',
                              color: active ? '#000' : 'rgba(255,255,255,0.85)',
                            }}
                          >
                            {o.label}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                  <div>
                    <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>来源与收藏</div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                      {(
                        [
                          { id: 'generated', label: '已生成' },
                          { id: 'uploaded', label: '已上传' },
                          { id: 'favorite', label: '收藏' },
                        ] as const
                      ).map((o) => {
                        const active = advancedFilters.origins.includes(o.id);
                        return (
                          <button
                            key={o.id}
                            type="button"
                            onClick={() =>
                              onAdvancedFiltersChange({
                                ...advancedFilters,
                                origins: toggleArrayFilter(advancedFilters.origins, o.id),
                              })
                            }
                            style={{
                              padding: '4px 10px',
                              borderRadius: 999,
                              fontSize: 12,
                              background: active ? '#fff' : 'rgba(255,255,255,0.08)',
                              color: active ? '#000' : 'rgba(255,255,255,0.85)',
                            }}
                          >
                            {o.label}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                </div>

                {/* 分辨率 */}
                <div>
                  <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>分辨率</div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                    {(['720p', '360p', '2K', '1K'] as const).map((res) => {
                      const active = advancedFilters.resolutions.includes(res);
                      return (
                        <button
                          key={res}
                          type="button"
                          onClick={() =>
                            onAdvancedFiltersChange({
                              ...advancedFilters,
                              resolutions: toggleArrayFilter(advancedFilters.resolutions, res),
                            })
                          }
                          style={{
                            padding: '4px 10px',
                            borderRadius: 999,
                            fontSize: 12,
                            background: active ? '#fff' : 'rgba(255,255,255,0.08)',
                            color: active ? '#000' : 'rgba(255,255,255,0.85)',
                          }}
                        >
                          {res}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* 处理状态 (Latent Forge) */}
                <div>
                  <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>
                    处理状态
                  </div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                    {(
                      [
                        { id: 'upscaled', label: '已放大 HR' },
                        { id: 'cropped', label: '已裁切' },
                        { id: 'captioned', label: '已打标' },
                        { id: 'uncaptioned', label: '未打标' },
                      ] as const
                    ).map((fs) => {
                      const current = advancedFilters.forgeStates || [];
                      const active = current.includes(fs.id);
                      return (
                        <button
                          key={fs.id}
                          type="button"
                          onClick={() =>
                            onAdvancedFiltersChange({
                              ...advancedFilters,
                              forgeStates: toggleArrayFilter(current, fs.id as ForgeFilterState),
                            })
                          }
                          style={{
                            padding: '4px 10px',
                            borderRadius: 999,
                            fontSize: 12,
                            background: active ? '#fff' : 'rgba(255,255,255,0.08)',
                            color: active ? '#000' : 'rgba(255,255,255,0.85)',
                          }}
                        >
                          {fs.label}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* 排序方式 */}
                <div>
                  <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', marginBottom: 6 }}>排序方式</div>
                  <div
                    className="segmented-group"
                    role="radiogroup"
                    style={{ gridTemplateColumns: 'repeat(4, 1fr)' }}
                  >
                    {(
                      [
                        { id: 'newest', label: '最新' },
                        { id: 'oldest', label: '最早' },
                        { id: 'title-asc', label: 'A-Z' },
                        { id: 'title-desc', label: 'Z-A' },
                      ] as const
                    ).map((s) => (
                      <button
                        key={s.id}
                        type="button"
                        role="radio"
                        aria-checked={advancedFilters.sortBy === s.id}
                        className={`segmented-btn ${advancedFilters.sortBy === s.id ? 'active' : ''}`}
                        onClick={() =>
                          onAdvancedFiltersChange({ ...advancedFilters, sortBy: s.id as SortMode })
                        }
                      >
                        {s.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    paddingTop: 6,
                    borderTop: '1px solid rgba(255,255,255,0.1)',
                  }}
                >
                  <span style={{ fontSize: 12, color: 'rgba(255,255,255,0.65)' }}>
                    {resultCount} 条结果
                  </span>
                  <button
                    type="button"
                    className="editor-primary-pill"
                    style={{ height: 28, padding: '0 14px', fontSize: 12 }}
                    onClick={() => onAdvancedFiltersChange(DEFAULT_FILTERS)}
                  >
                    清除
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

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

const DEFAULT_FILTERS: AdvancedFilters = {
  types: [],
  orientations: [],
  origins: [],
  durations: [],
  resolutions: [],
  forgeStates: [],
  sortBy: 'newest',
};
