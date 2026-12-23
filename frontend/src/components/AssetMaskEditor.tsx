import React, {
  useEffect,
  useLayoutEffect,
  useReducer,
  useRef,
  useState,
} from 'react';
import { apiClient } from '../services/apiClient';
import type { MediaAsset } from '../types/flow';
import { MaterialIcon } from './MaterialIcon';
import {
  BAR_WIDTH_MAX,
  BAR_WIDTH_MIN,
  BRUSH_SIZE_MAX,
  BRUSH_SIZE_MIN,
  HEART_PALETTE,
  MOSAIC_OPACITY_MAX,
  MOSAIC_OPACITY_MIN,
  TOOLS,
  canvasToBlob,
  cloneEffects,
  ensureImageFilename,
  isEditableEffect,
  normalizeHexColor,
  outputName,
  renderItemCanvas,
  restoredEffects,
} from './mask-desk/engine';
import {
  MaskDeskController,
  effectStrengthText,
  type MaskDeskHost,
} from './mask-desk/controller';
import type { MaskToolId } from './mask-desk/types';

interface AssetMaskEditorProps {
  asset: MediaAsset;
  onCancel: () => void;
  onSaved: (asset: MediaAsset, mode: 'update' | 'create') => void;
  onApplyAssetMask?: (
    assetId: string,
    file: File,
    maskData: unknown[],
    maskBase: File | null
  ) => Promise<MediaAsset | null>;
  onCreateMaskedAsset?: (
    collectionId: string | null,
    file: File,
    maskData: unknown[],
    maskBase: File | null
  ) => Promise<MediaAsset | null>;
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

export const AssetMaskEditor: React.FC<AssetMaskEditorProps> = ({
  asset,
  onCancel,
  onSaved,
  onApplyAssetMask,
  onCreateMaskedAsset,
}) => {
  const [, forceRender] = useReducer((value: number) => value + 1, 0);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const frameRef = useRef<HTMLDivElement | null>(null);
  const toolbarRef = useRef<HTMLDivElement | null>(null);
  const toolbarFullWidthRef = useRef(0);
  const [toolbarCompact, setToolbarCompact] = useState(false);
  const editorCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const overlayCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const baseBlobRef = useRef<Blob | null>(null);
  const baseMetaRef = useRef<{ filename: string; contentType: string } | null>(
    null
  );

  const controllerRef = useRef<MaskDeskController | null>(null);
  if (!controllerRef.current) {
    const host: MaskDeskHost = {
      workspaceId: apiClient.getActiveWorkspaceId(),
      collections: [],
      assets: [asset],
      getResolvedCollectionAssets: () => [],
      createCollection: async () => null,
      onAssetsUploaded: () => undefined,
      onRefreshWorkspace: async () => undefined,
    };
    controllerRef.current = new MaskDeskController(host, {
      persistence: false,
      allowFileImport: false,
    });
  }
  const controller = controllerRef.current;

  useEffect(() => {
    const unsubscribe = controller.subscribe(forceRender);
    const detach = controller.attach({
      root: null,
      canvasFrame: frameRef.current,
      editorCanvas: editorCanvasRef.current,
      overlayCanvas: overlayCanvasRef.current,
      fileInput: null,
      folderInput: null,
    });
    controller.start();
    let cancelled = false;
    void (async () => {
      setLoading(true);
      setError(null);
      try {
        const fetched = asset.maskBaseUrl
          ? await apiClient.fetchAssetBlob(asset.id, 'mask-base')
          : await apiClient.fetchAssetBlob(asset.id, 'current');
        if (cancelled) return;
        baseBlobRef.current = fetched.blob;
        const contentType =
          fetched.contentType || fetched.blob.type || 'image/png';
        const filename = ensureImageFilename(
          asset.title || asset.id,
          contentType
        );
        baseMetaRef.current = { filename, contentType };
        const item = await controller.loadEmbeddedAsset(
          asset,
          fetched.blob,
          contentType,
          restoredEffects(asset.maskData)
        );
        if (!item) throw new Error('无法读取图像');
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : String(err));
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
      unsubscribe();
      detach();
      controller.stop();
    };
  }, [asset.id, controller]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.isComposing || event.keyCode === 229) {
        return;
      }
      if (controller.state.selectedEffectId) return;
      if (saving) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      onCancel();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [controller, onCancel, saving]);

  const state = controller.state;
  const item = controller.getSelectedImage();
  const selectedEffects = controller.getSelectedEffects(item);
  const selectedEffect = controller.getSelectedEffect(item);
  const colorableSelected = controller.getSelectedColorableEffect(item);
  const supportsColor = controller.supportsColorTool();
  const toolMeta = TOOLS[state.tool];
  const isCursorMode = state.mode === 'cursor';
  const currentColor = normalizeHexColor(controller.getCurrentStickerColor());
  const randomMode = Boolean(
    state.randomColorModes[state.tool as 'heart' | 'bar']
  );
  const hasSelection = selectedEffects.length > 0;
  const selectedSizeEffects = controller.getSelectedSizeEffects(item);
  const selectedStrengthEffects = controller.getSelectedStrengthEffects(item);
  const selectedBrushSize = controller.getSelectedBrushSize(item);
  const selectedStrength = controller.getSelectedStrength(item);
  const selectedOpacityEffects = controller.getSelectedOpacityEffects(item);
  const selectedOpacity = controller.getSelectedOpacity(item);
  const opacityControlVisible = selectedOpacity !== null;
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
  const brushMin = hasSelection
    ? allSelectedBrush
      ? BRUSH_SIZE_MIN
      : BAR_WIDTH_MIN
    : toolMeta.line
      ? BAR_WIDTH_MIN
      : BRUSH_SIZE_MIN;
  const brushMax = BRUSH_SIZE_MAX;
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
  const colorableType = colorableSelected ? colorableSelected.type : state.tool;
  const colorInputLabel =
    colorableType === 'bar' ? '自定义条带颜色' : '自定义心形贴纸颜色';
  const inPlace = Boolean(onApplyAssetMask);

  useLayoutEffect(() => {
    const toolbar = toolbarRef.current;
    const stage = toolbar?.parentElement;
    if (!toolbar || !stage) return;
    let cancelled = false;
    const update = () => {
      if (cancelled) return;
      const available = stage.clientWidth - 24;
      if (!toolbarCompact) {
        const naturalWidth =
          toolbar.scrollWidth + (toolbar.offsetWidth - toolbar.clientWidth);
        toolbarFullWidthRef.current = naturalWidth;
        if (naturalWidth > available + 1) {
          setToolbarCompact(true);
        }
      } else {
        const naturalWidth = toolbarFullWidthRef.current;
        if (naturalWidth > 0 && naturalWidth <= available) {
          setToolbarCompact(false);
        }
      }
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(stage);
    if (document.fonts?.ready) {
      void document.fonts.ready.then(update).catch(() => undefined);
    }
    return () => {
      cancelled = true;
      observer.disconnect();
    };
  }, [toolbarCompact]);

  const handleApply = async () => {
    if (!controller || saving || loading) return;
    const current = controller.getSelectedImage();
    if (!current || !current.loaded) return;
    setSaving(true);
    setError(null);
    try {
      const effects = cloneEffects(current.effects);
      const canvas = renderItemCanvas(current, 'image/png');
      if (!canvas) throw new Error('图片还没有准备好');
      const blob = await canvasToBlob(canvas, 'image/png');
      const baseMeta = baseMetaRef.current;
      const baseName =
        baseMeta?.filename ||
        ensureImageFilename(asset.title || asset.id, 'image/png');
      const outName = outputName({ name: baseName }, 'image/png');
      const file = new File([blob], outName, { type: 'image/png' });
      const baseBlob = baseBlobRef.current;
      const baseFile = baseBlob
        ? new File([baseBlob], baseName, {
            type: baseMeta?.contentType || baseBlob.type || 'image/png',
          })
        : null;
      let saved: MediaAsset | null = null;
      if (inPlace) {
        if (!onApplyAssetMask) throw new Error('当前环境不支持保存打码修改');
        saved = await onApplyAssetMask(asset.id, file, effects, baseFile);
      } else {
        if (!onCreateMaskedAsset) throw new Error('当前环境不支持生成打码资产');
        saved = await onCreateMaskedAsset(
          asset.collectionId || null,
          file,
          effects,
          baseFile
        );
      }
      if (!saved) throw new Error('保存打码结果失败');
      onSaved(saved, inPlace ? 'update' : 'create');
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="editor-body editor-mask-body">
      <div className="editor-stage editor-mask-stage">
        <div
          ref={toolbarRef}
          className={`editor-mask-toolbar${
            toolbarCompact ? ' is-compact' : ''
          }`}
          role="toolbar"
          aria-label="打码工具"
        >
          <div
            className="mask-mode-switch"
            role="group"
            aria-label="画笔与光标模式"
          >
            <button
              type="button"
              className={`mask-tool-btn mask-mode-btn ${
                state.mode === 'brush' ? 'active' : ''
              }`}
              data-mode="brush"
              title="画笔打码（B）：使用当前打码工具继续绘制"
              aria-pressed={state.mode === 'brush'}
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
              type="button"
              className={`mask-tool-btn mask-mode-btn ${
                state.mode === 'cursor' ? 'active' : ''
              }`}
              data-mode="cursor"
              title="光标调整（V）：选择并移动、缩放或旋转打码区域，空白拖动可框选多选"
              aria-pressed={state.mode === 'cursor'}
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
          <span className="editor-mask-divider" aria-hidden="true" />
          {TOOL_ORDER.map((toolId) => (
            <button
              key={toolId}
              type="button"
              className={`mask-tool-btn ${
                state.mode === 'brush' && state.tool === toolId ? 'active' : ''
              }`}
              title={`${TOOLS[toolId].name}（${TOOL_SHORTCUTS[toolId]}）`}
              aria-pressed={state.mode === 'brush' && state.tool === toolId}
              onClick={() => controller.setTool(toolId)}
            >
              <MaterialIcon name={TOOL_ICONS[toolId]} size={16} />
              <span>{TOOLS[toolId].name}</span>
              <kbd>{TOOL_SHORTCUTS[toolId]}</kbd>
            </button>
          ))}
          <span className="editor-mask-divider" aria-hidden="true" />
          <button
            type="button"
            className="mask-icon-btn"
            title="撤销（⌘Z）"
            aria-label="撤销"
            disabled={!item || item.history.past.length === 0}
            onClick={() => controller.undo()}
          >
            <MaterialIcon name="undo" size={17} />
          </button>
          <button
            type="button"
            className="mask-icon-btn"
            title="重做（⇧⌘Z）"
            aria-label="重做"
            disabled={!item || item.history.future.length === 0}
            onClick={() => controller.redo()}
          >
            <MaterialIcon name="redo" size={17} />
          </button>
          <button
            type="button"
            className="mask-icon-btn danger"
            title="删除所选打码（Delete）"
            aria-label="删除所选打码"
            disabled={selectedEffects.length === 0}
            onClick={() => {
              controller.removeSelectedEffects();
            }}
          >
            <MaterialIcon name="delete" size={17} />
          </button>
        </div>

        <div
          className={`mask-canvas-frame editor-mask-frame${
            state.mode === 'cursor' ? ' is-cursor-mode' : ''
          }`}
          ref={frameRef}
        >
          <div className="mask-canvas-stack">
            <canvas
              ref={editorCanvasRef}
              className="mask-canvas mask-editor-canvas"
              aria-label="打码编辑画布"
            />
            <canvas
              ref={overlayCanvasRef}
              className="mask-canvas mask-overlay-canvas"
              aria-label="打码交互层"
            />
          </div>
          {loading && (
            <div className="editor-mask-loading">
              <MaterialIcon
                name="progress_activity"
                size={18}
                className="spin"
              />
              <span>正在载入可编辑打码数据…</span>
            </div>
          )}
        </div>

        <div className="editor-mask-dock">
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

            <label
              className={`mask-range-control${
                opacityControlVisible ? '' : ' is-hidden'
              }`}
            >
              <span>透明度</span>
              <input
                type="range"
                min={MOSAIC_OPACITY_MIN}
                max={MOSAIC_OPACITY_MAX}
                value={selectedOpacity ?? 100}
                aria-label="选中打码可视透明度"
                onChange={(event) =>
                  controller.setOpacity(Number(event.target.value))
                }
                onPointerUp={() => controller.commitColorInput()}
                onKeyUp={() => controller.commitColorInput()}
                onBlur={() => controller.commitColorInput()}
              />
              <output>{selectedOpacity ?? 100}</output>
            </label>

            <div className="mask-controls-hint">
              {isCursorMode
                ? selectedEffects.length > 1
                  ? `已选 ${selectedEffects.length} 处 · 可批量调整颜色 / 粗细 / 强度`
                  : selectedEffect
                    ? '移动 · 缩放 · 旋转 · 可调整属性'
                    : '点击打码区域选中并调整'
                : toolMeta.action}
            </div>
          </div>

          <div className="editor-mask-actions">
            <div className="editor-mask-meta">
              <span>{item?.effects.length || 0} 处打码</span>
              {isCursorMode && <span>光标调整</span>}
              {selectedEffects.length > 0 && (
                <span>
                  已选中：
                  {selectedEffects.length > 1
                    ? `${selectedEffects.length} 处`
                    : TOOLS[selectedEffects[0].type].name}
                </span>
              )}
              {error && (
                <span className="editor-mask-error" role="alert">
                  {error}
                </span>
              )}
            </div>
            <div className="editor-mask-buttons">
              <button
                type="button"
                className="pairing-btn"
                disabled={saving}
                onClick={onCancel}
              >
                取消
              </button>
              <button
                type="button"
                className="editor-primary-pill"
                disabled={saving || loading || !item?.loaded}
                onClick={() => void handleApply()}
              >
                <MaterialIcon
                  name={saving ? 'progress_activity' : 'check'}
                  size={16}
                  className={saving ? 'spin' : undefined}
                />
                <span>
                  {saving
                    ? '正在保存…'
                    : inPlace
                      ? '应用打码修改'
                      : '生成打码资产'}
                </span>
              </button>
            </div>
          </div>
        </div>

        <div
          className={`mask-toast${state.toast.error ? ' is-error' : ''}${
            state.toast.visible ? ' is-visible' : ''
          }`}
          role="status"
          aria-live="polite"
        >
          {state.toast.message}
        </div>
      </div>

      <aside className="editor-history-drawer editor-mask-drawer" aria-label="打码记录">
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 8,
          }}
        >
          <div
            style={{
              fontFamily: 'var(--font-display)',
              fontSize: 14,
              fontWeight: 500,
            }}
          >
            打码记录
          </div>
          <span className="mask-count-pill">{item?.effects.length || 0}</span>
        </div>
        <div
          style={{
            fontSize: 11.5,
            lineHeight: 1.5,
            color: 'var(--foreground-muted)',
          }}
        >
          直接在这里调整当前图像的打码区域；点击记录或画布区域可移动、缩放、旋转，应用后会保存新的像素与可编辑 mask 数据。
        </div>
        <button
          type="button"
          className="mask-link-btn"
          disabled={!item || item.effects.length === 0}
          onClick={() => controller.clearEffects()}
          style={{ alignSelf: 'flex-start' }}
        >
          清空全部打码
        </button>
        <div className="mask-effect-list">
          {!item || item.effects.length === 0 ? (
            <div className="mask-inline-empty">
              还没有打码区域。使用顶部工具在画布上涂抹、框选或拖出条带。
            </div>
          ) : (
            item.effects.map((effect) => {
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
                  : `${effectStrengthText(effect)} · 区域 ${widthPercent}×${heightPercent}%`;
              const opacitySuffix =
                typeof effect.opacity === 'number' && effect.opacity < 100
                  ? ` · 透明 ${Math.round(effect.opacity)}%`
                  : '';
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
                      {opacitySuffix}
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
            <kbd>Delete</kbd> 删除所选 · <kbd>Esc</kbd> 取消
          </span>
        </div>
      </aside>
    </div>
  );
};
