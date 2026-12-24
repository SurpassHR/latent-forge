import React, { useEffect, useMemo, useReducer, useRef } from 'react';
import type {
  CollectionItem,
  MaskDeskSeed,
  MediaAsset,
} from '../../types/flow';
import { MaterialIcon } from '../MaterialIcon';
import { FilterSelect } from '../FilterSelect';
import { CascadeMenu, type CascadeMenuItem } from '../CascadeMenu';
import {
  HEART_PALETTE,
  MOSAIC_OPACITY_MAX,
  MOSAIC_OPACITY_MIN,
  TOOLS,
  isEditableEffect,
  normalizeHexColor,
} from './engine';
import {
  MaskDeskController,
  effectStrengthText,
  maskFormatBytes,
  maskFormatDimensions,
  maskSourceLabel,
  maskSourceTooltip,
  type MaskDeskHost,
} from './controller';
import type { MaskStatusTone, MaskToolId } from './types';

interface MaskDeskPageProps {
  collections: CollectionItem[];
  assets: MediaAsset[];
  activeWorkspaceId: string | null;
  getResolvedCollectionAssets: (collectionId: string) => MediaAsset[];
  createCollection: (
    name: string,
    parentId: string | null,
    datasetType: 'normal' | 't2i'
  ) => Promise<CollectionItem | null>;
  onAssetsUploaded: (assets: MediaAsset[]) => void;
  onRefreshWorkspace: () => Promise<void>;
  maskDeskSeed: MaskDeskSeed | null;
}

const TOOL_ORDER: MaskToolId[] = ['mosaic', 'blur', 'heart', 'bar', 'eraser'];
const TOOL_SHORTCUTS: Record<MaskToolId, string> = {
  mosaic: 'M',
  blur: 'G',
  heart: 'H',
  bar: 'R',
  eraser: 'E',
};
const TOOL_ICONS: Record<MaskToolId, string> = {
  mosaic: 'grid_on',
  blur: 'blur_on',
  heart: 'favorite',
  bar: 'horizontal_rule',
  eraser: 'ink_eraser',
};

function statusAlertClass(tone: MaskStatusTone): string {
  if (tone === 'error') return 'mask-alert error';
  if (tone === 'success') return 'mask-alert success';
  return 'mask-alert';
}

function buildCollectionTree<T extends { id: string; collection: CollectionItem }>(
  entries: T[],
  labelFor: (entry: T) => string
): CascadeMenuItem[] {
  const byId = new Map(entries.map((entry) => [entry.id, entry]));
  const childrenByParent = new Map<string, T[]>();
  const roots: T[] = [];
  for (const entry of entries) {
    const parentId = entry.collection.parentId;
    if (parentId && parentId !== entry.id && byId.has(parentId)) {
      const list = childrenByParent.get(parentId) || [];
      list.push(entry);
      childrenByParent.set(parentId, list);
    } else {
      roots.push(entry);
    }
  }
  const visited = new Set<string>();
  const build = (entry: T): CascadeMenuItem => {
    visited.add(entry.id);
    const children = (childrenByParent.get(entry.id) || [])
      .filter((child) => !visited.has(child.id))
      .map(build);
    return {
      id: entry.id,
      label: labelFor(entry),
      children: children.length > 0 ? children : undefined,
    };
  };
  const items = roots.map(build);
  for (const entry of entries) {
    if (!visited.has(entry.id)) items.push(build(entry));
  }
  return items;
}

export const MaskDeskPage: React.FC<MaskDeskPageProps> = ({
  collections,
  assets,
  activeWorkspaceId,
  getResolvedCollectionAssets,
  createCollection,
  onAssetsUploaded,
  onRefreshWorkspace,
  maskDeskSeed,
}) => {
  const [, forceRender] = useReducer((value: number) => value + 1, 0);

  const host: MaskDeskHost = useMemo(
    () => ({
      workspaceId: activeWorkspaceId,
      collections,
      assets,
      getResolvedCollectionAssets,
      createCollection,
      onAssetsUploaded,
      onRefreshWorkspace,
    }),
    [
      activeWorkspaceId,
      collections,
      assets,
      getResolvedCollectionAssets,
      createCollection,
      onAssetsUploaded,
      onRefreshWorkspace,
    ]
  );

  const controllerRef = useRef<MaskDeskController | null>(null);
  if (!controllerRef.current) {
    controllerRef.current = new MaskDeskController(host);
  }
  const controller = controllerRef.current;

  const rootRef = useRef<HTMLDivElement | null>(null);
  const canvasFrameRef = useRef<HTMLDivElement | null>(null);
  const editorCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const overlayCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const folderInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => controller.subscribe(forceRender), [controller]);

  useEffect(() => {
    controller.updateHost(host);
  }, [controller, host]);

  useEffect(() => {
    const cleanup = controller.attach({
      root: rootRef.current,
      canvasFrame: canvasFrameRef.current,
      editorCanvas: editorCanvasRef.current,
      overlayCanvas: overlayCanvasRef.current,
      fileInput: fileInputRef.current,
      folderInput: folderInputRef.current,
    });
    controller.start();
    return () => {
      cleanup();
      controller.stop();
    };
  }, [controller]);

  useEffect(() => {
    if (maskDeskSeed) controller.handleSeed(maskDeskSeed);
  }, [controller, maskDeskSeed?.nonce]);

  const state = controller.state;
  const selected = controller.getSelectedImage();
  const selectedEffects = controller.getSelectedEffects(selected);
  const selectedEffect = controller.getSelectedEffect(selected);
  const colorableSelected = controller.getSelectedColorableEffect(selected);
  const supportsColor = controller.supportsColorTool();
  const currentColor = normalizeHexColor(controller.getCurrentStickerColor());
  const toolMeta = TOOLS[state.tool];
  const isCursorMode = state.mode === 'cursor';
  const readyCount = controller.getReadyCount();
  const totalRegions = controller.getTotalRegionCount();
  const badgeColor = isCursorMode
    ? '#a8c7fa'
    : supportsColor
      ? currentColor
      : toolMeta.color;
  const randomMode = Boolean(
    state.randomColorModes[state.tool as 'heart' | 'bar']
  );
  const hasSelection = selectedEffects.length > 0;
  const selectedSizeEffects = controller.getSelectedSizeEffects(selected);
  const selectedStrengthEffects = controller.getSelectedStrengthEffects(selected);
  const selectedBrushSize = controller.getSelectedBrushSize(selected);
  const selectedStrength = controller.getSelectedStrength(selected);
  const selectedOpacityEffects = controller.getSelectedOpacityEffects(selected);
  const selectedOpacity = controller.getSelectedOpacity(selected);
  const sizeControlVisible =
    selectedBrushSize !== null ||
    (!hasSelection && state.mode === 'brush' && (toolMeta.brush || toolMeta.line));
  const strengthControlVisible =
    selectedStrength !== null ||
    (!hasSelection && state.mode === 'brush' && toolMeta.showStrength);
  const allSelectedBar =
    selectedSizeEffects.length > 0 &&
    selectedSizeEffects.every((effect) => effect.type === 'bar');
  const allSelectedBrush =
    selectedSizeEffects.length > 0 &&
    selectedSizeEffects.every((effect) => effect.mode === 'brush');
  const brushSize =
    selectedBrushSize ??
    (toolMeta.line
      ? state.barWidth
      : toolMeta.brush
        ? state.brushSizes[state.tool as 'mosaic' | 'blur' | 'eraser']
        : 56);
  const brushMin = hasSelection ? (allSelectedBrush ? 10 : 1) : toolMeta.line ? 1 : 10;
  const brushMax = 140;
  const sizeLabel = hasSelection
    ? allSelectedBar
      ? '粗细'
      : allSelectedBrush
        ? '画笔'
        : '大小'
    : toolMeta.line
      ? '粗细'
      : '画笔';
  const sizeAriaLabel = hasSelection
    ? allSelectedBar
      ? '条带粗细'
      : allSelectedBrush
        ? '画笔大小'
        : '调整大小'
    : toolMeta.line
      ? '条带粗细'
      : '画笔大小';
  const strengthLabel =
    selectedStrength !== null
      ? selectedStrengthEffects.every((effect) => effect.type === 'mosaic')
        ? TOOLS.mosaic.strengthLabel
        : selectedStrengthEffects.every((effect) => effect.type === 'blur')
          ? TOOLS.blur.strengthLabel
          : '强度'
      : toolMeta.strengthLabel;
  const strengthValue = selectedStrength ?? state.strengths[state.tool];
  const selectedType = colorableSelected ? colorableSelected.type : state.tool;
  const colorInputLabel =
    selectedType === 'bar' ? '自定义条带颜色' : '自定义心形贴纸颜色';

  const importCollections = controller.getImportCollections();
  const importSelected = importCollections.find(
    (entry) => entry.id === state.importModal.collectionId
  );
  const exportTargets = controller.getExportTargetCollections();
  const exportParents = controller.getExportParentCollections();
  const exportModal = state.exportModal;
  const importTreeItems = buildCollectionTree(
    importCollections,
    (entry) => `${entry.collection.name}（${entry.count} 张）`
  );
  const exportTargetTreeItems: CascadeMenuItem[] = [
    { id: '', label: '未归类（不放入集合）' },
    ...buildCollectionTree(exportTargets, (entry) => entry.collection.name),
  ];
  const exportParentRoots = buildCollectionTree(
    exportParents,
    (entry) => entry.collection.name
  );
  const exportParentTreeItems: CascadeMenuItem[] = [
    {
      id: '',
      label: '根',
      children: exportParentRoots.length > 0 ? exportParentRoots : undefined,
    },
  ];
  const importValueLabel = importSelected
    ? `${importSelected.label}（${importSelected.count} 张）`
    : undefined;
  const exportTargetValueLabel = exportModal.targetCollectionId
    ? exportTargets.find((entry) => entry.id === exportModal.targetCollectionId)
        ?.label
    : '未归类（不放入集合）';
  const exportParentValueLabel = exportModal.parentId
    ? exportParents.find((entry) => entry.id === exportModal.parentId)?.label
    : '根';
  const singleKey = exportModal.lastSingleKey;
  const singleEntry = singleKey
    ? exportModal.singleUploads.get(singleKey) || null
    : null;
  const singleFailure =
    singleKey && exportModal.singleFailure?.key === singleKey
      ? exportModal.singleFailure
      : null;
  const singleTargetId =
    singleEntry?.targetCollectionId || singleFailure?.targetCollectionId || '';
  const singleTargetPath =
    singleEntry?.targetCollectionPath ||
    singleFailure?.targetCollectionPath ||
    (singleTargetId
      ? controller.getCollectionPath(singleTargetId)
      : '未归类（不放入集合）');
  const exportRun = exportModal.exportRun;
  const batchUploaded = exportRun ? Array.from(exportRun.uploaded.values()) : [];
  const batchFailures = exportRun ? Array.from(exportRun.failures.values()) : [];

  const hintKey =
    selectedEffects.length > 1
      ? '多选'
      : isCursorMode
        ? selectedEffect
          ? '变换'
          : '光标'
        : selectedEffect
          ? '变换'
          : toolMeta.brush
            ? state.tool === 'eraser'
              ? '擦除'
              : '涂抹'
            : toolMeta.line
              ? '直线'
              : '拖动';
  const hintText =
    selectedEffects.length > 1
      ? `已选 ${selectedEffects.length} 处 · 可批量调整`
      : isCursorMode
        ? selectedEffect
          ? '移动 · 缩放 · 旋转'
          : '点击打码区域选中并调整'
        : selectedEffect
          ? '移动 · 缩放 · 旋转'
          : toolMeta.action;

  const queueStatus =
    state.images.length === 0
      ? '尚未导入图片'
      : readyCount < state.images.length
        ? `${readyCount}/${state.images.length} 张已就绪`
        : `${state.images.length} 张图片 · ${totalRegions} 处打码`;

  return (
    <div
      className={`mask-page${state.dragOverlay ? ' is-drag-over' : ''}`}
      ref={rootRef}
    >
      <div className="mask-page-inner">
        <div className="mask-hero">
          <div>
            <span className="mask-eyebrow">本地打码工作台</span>
            <h2>遮一下</h2>
            <p>
              在图片上涂抹、框选或拖出条带，添加马赛克、高斯模糊、心形贴纸或遮挡条带。
              从当前工作区读取原图，结果以新资产导回集合，不覆盖原图。
            </p>
          </div>
          <div className="mask-hero-badges">
            <span className="mask-hero-badge">
              <MaterialIcon name="lock" size={15} />
              本机画布处理
            </span>
            <span className="mask-hero-badge">
              <MaterialIcon name="folder_shared" size={15} />
              与工作区联动
            </span>
          </div>
        </div>

        <div className="mask-layout">
          <aside className="mask-side-column">
            <section className="mask-card mask-queue-card" aria-label="图像队列">
              <div className="mask-card-head">
                <div className="mask-card-title">
                  <MaterialIcon name="photo_library" size={18} />
                  <h3>图像队列</h3>
                  <span className="mask-count-pill">
                    {state.images.length} 张
                  </span>
                </div>
                <div className="mask-card-head-actions">
                  <button
                    className="mask-icon-btn danger"
                    type="button"
                    title="清空全部图片"
                    aria-label="清空全部图片"
                    disabled={state.images.length === 0}
                    onClick={() => controller.clearAllImages()}
                  >
                    <MaterialIcon name="delete_sweep" size={17} />
                  </button>
                </div>
              </div>

              <div className="mask-import-primary-row">
                <button
                  className="editor-primary-pill mask-add-btn"
                  type="button"
                  onClick={() => controller.triggerFilePicker()}
                >
                  <MaterialIcon name="add_photo_alternate" size={16} />
                  <span>添加图片</span>
                </button>
                <button
                  className="mask-icon-btn mask-paste-btn"
                  type="button"
                  title="从剪贴板粘贴图片（⌘V）"
                  aria-label="粘贴图片"
                  onClick={() => void controller.pasteFromClipboard()}
                >
                  <MaterialIcon name="content_paste" size={18} />
                </button>
              </div>

              <div className="mask-import-grid">
                <button
                  className="mask-quiet-btn"
                  type="button"
                  title="从文件夹批量导入"
                  onClick={() => controller.triggerFolderPicker()}
                >
                  <MaterialIcon name="folder_open" size={15} />
                  <span>文件夹</span>
                </button>
                <button
                  className="mask-quiet-btn"
                  type="button"
                  title="从当前工作区集合只读导入"
                  onClick={() => controller.openImportModal()}
                >
                  <MaterialIcon name="collections_bookmark" size={15} />
                  <span>工作区</span>
                </button>
                <button
                  className="mask-quiet-btn"
                  type="button"
                  title="载入示例图片"
                  onClick={() => controller.openDemoImages()}
                >
                  <MaterialIcon name="auto_awesome" size={15} />
                  <span>示例</span>
                </button>
              </div>

              <div className="mask-queue-hint">
                支持拖放图片或文件夹，或按 ⌘V 粘贴
              </div>

              <div
                className="mask-image-list"
                role="list"
                aria-label="已导入的图片"
              >
                {state.images.length === 0 ? (
                  <div className="mask-inline-empty">
                    还没有导入图片。选择上方按钮，或直接把图片拖进画布。
                  </div>
                ) : (
                  state.images.map((item, index) => {
                    const active = item.id === state.selectedId;
                    const count = item.effects.length;
                    const sourceLabel = item.source
                      ? maskSourceLabel(item.source)
                      : '本机导入';
                    const subline = item.loaded
                      ? `${count > 0 ? `${count} 处打码` : '未打码'} · ${sourceLabel}`
                      : '正在读取…';
                    return (
                      <article
                        key={item.id}
                        className={`mask-image-row${active ? ' active' : ''}${
                          item.loaded ? '' : ' is-loading'
                        }`}
                        data-image-id={item.id}
                        role="listitem"
                        aria-current={active ? 'true' : 'false'}
                        tabIndex={0}
                        title={item.path || item.name}
                        onClick={() => controller.selectImage(item.id)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault();
                            controller.selectImage(item.id);
                          }
                        }}
                      >
                        <div className="mask-image-thumb">
                          <img src={item.url} alt="" draggable={false} />
                          <span className="mask-image-index">
                            {String(index + 1).padStart(2, '0')}
                          </span>
                        </div>
                        <div className="mask-image-meta">
                          <span className="mask-image-name">{item.name}</span>
                          <span className="mask-image-sub">{subline}</span>
                        </div>
                        <button
                          className="mask-row-remove"
                          type="button"
                          title="移除这张图片"
                          aria-label={`移除 ${item.name}`}
                          onClick={(event) => {
                            event.stopPropagation();
                            controller.removeImage(item.id);
                          }}
                        >
                          <MaterialIcon name="close" size={14} />
                        </button>
                      </article>
                    );
                  })
                )}
              </div>

              <div className="mask-queue-foot">
                <span
                  className={`mask-status-dot${
                    state.images.length > 0 ? ' is-live' : ''
                  }`}
                  aria-hidden="true"
                />
                <span>{queueStatus}</span>
              </div>
              {state.persistenceWarning && (
                <div className="mask-alert warning" role="status">
                  {state.persistenceWarning}
                </div>
              )}
            </section>

            <section
              className="mask-card mask-output-card"
              aria-label="输出与导回"
            >
              <div className="mask-card-head">
                <div className="mask-card-title">
                  <MaterialIcon name="output" size={18} />
                  <h3>输出</h3>
                </div>
                <span className="mask-muted">
                  {state.format === 'image/png' ? 'PNG' : 'JPG'} · 原尺寸
                </span>
              </div>

              <div
                className="segmented-group"
                style={{ gridTemplateColumns: '1fr 1fr' }}
                role="group"
                aria-label="输出格式"
              >
                <button
                  className={`segmented-btn ${
                    state.format === 'image/png' ? 'active' : ''
                  }`}
                  type="button"
                  aria-pressed={state.format === 'image/png'}
                  onClick={() => controller.setFormat('image/png')}
                >
                  PNG
                </button>
                <button
                  className={`segmented-btn ${
                    state.format === 'image/jpeg' ? 'active' : ''
                  }`}
                  type="button"
                  aria-pressed={state.format === 'image/jpeg'}
                  onClick={() => controller.setFormat('image/jpeg')}
                >
                  JPG
                </button>
              </div>

              <button
                className="editor-primary-pill mask-export-primary"
                type="button"
                disabled={state.exporting || !selected || !selected.loaded}
                onClick={() => void controller.exportCurrentImage()}
              >
                <MaterialIcon name="download" size={16} />
                <span>
                  {state.exporting ? '正在导出…' : '导出这张'}
                </span>
              </button>

              <button
                className="pairing-btn mask-copy-btn"
                type="button"
                disabled={state.copying || state.exporting || !selected || !selected.loaded}
                title="复制编辑后的图片到系统剪贴板（⌘C / Ctrl+C）"
                onClick={() => void controller.copyCurrentImageToClipboard()}
              >
                <MaterialIcon name="content_copy" size={15} />
                <span>{state.copying ? '正在复制…' : '复制图片到剪贴板'}</span>
              </button>

              <div className="mask-output-actions">
                <button
                  className="pairing-btn"
                  type="button"
                  disabled={state.exporting || readyCount === 0}
                  onClick={() => void controller.exportAllImages()}
                >
                  <MaterialIcon name="folder_zip" size={15} />
                  <span>
                    {state.packingProgress
                      ? `打包 ${state.packingProgress.current}/${state.packingProgress.total}`
                      : '全部打包成 ZIP'}
                  </span>
                </button>
                <button
                  className="pairing-btn mask-btn-accent"
                  type="button"
                  disabled={
                    state.exporting || exportModal.exporting || readyCount === 0
                  }
                  onClick={() => controller.openExportModal()}
                >
                  <MaterialIcon name="upload" size={15} />
                  <span>导回工作区</span>
                </button>
              </div>

              <p className="mask-note">
                图片与打码记录仅保存在本机浏览器并按工作区隔离，确认清空才会删除。
                导回工作区始终上传为新资产，不覆盖原图；单图可进已有集合或未归类，
                全部导回会在所选父路径下新建集合。
              </p>
            </section>
          </aside>

          <section className="mask-main-column">
            <section
              className="mask-card mask-stage-card"
              aria-label="打码画布"
            >
              <div className="mask-stage-head">
                <div className="mask-stage-title">
                  <span className="mask-tool-badge">
                    <span
                      className="mask-tool-dot"
                      style={{ background: badgeColor }}
                    />
                    {isCursorMode ? '光标调整' : toolMeta.name}
                  </span>
                  <strong
                    className="mask-file-name"
                    title={selected ? selected.path || selected.name : undefined}
                  >
                    {selected ? selected.name : '等待导入'}
                  </strong>
                  <span className="mask-stage-meta">
                    {selected
                      ? selected.loaded
                        ? maskFormatDimensions(selected.width, selected.height)
                        : '正在读取…'
                      : '拖入图片开始'}
                  </span>
                </div>
                <div className="mask-history-actions">
                  <button
                    className="mask-icon-btn"
                    type="button"
                    title="撤销（⌘Z）"
                    aria-label="撤销"
                    disabled={!selected || selected.history.past.length === 0}
                    onClick={() => controller.undo()}
                  >
                    <MaterialIcon name="undo" size={17} />
                  </button>
                  <button
                    className="mask-icon-btn"
                    type="button"
                    title="重做（⇧⌘Z）"
                    aria-label="重做"
                    disabled={!selected || selected.history.future.length === 0}
                    onClick={() => controller.redo()}
                  >
                    <MaterialIcon name="redo" size={17} />
                  </button>
                </div>
              </div>

              <div
                className="mask-tool-row"
                role="toolbar"
                aria-label="打码工具"
              >
                <div
                  className="mask-mode-switch"
                  role="group"
                  aria-label="画笔与光标模式"
                >
                  <button
                    className={`mask-tool-btn mask-mode-btn${
                      state.mode === 'brush' ? ' active' : ''
                    }`}
                    data-mode="brush"
                    type="button"
                    aria-pressed={state.mode === 'brush'}
                    title="画笔打码（B）：使用当前打码工具继续绘制"
                    onClick={() => controller.setMode('brush')}
                  >
                    <MaterialIcon
                      name="brush"
                      size={16}
                      filled={state.mode === 'brush'}
                    />
                    <span>画笔</span>
                    <kbd>B</kbd>
                  </button>
                  <button
                    className={`mask-tool-btn mask-mode-btn${
                      state.mode === 'cursor' ? ' active' : ''
                    }`}
                    data-mode="cursor"
                    type="button"
                    aria-pressed={state.mode === 'cursor'}
                    title="光标调整（V）：选择并移动、缩放或旋转打码区域，空白拖动可框选多选"
                    onClick={() => controller.setMode('cursor')}
                  >
                    <MaterialIcon
                      name="open_with"
                      size={16}
                      filled={state.mode === 'cursor'}
                    />
                    <span>光标</span>
                    <kbd>V</kbd>
                  </button>
                </div>
                <span className="mask-tool-divider" aria-hidden="true" />
                {TOOL_ORDER.map((toolId) => {
                  const active = state.mode === 'brush' && state.tool === toolId;
                  return (
                    <button
                      key={toolId}
                      className={`mask-tool-btn${active ? ' active' : ''}`}
                      data-tool={toolId}
                      type="button"
                      aria-pressed={active}
                      title={`${TOOLS[toolId].name}（${TOOL_SHORTCUTS[toolId]}）`}
                      onClick={() => controller.setTool(toolId)}
                    >
                      <MaterialIcon
                        name={TOOL_ICONS[toolId]}
                        size={16}
                        filled={active}
                      />
                      <span>{TOOLS[toolId].name}</span>
                      <kbd>{TOOL_SHORTCUTS[toolId]}</kbd>
                    </button>
                  );
                })}
              </div>

              <div
                ref={canvasFrameRef}
                className={`mask-canvas-frame${
                  selected && selected.loaded ? ' has-image' : ''
                }${state.mode === 'cursor' ? ' is-cursor-mode' : ''}${
                  state.dragging ? ' is-dragging' : ''
                }`}
              >
                <div className="mask-canvas-stack">
                  <canvas
                    ref={editorCanvasRef}
                    className="mask-canvas mask-editor-canvas"
                    aria-label="图片编辑画布"
                  />
                  <canvas
                    ref={overlayCanvasRef}
                    className="mask-canvas mask-overlay-canvas"
                    aria-label="框选交互层"
                  />
                </div>

                {!selected && (
                  <div className="mask-empty-state">
                    <div className="mask-empty-icon" aria-hidden="true">
                      <MaterialIcon name="auto_fix_high" size={28} />
                    </div>
                    <h3>把图片拖进画布</h3>
                    <p>
                      选择工具涂抹或框选需要遮挡的区域。图片只在当前浏览器中处理，
                      也可以从当前工作区集合只读导入原图。
                    </p>
                    <div className="mask-empty-actions">
                      <button
                        className="editor-primary-pill"
                        type="button"
                        onClick={() => controller.triggerFilePicker()}
                      >
                        <MaterialIcon name="add_photo_alternate" size={16} />
                        <span>选择图片</span>
                      </button>
                      <button
                        className="pairing-btn"
                        type="button"
                        onClick={() => controller.openImportModal()}
                      >
                        <MaterialIcon name="collections_bookmark" size={15} />
                        <span>从工作区导入</span>
                      </button>
                      <button
                        className="mask-link-btn"
                        type="button"
                        onClick={() => controller.openDemoImages()}
                      >
                        查看示例
                      </button>
                    </div>
                  </div>
                )}

                {selected && !selected.loaded && (
                  <div className="mask-empty-state">
                    <div className="mask-empty-icon" aria-hidden="true">
                      <MaterialIcon
                        name="progress_activity"
                        size={28}
                        className="spin"
                      />
                    </div>
                    <h3>正在读取图片…</h3>
                  </div>
                )}

                <div
                  className="mask-selection-hint"
                  hidden={!state.selectionHint.visible}
                >
                  {state.selectionHint.text}
                </div>
              </div>

              <div className="mask-controls-bar">
                <div
                  className={`mask-color-control${
                    supportsColor ? '' : ' is-hidden'
                  }`}
                  style={{ ['--sticker-color' as string]: currentColor }}
                >
                  <span className="mask-control-label">颜色</span>
                  <div
                    className="mask-color-swatches"
                    role="group"
                    aria-label="贴纸与条带预设颜色"
                  >
                    {HEART_PALETTE.map((entry) => {
                      const active =
                        !colorableSelected &&
                        !randomMode &&
                        entry.color.toLowerCase() === currentColor.toLowerCase();
                      return (
                        <button
                          key={entry.color}
                          className={`mask-color-swatch${
                            active ? ' is-active' : ''
                          }`}
                          type="button"
                          data-sticker-color={entry.color}
                          style={{ ['--swatch' as string]: entry.color }}
                          title={entry.name}
                          aria-label={entry.name}
                          aria-pressed={active}
                          onClick={() => controller.setActiveColor(entry.color)}
                        />
                      );
                    })}
                  </div>
                  <label className="mask-custom-color" title="自定义颜色">
                    <input
                      type="color"
                      value={currentColor}
                      aria-label={colorInputLabel}
                      onChange={(event) =>
                        controller.setActiveColor(event.target.value, {
                          coalesce: Boolean(colorableSelected),
                        })
                      }
                      onBlur={() => controller.commitColorInput()}
                      onKeyDown={(event) => {
                        if (event.key === 'Escape') {
                          event.stopPropagation();
                          controller.cancelColorEdit();
                        }
                      }}
                    />
                    <span
                      className="mask-custom-color-face"
                      aria-hidden="true"
                      style={{ background: currentColor }}
                    />
                  </label>
                  <button
                    className={`mask-random-btn${randomMode ? ' is-active' : ''}`}
                    type="button"
                    disabled={Boolean(colorableSelected)}
                    title={
                      colorableSelected
                        ? '取消选择后可设置每次随机颜色'
                        : randomMode
                          ? '点击关闭每次随机'
                          : '开启后每次绘制都自动换色'
                    }
                    aria-label={
                      colorableSelected
                        ? '取消选择后可设置每次随机颜色'
                        : randomMode
                          ? '关闭每次随机颜色'
                          : '开启每次随机颜色'
                    }
                    aria-pressed={randomMode}
                    onClick={() => controller.toggleRandomColorMode()}
                  >
                    <MaterialIcon name="palette" size={14} />
                    <span>{randomMode ? '随机中' : '每次随机'}</span>
                  </button>
                </div>

                <label
                  className={`mask-range-control${
                    sizeControlVisible ? '' : ' is-hidden'
                  }`}
                >
                  <span>{sizeLabel}</span>
                  <input
                    type="range"
                    min={brushMin}
                    max={brushMax}
                    value={brushSize}
                    aria-label={sizeAriaLabel}
                    title="按住 Alt 滚动鼠标滚轮调整"
                    onChange={(event) =>
                      controller.setBrushSize(Number(event.target.value))
                    }
                    onPointerDown={() => controller.setBrushControlActive(true)}
                    onPointerUp={() => controller.setBrushControlActive(false)}
                    onKeyDown={() => controller.setBrushControlActive(true)}
                    onKeyUp={() => controller.setBrushControlActive(false)}
                    onBlur={() => controller.setBrushControlActive(false)}
                  />
                  <output>{brushSize}</output>
                </label>

                <label
                  className={`mask-range-control${
                    strengthControlVisible ? '' : ' is-hidden'
                  }`}
                >
                  <span>{strengthLabel}</span>
                  <input
                    type="range"
                    min={10}
                    max={100}
                    value={strengthValue}
                    aria-label={strengthLabel}
                    onChange={(event) =>
                      controller.setStrength(Number(event.target.value))
                    }
                    onPointerUp={() => controller.commitColorInput()}
                    onKeyUp={() => controller.commitColorInput()}
                    onBlur={() => controller.commitColorInput()}
                  />
                  <output>{strengthValue}</output>
                </label>

                <div className="mask-controls-hint">
                  {hintKey}：{hintText}
                </div>
              </div>
            </section>

            <section
              className="mask-card mask-records-card"
              aria-label="打码记录"
            >
              <div className="mask-card-head">
                <div className="mask-card-title">
                  <MaterialIcon name="layers" size={18} />
                  <h3>打码记录</h3>
                  <span className="mask-count-pill">
                    {selected ? selected.effects.length : 0}
                  </span>
                </div>
                <button
                  className="mask-link-btn"
                  type="button"
                  disabled={!selected || selected.effects.length === 0}
                  onClick={() => controller.clearEffects()}
                >
                  清空这张图的记录
                </button>
              </div>

              {selected && (
                <div className="mask-current-meta">
                  <span>
                    <MaterialIcon name="aspect_ratio" size={13} />
                    {selected.loaded
                      ? maskFormatDimensions(selected.width, selected.height)
                      : '读取中'}
                  </span>
                  <span>
                    <MaterialIcon name="description" size={13} />
                    {maskFormatBytes(selected.size)}
                  </span>
                  <span>
                    <MaterialIcon name="layers" size={13} />
                    {selected.effects.length} 处
                  </span>
                  {selected.source && (
                    <span
                      className="mask-current-source"
                      title={maskSourceTooltip(selected.source)}
                    >
                      <MaterialIcon name="folder" size={13} />
                      {selected.source.collectionPath ||
                        selected.source.collectionName ||
                        '工作区'}
                    </span>
                  )}
                </div>
              )}

              {selectedOpacityEffects.length > 0 && selectedOpacity !== null && (
                <div className="mask-opacity-control">
                  <div className="mask-opacity-head">
                    <span>
                      <MaterialIcon name="opacity" size={13} />
                      可视透明度
                      {selectedOpacityEffects.length > 1
                        ? `（已选 ${selectedOpacityEffects.length} 处）`
                        : ''}
                    </span>
                    <output>{selectedOpacity}%</output>
                  </div>
                  <input
                    type="range"
                    min={MOSAIC_OPACITY_MIN}
                    max={MOSAIC_OPACITY_MAX}
                    value={selectedOpacity}
                    aria-label="选中打码可视透明度"
                    onChange={(event) =>
                      controller.setOpacity(Number(event.target.value))
                    }
                    onPointerUp={() => controller.commitColorInput()}
                    onKeyUp={() => controller.commitColorInput()}
                    onBlur={() => controller.commitColorInput()}
                  />
                </div>
              )}

              <div className="mask-effect-list">
                {!selected ? (
                  <div className="mask-inline-empty">
                    选择一张图片，再在画布上拖出要遮住的区域。
                  </div>
                ) : selected.effects.length === 0 ? (
                  <div className="mask-inline-empty">
                    这张图还没有打码区域。使用上方工具在画布上涂抹、框选或拖出条带。
                  </div>
                ) : (
                  selected.effects.map((effect) => {
                    const tool = TOOLS[effect.type];
                    const editable = isEditableEffect(effect);
                    const isSelected =
                      editable && state.selectedEffectIds.includes(effect.id);
                    const swatchColor = effect.color || tool.color;
                    const widthPercent = Math.round((effect.w ?? 0) * 100);
                    const heightPercent = Math.round((effect.h ?? 0) * 100);
                    const detail =
                      effect.mode === 'brush' || effect.mode === 'line'
                        ? effectStrengthText(effect)
                        : `${effectStrengthText(
                            effect
                          )} · 区域 ${widthPercent}×${heightPercent}%`;
                    return (
                      <div
                        key={effect.id}
                        className={`mask-effect-row${
                          editable ? ' is-editable' : ''
                        }${isSelected ? ' is-selected' : ''}`}
                        data-effect-id={effect.id}
                        data-editable={editable ? 'true' : undefined}
                        role={editable ? 'button' : undefined}
                        tabIndex={editable ? 0 : undefined}
                        title={
                          editable
                            ? '点击选择；Ctrl / ⌘ + 点击可多选'
                            : undefined
                        }
                        onClick={(event) => {
                          if (editable) {
                            controller.setSelectedEffect(effect.id, {
                              additive: event.ctrlKey || event.metaKey,
                            });
                          }
                        }}
                        onKeyDown={(event) => {
                          if (
                            editable &&
                            (event.key === 'Enter' || event.key === ' ')
                          ) {
                            event.preventDefault();
                            controller.setSelectedEffect(effect.id);
                          }
                        }}
                        onMouseEnter={() => controller.setHoverEffect(effect.id)}
                        onMouseLeave={() => controller.setHoverEffect(null)}
                      >
                        <span
                          className="mask-effect-swatch"
                          style={{ ['--swatch' as string]: swatchColor }}
                        />
                        <div className="mask-effect-copy">
                          <strong>{tool.name}</strong>
                          <small>
                            {detail}
                            {typeof effect.opacity === 'number' &&
                            effect.opacity < 100
                              ? ` · 透明 ${Math.round(effect.opacity)}%`
                              : ''}
                          </small>
                        </div>
                        <button
                          className="mask-effect-delete"
                          type="button"
                          aria-label={`删除这处${tool.name}`}
                          onClick={(event) => {
                            event.stopPropagation();
                            controller.removeEffect(effect.id);
                          }}
                        >
                          <MaterialIcon name="close" size={14} />
                        </button>
                      </div>
                    );
                  })
                )}
              </div>

              <div className="mask-keyboard-hint" aria-label="快捷键">
                <span className="mask-keyboard-title">
                  <MaterialIcon name="keyboard" size={13} />
                  快捷键
                </span>
                <span>
                  <kbd>⌘Z</kbd>
                  <kbd>⇧⌘Z</kbd> 撤销 / 重做
                </span>
                <span>
                  <kbd>B</kbd> 画笔 · <kbd>V</kbd> 光标
                </span>
                <span>
                  <kbd>M</kbd>
                  <kbd>G</kbd>
                  <kbd>H</kbd>
                  <kbd>R</kbd>
                  <kbd>E</kbd> 打码工具
                </span>
                <span>
                  <kbd>Alt</kbd> + 滚轮 缩放画笔 · <kbd>Ctrl</kbd> + 滚轮 缩放画布
                </span>
                <span>
                  <kbd>Space</kbd> + 左键 / <kbd>中键</kbd> 拖动画面
                </span>
                <span>
                  <kbd>V</kbd> 空白拖动框选 · <kbd>Ctrl</kbd> + 点击多选
                </span>
                <span>
                  <kbd>Esc</kbd> 取消选择
                </span>
              </div>
            </section>
          </section>
        </div>
      </div>

      <div
        className={`mask-drop-overlay${state.dragOverlay ? ' is-visible' : ''}`}
        aria-hidden={!state.dragOverlay}
      >
        <div className="mask-drop-card">
          <div className="mask-drop-icon" aria-hidden="true">
            <MaterialIcon name="upload_file" size={26} />
          </div>
          <strong>松手加入队列</strong>
          <span>图片文件或整个文件夹都可以</span>
        </div>
      </div>

      {state.importModal.open && (
        <div
          className="flow-modal-backdrop"
          onClick={(event) => {
            if (event.target === event.currentTarget) {
              controller.closeImportModal();
            }
          }}
        >
          <div
            className="flow-modal-card mask-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="maskImportTitle"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="mask-modal-head">
              <div className="mask-modal-title">
                <MaterialIcon name="folder_open" size={21} />
                <div>
                  <h3 id="maskImportTitle">从工作区导入</h3>
                  <p>
                    只读读取当前工作区未回收、非标注集合中的原图，不修改来源集合或原资产。
                  </p>
                </div>
              </div>
              <button
                className="mask-icon-btn"
                type="button"
                aria-label="关闭导入面板"
                disabled={state.importModal.importing}
                onClick={() => controller.closeImportModal()}
              >
                <MaterialIcon name="close" size={20} />
              </button>
            </div>

            <div className="mask-modal-body">
              <label className="mask-field">
                <span>来源集合</span>
                <CascadeMenu
                  ariaLabel="选择来源集合"
                  value={state.importModal.collectionId}
                  valueLabel={importValueLabel}
                  disabled={
                    state.importModal.importing ||
                    importCollections.length === 0
                  }
                  placeholder="尚未读取到可用集合"
                  selectableBranches
                  onChange={(value) => controller.setImportCollectionId(value)}
                  items={importTreeItems}
                />
              </label>

              <div
                className={statusAlertClass(state.importModal.status.tone)}
                role="status"
              >
                {state.importModal.status.text}
              </div>

              <p className="mask-hint">
                导入只读取当前活动工作区的原始图片（
                <code>/media/&lt;id&gt;/orig</code>，不可用时回退当前图片），
                不会写回来源集合或原资产。
              </p>
            </div>

            <div className="mask-modal-foot">
              <button
                className="pairing-btn"
                type="button"
                disabled={state.importModal.importing}
                onClick={() => controller.closeImportModal()}
              >
                取消
              </button>
              <button
                className="editor-primary-pill"
                type="button"
                disabled={
                  state.importModal.importing ||
                  !importSelected ||
                  importSelected.count === 0
                }
                onClick={() => void controller.confirmImportCollection()}
              >
                <MaterialIcon
                  name={
                    state.importModal.importing
                      ? 'progress_activity'
                      : 'file_download'
                  }
                  size={16}
                  className={state.importModal.importing ? 'spin' : undefined}
                />
                <span>
                  {state.importModal.importing
                    ? '正在读取…'
                    : `导入集合图片${
                        importSelected?.count
                          ? `（${importSelected.count} 张）`
                          : ''
                      }`}
                </span>
              </button>
            </div>
          </div>
        </div>
      )}

      {exportModal.open && (
        <div
          className="flow-modal-backdrop"
          onClick={(event) => {
            if (event.target === event.currentTarget) {
              controller.closeExportModal();
            }
          }}
        >
          <div
            className="flow-modal-card mask-modal wide"
            role="dialog"
            aria-modal="true"
            aria-labelledby="maskExportTitle"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="mask-modal-head">
              <div className="mask-modal-title">
                <MaterialIcon name="upload" size={21} />
                <div>
                  <h3 id="maskExportTitle">导回工作区</h3>
                  <p>
                    单图可导回已有集合或未归类；全部导回会在所选父路径下新建集合后批量上传。
                  </p>
                </div>
              </div>
              <button
                className="mask-icon-btn"
                type="button"
                aria-label="关闭导回面板"
                onClick={() => controller.closeExportModal()}
              >
                <MaterialIcon name="close" size={20} />
              </button>
            </div>

            <div className="mask-modal-body">
              <div className="mask-notice">
                <MaterialIcon name="shield" size={16} />
                <span>
                  <strong>始终新建资产</strong>
                  ：不覆盖原图或来源集合；标注数据集与合并只读集合不会被写入。
                </span>
              </div>

              <div className="mask-export-grid">
                <section
                  className="mask-export-section"
                  aria-labelledby="maskSingleExportHeading"
                >
                  <div className="mask-export-head">
                    <h4 id="maskSingleExportHeading">导回当前图</h4>
                    <span>上传到已有集合或未归类</span>
                  </div>
                  <label className="mask-field">
                    <span>目标集合</span>
                    <CascadeMenu
                      ariaLabel="选择目标集合"
                      value={exportModal.targetCollectionId}
                      valueLabel={exportTargetValueLabel}
                      disabled={exportModal.exporting}
                      selectableBranches
                      onChange={(value) => controller.setExportTargetId(value)}
                      items={exportTargetTreeItems}
                    />
                  </label>
                  <p className="mask-hint">
                    默认选中当前图片的来源集合（若仍可写）；也可改选其他未回收集合或未归类。
                  </p>
                  {selected && selected.loaded && selected.effects.length === 0 && (
                    <p
                      className="mask-hint mask-export-empty-hint"
                      role="note"
                    >
                      当前图片没有打码记录：导回只会保存当前像素，不会包含可编辑的打码数据。
                    </p>
                  )}
                  <div className="mask-export-action-row">
                    <button
                      className="editor-primary-pill"
                      type="button"
                      disabled={
                        exportModal.exporting || !selected || !selected.loaded
                      }
                      onClick={() => void controller.exportCurrentToWorkspace()}
                    >
                      <MaterialIcon name="upload" size={16} />
                      <span>{controller.getSingleExportButtonLabel()}</span>
                    </button>
                  </div>
                </section>

                <section
                  className="mask-export-section"
                  aria-labelledby="maskBatchExportHeading"
                >
                  <div className="mask-export-head">
                    <h4 id="maskBatchExportHeading">全部导回</h4>
                    <span>在所选父路径下新建集合并批量上传</span>
                  </div>
                  <label className="mask-field">
                    <span>目标父路径（新集合将创建在这里）</span>
                    <CascadeMenu
                      ariaLabel="选择目标父路径"
                      value={exportModal.parentId || ''}
                      valueLabel={exportParentValueLabel}
                      disabled={exportModal.exporting}
                      selectableBranches
                      onChange={(value) =>
                        controller.setExportParentId(value || null)
                      }
                      items={exportParentTreeItems}
                    />
                  </label>
                  <p className="mask-path-preview">
                    新集合父路径：
                    <strong>
                      {exportModal.parentId
                        ? controller.getCollectionPath(exportModal.parentId)
                        : '根'}
                    </strong>
                  </p>
                  <label className="mask-field">
                    <span>新集合名称</span>
                    <input
                      type="text"
                      maxLength={200}
                      autoComplete="off"
                      placeholder="例如：来源集合_masked_20261219-153000"
                      value={exportModal.collectionName}
                      disabled={exportModal.exporting}
                      onChange={(event) =>
                        controller.setExportCollectionName(event.target.value)
                      }
                    />
                  </label>
                  <label className="mask-field">
                    <span>新集合类型</span>
                    <FilterSelect
                      ariaLabel="选择新集合类型"
                      value={exportModal.datasetType}
                      disabled={exportModal.exporting}
                      onChange={(value) =>
                        controller.setExportDatasetType(
                          value === 't2i' ? 't2i' : 'normal'
                        )
                      }
                      options={[
                        { value: 'normal', label: '普通集合' },
                        { value: 't2i', label: 'T2I 训练集' },
                      ]}
                    />
                  </label>
                  <div className="mask-export-action-row">
                    <button
                      className="pairing-btn mask-btn-accent"
                      type="button"
                      disabled={exportModal.exporting || readyCount === 0}
                      onClick={() => void controller.exportAllToWorkspace()}
                    >
                      <MaterialIcon name="create_new_folder" size={15} />
                      <span>{controller.getBatchExportButtonLabel()}</span>
                    </button>
                  </div>
                </section>
              </div>

              <p className="mask-format-note">
                输出格式沿用当前设置：
                <strong>{state.format === 'image/png' ? 'PNG' : 'JPG'}</strong>
                ，保持原图像素尺寸；文件名带 <code>-masked</code>。
                切换目标集合或输出格式后可再次导回当前图。
              </p>

              <div
                className="mask-progress"
                hidden={!exportModal.progressVisible}
              >
                <div className="mask-progress-head">
                  <span>{exportModal.progressText || '准备中…'}</span>
                  <span>{Math.round(exportModal.progressPercent)}%</span>
                </div>
                <progress max={100} value={exportModal.progressPercent} />
              </div>

              <div
                className={statusAlertClass(exportModal.status.tone)}
                role="status"
              >
                {exportModal.status.text}
              </div>

              {exportModal.resultKind === 'single' &&
                (singleEntry || singleFailure) && (
                  <div
                    className={`mask-result${
                      singleFailure && !singleEntry ? ' is-error' : ''
                    }`}
                    role="status"
                  >
                    {singleEntry ? (
                      <>
                        <h4>
                          <MaterialIcon name="check_circle" size={16} />
                          导回完成（未新建集合）
                        </h4>
                        <p>
                          目标集合：<strong>{singleTargetPath}</strong>
                          {singleTargetId ? (
                            <>
                              {' '}
                              · <code>{singleTargetId}</code>
                            </>
                          ) : (
                            ' · 未归类'
                          )}
                        </p>
                        <p>
                          新资产 ID：<code>{singleEntry.assetId}</code>
                        </p>
                        <p>
                          文件名：<span>{singleEntry.filename}</span>
                          ；原资产与来源集合未修改。
                        </p>
                      </>
                    ) : (
                      <>
                        <h4>
                          <MaterialIcon name="error_outline" size={16} />
                          导回当前图失败
                        </h4>
                        <p>
                          目标集合：<strong>{singleTargetPath}</strong>
                        </p>
                        <p>{singleFailure?.message}</p>
                        <p>重试会再次上传到同一目标集合，不会创建新集合。</p>
                      </>
                    )}
                  </div>
                )}

              {exportModal.resultKind === 'batch' &&
                exportRun?.collection && (
                  <div
                    className={`mask-result${
                      batchFailures.length > 0 ? ' is-error' : ''
                    }`}
                    role="status"
                  >
                    <h4>
                      <MaterialIcon
                        name={
                          batchFailures.length > 0
                            ? 'warning_amber'
                            : 'check_circle'
                        }
                        size={16}
                      />
                      {batchFailures.length > 0
                        ? '已创建新集合，部分上传失败'
                        : '导回完成'}
                    </h4>
                    <p>
                      新集合完整路径：
                      <strong>{exportRun.collectionPath}</strong> · 新集合 ID：
                      <code>{exportRun.collection.id}</code>
                    </p>
                    <p>
                      成功数量：<strong>{batchUploaded.length}</strong> 张
                      {exportRun.reused
                        ? '（复用了本次已创建的新集合）'
                        : ''}
                    </p>
                    {batchUploaded.length > 0 && (
                      <ul className="mask-result-list">
                        {batchUploaded.map((entry) => (
                          <li key={entry.assetId}>
                            <span>{entry.filename}</span>
                            <code>{entry.assetId}</code>
                          </li>
                        ))}
                      </ul>
                    )}
                    {batchFailures.length > 0 && (
                      <>
                        <p>失败项目：</p>
                        <ul className="mask-result-list is-error">
                          {batchFailures.map((entry) => (
                            <li key={entry.filename}>
                              <span>
                                {entry.filename}：{entry.message}
                              </span>
                              <span>失败</span>
                            </li>
                          ))}
                        </ul>
                      </>
                    )}
                  </div>
                )}
            </div>

            <div className="mask-modal-foot">
              <button
                className="pairing-btn"
                type="button"
                hidden={!controller.canStartAnotherBatch()}
                onClick={() => void controller.startAnotherBatchExport()}
              >
                <MaterialIcon name="create_new_folder" size={15} />
                <span>再次新建集合并导回</span>
              </button>
              <button
                className="pairing-btn"
                type="button"
                onClick={() => controller.closeExportModal()}
              >
                关闭
              </button>
            </div>
          </div>
        </div>
      )}

      <div
        className={`mask-toast${state.toast.error ? ' is-error' : ''}${
          state.toast.visible ? ' is-visible' : ''
        }`}
        role="status"
        aria-live="polite"
      >
        {state.toast.message}
      </div>

      <input
        ref={fileInputRef}
        type="file"
        accept="image/*"
        multiple
        hidden
      />
      <input
        ref={(element) => {
          folderInputRef.current = element;
          if (element) {
            element.setAttribute('webkitdirectory', '');
            element.setAttribute('directory', '');
          }
        }}
        type="file"
        accept="image/*"
        multiple
        hidden
      />
    </div>
  );
};
