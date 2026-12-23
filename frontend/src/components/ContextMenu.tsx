import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { findNearestAspect } from './CropModal';
import { MaterialIcon } from './MaterialIcon';
import {
  getDatasetTypeMeta,
  type CollectionItem,
  type ContextMenuState,
  type MediaAsset,
  type PairingSide,
} from '../types/flow';

export interface I2iCopySelection {
  startIds: string[];
  endIds: string[];
  allIds: string[];
  pairs: Array<{
    startAssetId: string;
    endAssetId: string;
    instruction: string;
  }>;
}

interface ContextMenuProps {
  menu: ContextMenuState;
  asset?: MediaAsset;
  collection?: CollectionItem;
  selectedCount: number;
  pairUpscaleTargets?: { startIds: string[]; endIds: string[]; bothIds: string[] } | null;
  i2iCopySelection?: I2iCopySelection | null;
  onCopyI2iSelection?: (kind: 'start' | 'end' | 'pair' | 'all', selection: I2iCopySelection) => void;
  onClose: () => void;
  onFavoriteAsset: (id: string) => void;
  onFavoriteCollection: (id: string) => void;
  onReusePrompt: (asset: MediaAsset) => void;
  onUpscaleAssets: (ids: string[]) => void;
  onCaptionAssets: (ids: string[]) => void;
  onOpenCaptionAsset: (id: string) => void;
  onCropAsset: (id: string) => void;
  onAutoCropAssets: (ids: string[]) => void;
  onRestoreCropAsset: (id: string) => void;
  onAddToPrompt: (ids: string[]) => void;
  onDownloadAsset: (asset: MediaAsset, format: string) => void;
  onDownloadCollection: (col: CollectionItem) => void;
  onOpenDatasetConfig: (col: CollectionItem) => void;
  onOpenPushTrain: (col: CollectionItem) => void;
  onExportDatasetZip: (col: CollectionItem) => void;
  onOpenTransferAssets?: (assetIds: string[]) => void;
  onOpenTransferCollection?: (col: CollectionItem) => void;
  onDuplicateCollection?: (col: CollectionItem) => void;
  onOpenMaskDeskAsset?: (assetId: string) => void;
  onOpenMaskDeskCollection?: (col: CollectionItem) => void;
  onOpenMaskDeskAssets?: (assetIds: string[]) => void;
  onOpenPairing?: (collectionId: string) => void;
  onSendCollectionToPairing?: (collectionId: string, side: PairingSide) => void;
  onSendAssetsToPairing?: (assetIds: string[], side: PairingSide) => void;
  onDuplicateAsset: (id: string) => void;
  onRenameAsset: (asset: MediaAsset) => void;
  onRenameCollection: (col: CollectionItem) => void;
  onTrashAssets: (ids: string[]) => void;
  onTrashCollection: (id: string) => void;
  onCreateCollection: () => void;
  onCreateMergedDataset?: () => void;
  onCreateMergedFromSelection?: () => void;
  canMergeSelectedCollections?: boolean;
  onTriggerUpload: () => void;
  onCreateCollectionFromSelection: () => void;
  onBatchDownloadSelection: () => void;
  onBatchDuplicateSelection: () => void;
  onRestoreSelected: (ids: { assets: string[]; collections: string[] }) => void;
  onDeleteSelected: (ids: { assets: string[]; collections: string[] }) => void;
  onClearSelection: () => void;
  /** Expands the current archive selection into `{ assets, collections }` ids. */
  resolveArchiveSelection: () => { assets: string[]; collections: string[] };
}

export const ContextMenu: React.FC<ContextMenuProps> = ({
  menu,
  asset,
  collection,
  selectedCount,
  pairUpscaleTargets,
  i2iCopySelection,
  onCopyI2iSelection,
  onClose,
  onFavoriteAsset,
  onFavoriteCollection,
  onReusePrompt,
  onUpscaleAssets,
  onCaptionAssets,
  onOpenCaptionAsset,
  onCropAsset,
  onAutoCropAssets,
  onRestoreCropAsset,
  onAddToPrompt,
  onDownloadAsset,
  onDownloadCollection,
  onOpenDatasetConfig,
  onOpenPushTrain,
  onExportDatasetZip,
  onOpenTransferAssets,
  onOpenTransferCollection,
  onDuplicateCollection,
  onOpenMaskDeskAsset,
  onOpenMaskDeskCollection,
  onOpenMaskDeskAssets,
  onOpenPairing,
  onSendCollectionToPairing,
  onSendAssetsToPairing,
  onDuplicateAsset,
  onRenameAsset,
  onRenameCollection,
  onTrashAssets,
  onTrashCollection,
  onCreateCollection,
  onCreateMergedDataset,
  onCreateMergedFromSelection,
  canMergeSelectedCollections = false,
  onTriggerUpload,
  onCreateCollectionFromSelection,
  onBatchDownloadSelection,
  onBatchDuplicateSelection,
  onClearSelection,
  resolveArchiveSelection,
  onRestoreSelected,
  onDeleteSelected,
}) => {
  const menuRef = useRef<HTMLDivElement>(null);
  const holdTimerRef = useRef<number | null>(null);
  const suppressCropClickRef = useRef(false);
  const [pos, setPos] = useState({ left: menu.x, top: menu.y });
  const [downloadSubOpen, setDownloadSubOpen] = useState(false);
  const [cropSubOpen, setCropSubOpen] = useState(false);
  const [pairingSubOpen, setPairingSubOpen] = useState(false);
  const [upscaleSubOpen, setUpscaleSubOpen] = useState(false);
  const [copySubOpen, setCopySubOpen] = useState(false);
  const [cropHolding, setCropHolding] = useState(false);
  const [dragHoverSubAction, setDragHoverSubAction] = useState<string | null>(null);

  useLayoutEffect(() => {
    if (!menu.open || !menuRef.current) return;
    const rect = menuRef.current.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let left = menu.x;
    let top = menu.y;
    if (left + rect.width > vw - 12) left = Math.max(12, vw - rect.width - 12);
    if (top + rect.height > vh - 12) top = Math.max(12, vh - rect.height - 12);
    setPos({ left, top });
  }, [menu.open, menu.x, menu.y, menu.targetType]);

  useEffect(() => {
    if (!menu.open) {
      setDownloadSubOpen(false);
      setCropSubOpen(false);
      setPairingSubOpen(false);
      setUpscaleSubOpen(false);
      setCopySubOpen(false);
      setCropHolding(false);
      setDragHoverSubAction(null);
      if (holdTimerRef.current) {
        window.clearTimeout(holdTimerRef.current);
        holdTimerRef.current = null;
      }
      return;
    }
    const handleDown = (e: PointerEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        onClose();
      }
    };
    const handleEscape = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      onClose();
    };
    const handleKey = (e: KeyboardEvent) => {
      if (!menuRef.current) return;
      const buttons = Array.from(
        menuRef.current.querySelectorAll<HTMLButtonElement>(':scope > .menu-item-btn')
      );
      if (buttons.length === 0) return;
      const idx = buttons.indexOf(document.activeElement as HTMLButtonElement);
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        buttons[(idx + 1) % buttons.length].focus();
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        buttons[(idx - 1 + buttons.length) % buttons.length].focus();
      } else if (e.key === 'Home') {
        e.preventDefault();
        buttons[0].focus();
      } else if (e.key === 'End') {
        e.preventDefault();
        buttons[buttons.length - 1].focus();
      }
    };
    window.addEventListener('pointerdown', handleDown);
    window.addEventListener('keydown', handleEscape, true);
    window.addEventListener('keydown', handleKey);
    return () => {
      window.removeEventListener('pointerdown', handleDown);
      window.removeEventListener('keydown', handleEscape, true);
      window.removeEventListener('keydown', handleKey);
    };
  }, [menu.open, onClose]);

  if (!menu.open) return null;

  const isMulti = selectedCount > 1;

  const flipSubLeft = pos.left + 450 > window.innerWidth;
  const submenuPosStyle: React.CSSProperties = {
    position: 'absolute',
    left: flipSubLeft ? 'auto' : '100%',
    right: flipSubLeft ? '100%' : 'auto',
    top: '-4px',
    minWidth: '215px',
  };

  const getNearestLabel = (targetAsset?: MediaAsset) => {
    if (!targetAsset) return '最接近';
    const parts = (targetAsset.dimensions || '').split('x').map(Number);
    if (parts.length === 2 && parts[0] > 0 && parts[1] > 0) {
      return findNearestAspect(parts[0], parts[1]).id;
    }
    const r = targetAsset.numericRatio || 1;
    return findNearestAspect(Math.round(r * 1000), 1000).id;
  };

  const startCropPressDrag = (
    e: React.PointerEvent,
    targetIds: string[],
    openModalFallback?: () => void
  ) => {
    if (e.button !== 0) return;
    e.preventDefault();
    setCropHolding(true);
    setDownloadSubOpen(false);
    const startX = e.clientX;
    const startY = e.clientY;
    const downAt = Date.now();
    let holdOpened = false;

    if (holdTimerRef.current) window.clearTimeout(holdTimerRef.current);
    holdTimerRef.current = window.setTimeout(() => {
      holdOpened = true;
      setCropSubOpen(true);
    }, 180);

    const resolveActionAt = (x: number, y: number): string | null => {
      const els = document.elementsFromPoint(x, y);
      for (const el of els) {
        const hit = (el as HTMLElement).closest?.('[data-crop-sub-action]') as HTMLElement | null;
        if (hit?.dataset.cropSubAction) return hit.dataset.cropSubAction;
      }
      return null;
    };

    const suppressNextClick = () => {
      suppressCropClickRef.current = true;
      window.setTimeout(() => {
        suppressCropClickRef.current = false;
      }, 50);
    };

    const onMove = (ev: PointerEvent) => {
      const dist = Math.hypot(ev.clientX - startX, ev.clientY - startY);
      if (!holdOpened && dist > 6) {
        if (holdTimerRef.current) {
          window.clearTimeout(holdTimerRef.current);
          holdTimerRef.current = null;
        }
        holdOpened = true;
        setCropSubOpen(true);
      }
      setDragHoverSubAction(resolveActionAt(ev.clientX, ev.clientY));
    };

    const cleanup = () => {
      if (holdTimerRef.current) {
        window.clearTimeout(holdTimerRef.current);
        holdTimerRef.current = null;
      }
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onCancel);
      setCropHolding(false);
      setDragHoverSubAction(null);
    };

    const onCancel = () => {
      cleanup();
      setCropSubOpen(false);
    };

    const onUp = (ev: PointerEvent) => {
      cleanup();
      const releaseAction = resolveActionAt(ev.clientX, ev.clientY);
      const elapsed = Date.now() - downAt;
      const dist = Math.hypot(ev.clientX - startX, ev.clientY - startY);

      if (releaseAction) {
        suppressNextClick();
        if (releaseAction === 'auto-nearest') onAutoCropAssets(targetIds);
        else if (releaseAction === 'restore' && targetIds[0]) onRestoreCropAsset(targetIds[0]);
        else if (releaseAction === 'open-modal' && openModalFallback) openModalFallback();
        onClose();
        return;
      }

      if (!holdOpened && elapsed < 220 && dist < 6) {
        suppressNextClick();
        if (openModalFallback) {
          openModalFallback();
          onClose();
        } else {
          setCropSubOpen((v) => !v);
        }
        return;
      }

      suppressNextClick();
      const insideMenu = Boolean(
        menuRef.current &&
          document.elementsFromPoint(ev.clientX, ev.clientY).some((el) => menuRef.current!.contains(el))
      );
      setCropSubOpen(insideMenu);
    };

    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onCancel);
  };

  return (
    <div
      ref={menuRef}
      className="flow-context-menu"
      role="menu"
      aria-label="上下文菜单"
      style={{ left: `${pos.left}px`, top: `${pos.top}px` }}
      onContextMenu={(e) => e.preventDefault()}
    >
      {menu.targetType === 'asset' && asset && (
        <>
          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onFavoriteAsset(asset.id);
              onClose();
            }}
          >
            <MaterialIcon
              name="favorite"
              size={18}
              filled={asset.favorite}
              style={asset.favorite ? { color: '#ff6b8b' } : undefined}
            />
            <span>{asset.favorite ? '取消收藏' : '收藏'}</span>
          </button>

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onReusePrompt(asset);
              onClose();
            }}
          >
            <MaterialIcon name="keyboard_return" size={18} />
            <span>重复使用提示</span>
          </button>

          <hr className="menu-hr" aria-hidden="true" />

          {asset.kind === 'image' && (
            <>
              <button
                type="button"
                role="menuitem"
                className="menu-item-btn"
                onClick={() => {
                  onUpscaleAssets([asset.id]);
                  onClose();
                }}
              >
                <MaterialIcon name="hd" size={18} style={{ color: '#81e6d9' }} />
                <span>SeedVR2 放大</span>
              </button>

              <button
                type="button"
                role="menuitem"
                className="menu-item-btn"
                onClick={() => {
                  onOpenCaptionAsset(asset.id);
                  onClose();
                }}
              >
                <MaterialIcon name="subtitles" size={18} style={{ color: '#a8c7fa' }} />
                <span>AI 打标</span>
              </button>

              <div style={{ position: 'relative' }}>
                <button
                  type="button"
                  role="menuitem"
                  className={`menu-item-btn ${cropHolding ? 'crop-holding' : ''}`}
                  title="点击打开裁切窗口 · 按住展开快捷菜单"
                  aria-haspopup="menu"
                  aria-expanded={cropSubOpen}
                  onPointerDown={(e) =>
                    startCropPressDrag(e, [asset.id], () => onCropAsset(asset.id))
                  }
                  onClick={() => {
                    if (suppressCropClickRef.current) return;
                    onCropAsset(asset.id);
                    onClose();
                  }}
                >
                  <MaterialIcon name="crop" size={18} style={{ color: '#fdd663' }} />
                  <span>裁切图片</span>
                  <span className="menu-item-trailing">▸</span>
                </button>
                {cropSubOpen && (
                  <div className="flow-context-menu" role="menu" style={submenuPosStyle}>
                    <button
                      type="button"
                      role="menuitem"
                      data-crop-sub-action="auto-nearest"
                      className={`menu-item-btn ${
                        dragHoverSubAction === 'auto-nearest' ? 'drag-hover-active' : ''
                      }`}
                      onClick={() => {
                        onAutoCropAssets([asset.id]);
                        onClose();
                      }}
                    >
                      <MaterialIcon name="auto_fix_high" size={16} style={{ color: '#fdd663' }} />
                      <span>自动裁切到最接近比例 ({getNearestLabel(asset)})</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      data-crop-sub-action="open-modal"
                      className={`menu-item-btn ${
                        dragHoverSubAction === 'open-modal' ? 'drag-hover-active' : ''
                      }`}
                      onClick={() => {
                        onCropAsset(asset.id);
                        onClose();
                      }}
                    >
                      <MaterialIcon name="crop_free" size={16} />
                      <span>打开裁切窗口</span>
                    </button>
                    {(asset.originalThumbnailUrl || asset.cropBox) && (
                      <button
                        type="button"
                        role="menuitem"
                        data-crop-sub-action="restore"
                        className={`menu-item-btn ${
                          dragHoverSubAction === 'restore' ? 'drag-hover-active' : ''
                        }`}
                        onClick={() => {
                          onRestoreCropAsset(asset.id);
                          onClose();
                        }}
                      >
                        <MaterialIcon name="restore" size={16} style={{ color: '#a8c7fa' }} />
                        <span>还原原图</span>
                      </button>
                    )}
                  </div>
                )}
              </div>
            </>
          )}

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onAddToPrompt([asset.id]);
              onClose();
            }}
          >
            <MaterialIcon name="add_2" size={18} />
            <span>{isMulti ? `添加到提示 (${selectedCount})` : '添加到提示'}</span>
          </button>

          {onOpenTransferAssets && (
            <button
              type="button"
              role="menuitem"
              className="menu-item-btn"
              onClick={() => {
                onOpenTransferAssets([asset.id]);
                onClose();
              }}
            >
              <MaterialIcon name="drive_file_move" size={18} style={{ color: '#a8c7fa' }} />
              <span>{isMulti ? `加入 / 移动到集合… (${selectedCount})` : '加入 / 移动到集合…'}</span>
            </button>
          )}

          {asset.kind === 'image' && onSendAssetsToPairing && (
            <div
              style={{ position: 'relative' }}
              onMouseEnter={() => {
                setCropSubOpen(false);
                setDownloadSubOpen(false);
                setPairingSubOpen(true);
              }}
              onMouseLeave={() => setPairingSubOpen(false)}
            >
              <button
                type="button"
                role="menuitem"
                className="menu-item-btn"
                aria-haspopup="menu"
                aria-expanded={pairingSubOpen}
                onClick={() => setPairingSubOpen((v) => !v)}
              >
                <MaterialIcon name="compare" size={18} style={{ color: '#34d399' }} />
                <span>发送到图像配对</span>
                <span className="menu-item-trailing">▸</span>
              </button>
              {pairingSubOpen && (
                <div className="flow-context-menu" role="menu" style={submenuPosStyle}>
                  <button
                    type="button"
                    role="menuitem"
                    className="menu-item-btn"
                    onClick={() => {
                      onSendAssetsToPairing([asset.id], 'start');
                      onClose();
                    }}
                  >
                    <span>作为 Start 原图</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="menu-item-btn"
                    onClick={() => {
                      onSendAssetsToPairing([asset.id], 'end');
                      onClose();
                    }}
                  >
                    <span>作为 End 目标图</span>
                  </button>
                </div>
              )}
            </div>
          )}

          <div
            style={{ position: 'relative' }}
            onMouseEnter={() => {
              setCropSubOpen(false);
              setDownloadSubOpen(true);
            }}
            onMouseLeave={() => setDownloadSubOpen(false)}
          >
            <button
              type="button"
              role="menuitem"
              className="menu-item-btn"
              aria-haspopup="menu"
              aria-expanded={downloadSubOpen}
              onClick={() => setDownloadSubOpen((v) => !v)}
            >
              <MaterialIcon name="download" size={18} />
              <span>下载</span>
              <span className="menu-item-trailing">▸</span>
            </button>
            {downloadSubOpen && (
              <div
                className="flow-context-menu"
                role="menu"
                style={{
                  position: 'absolute',
                  left: 'calc(100% + 4px)',
                  top: '-4px',
                  minWidth: '170px',
                }}
              >
                {['PNG (原始)', 'WebP (网页)', 'JPG (高清)'].map((fmt) => (
                  <button
                    key={fmt}
                    type="button"
                    role="menuitem"
                    className="menu-item-btn"
                    onClick={() => {
                      onDownloadAsset(asset, fmt);
                      onClose();
                    }}
                  >
                    <MaterialIcon name="download" size={16} />
                    <span>{fmt}</span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {onOpenMaskDeskAsset && asset.kind === 'image' && !isMulti && (
            <button
              type="button"
              role="menuitem"
              className="menu-item-btn"
              onClick={() => {
                onOpenMaskDeskAsset(asset.id);
                onClose();
              }}
            >
              <MaterialIcon name="blur_on" size={18} style={{ color: '#a8c7fa' }} />
              <span>用遮一下打码</span>
            </button>
          )}

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onDuplicateAsset(asset.id);
              onClose();
            }}
          >
            <MaterialIcon name="content_copy" size={18} />
            <span>复制</span>
          </button>

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onRenameAsset(asset);
              onClose();
            }}
          >
            <MaterialIcon name="edit" size={18} />
            <span>重命名</span>
          </button>

          <hr className="menu-hr" aria-hidden="true" />

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn danger"
            onClick={() => {
              onTrashAssets([asset.id]);
              onClose();
            }}
          >
            <MaterialIcon name="archive" size={18} />
            <span>{isMulti ? `移至归档 (${selectedCount})` : '移至归档'}</span>
          </button>
        </>
      )}

      {(menu.targetType === 'collection' || menu.targetType === 'sidebar-collection') && collection && (
        <>
          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onFavoriteCollection(collection.id);
              onClose();
            }}
          >
            <MaterialIcon
              name="favorite"
              size={18}
              filled={collection.favorite}
              style={collection.favorite ? { color: '#ff6b8b' } : undefined}
            />
            <span>{collection.favorite ? '取消收藏' : '收藏'}</span>
          </button>

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onDownloadCollection(collection);
              onClose();
            }}
          >
            <MaterialIcon name="download" size={18} />
            <span>下载集合</span>
          </button>

          {onDuplicateCollection && (
            <button
              type="button"
              role="menuitem"
              className="menu-item-btn"
              title="原地复制一份相同的集合"
              onClick={() => {
                onDuplicateCollection(collection);
                onClose();
              }}
            >
              <MaterialIcon name="content_copy" size={18} />
              <span>创建副本</span>
            </button>
          )}

          {onOpenMaskDeskCollection && collection.datasetType !== 'annotation' && (
            <button
              type="button"
              role="menuitem"
              className="menu-item-btn"
              onClick={() => {
                onOpenMaskDeskCollection(collection);
                onClose();
              }}
            >
              <MaterialIcon name="blur_on" size={18} style={{ color: '#a8c7fa' }} />
              <span>用遮一下打开集合</span>
            </button>
          )}

          <hr className="menu-hr" aria-hidden="true" />

          {onOpenTransferCollection && (
            <button
              type="button"
              role="menuitem"
              className="menu-item-btn"
              onClick={() => {
                onOpenTransferCollection(collection);
                onClose();
              }}
            >
              <MaterialIcon name="drive_file_move" size={18} style={{ color: '#a8c7fa' }} />
              <span>将图像加入其他集合…</span>
            </button>
          )}

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onOpenDatasetConfig(collection);
              onClose();
            }}
          >
            <MaterialIcon name="tune" size={18} style={{ color: '#a8c7fa' }} />
            <span>数据集配置</span>
          </button>

          {getDatasetTypeMeta(collection.datasetType).isTrainable && (
            <button
              type="button"
              role="menuitem"
              className="menu-item-btn"
              onClick={() => {
                onOpenPushTrain(collection);
                onClose();
              }}
            >
              <MaterialIcon name="rocket_launch" size={18} style={{ color: '#34d399' }} />
              <span>推送训练</span>
            </button>
          )}

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onExportDatasetZip(collection);
              onClose();
            }}
          >
            <MaterialIcon name="archive" size={18} />
            <span>导出数据集 ZIP</span>
          </button>

          {collection.datasetType === 'i2i' && onOpenPairing && (
            <button
              type="button"
              role="menuitem"
              className="menu-item-btn"
              onClick={() => {
                onOpenPairing(collection.id);
                onClose();
              }}
            >
              <MaterialIcon name="compare" size={18} style={{ color: '#34d399' }} />
              <span>进入配对工作台</span>
            </button>
          )}

          {onSendCollectionToPairing && (
            <div
              style={{ position: 'relative' }}
              onMouseEnter={() => setPairingSubOpen(true)}
              onMouseLeave={() => setPairingSubOpen(false)}
            >
              <button
                type="button"
                role="menuitem"
                className="menu-item-btn"
                aria-haspopup="menu"
                aria-expanded={pairingSubOpen}
                onClick={() => setPairingSubOpen((v) => !v)}
              >
                <MaterialIcon name="compare_arrows" size={18} style={{ color: '#a8c7fa' }} />
                <span>发送到图像配对</span>
                <span className="menu-item-trailing">▸</span>
              </button>
              {pairingSubOpen && (
                <div className="flow-context-menu" role="menu" style={submenuPosStyle}>
                  <button
                    type="button"
                    role="menuitem"
                    className="menu-item-btn"
                    onClick={() => {
                      onSendCollectionToPairing(collection.id, 'start');
                      onClose();
                    }}
                  >
                    <span>作为 Start 原图池</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="menu-item-btn"
                    onClick={() => {
                      onSendCollectionToPairing(collection.id, 'end');
                      onClose();
                    }}
                  >
                    <span>作为 End 目标池</span>
                  </button>
                </div>
              )}
            </div>
          )}

          <hr className="menu-hr" aria-hidden="true" />

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onRenameCollection(collection);
              onClose();
            }}
          >
            <MaterialIcon name="edit" size={18} />
            <span>重命名</span>
          </button>

          <hr className="menu-hr" aria-hidden="true" />

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn danger"
            onClick={() => {
              onTrashCollection(collection.id);
              onClose();
            }}
          >
            <MaterialIcon name="archive" size={18} />
            <span>将所有内容移至归档</span>
          </button>
        </>
      )}

      {menu.targetType === 'multi' && (
        <>
          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onCreateCollectionFromSelection();
              onClose();
            }}
          >
            <MaterialIcon name="create_new_folder" size={18} />
            <span>新建集合</span>
          </button>

          {onOpenMaskDeskAssets && (
            <button
              type="button"
              role="menuitem"
              className="menu-item-btn"
              onClick={() => {
                onOpenMaskDeskAssets([]);
                onClose();
              }}
            >
              <MaterialIcon name="blur_on" size={18} style={{ color: '#a8c7fa' }} />
              <span>用遮一下打码</span>
            </button>
          )}

          {canMergeSelectedCollections && onCreateMergedFromSelection && (
            <button
              type="button"
              role="menuitem"
              className="menu-item-btn"
              onClick={() => {
                onCreateMergedFromSelection();
                onClose();
              }}
            >
              <MaterialIcon name="link" size={18} style={{ color: '#a8c7fa' }} />
              <span>动态合并所选集合…</span>
            </button>
          )}

          {onOpenTransferAssets && (
            <button
              type="button"
              role="menuitem"
              className="menu-item-btn"
              onClick={() => {
                onOpenTransferAssets([]);
                onClose();
              }}
            >
              <MaterialIcon name="drive_file_move" size={18} style={{ color: '#a8c7fa' }} />
              <span>加入 / 移动到集合… ({selectedCount})</span>
            </button>
          )}

          {onSendAssetsToPairing && (
            <div
              style={{ position: 'relative' }}
              onMouseEnter={() => {
                setCropSubOpen(false);
                setUpscaleSubOpen(false);
                setPairingSubOpen(true);
              }}
              onMouseLeave={() => setPairingSubOpen(false)}
            >
              <button
                type="button"
                role="menuitem"
                className="menu-item-btn"
                aria-haspopup="menu"
                aria-expanded={pairingSubOpen}
                onClick={() => setPairingSubOpen((v) => !v)}
              >
                <MaterialIcon name="compare" size={18} style={{ color: '#34d399' }} />
                <span>发送到图像配对</span>
                <span className="menu-item-trailing">▸</span>
              </button>
              {pairingSubOpen && (
                <div className="flow-context-menu" role="menu" style={submenuPosStyle}>
                  <button
                    type="button"
                    role="menuitem"
                    className="menu-item-btn"
                    onClick={() => {
                      onSendAssetsToPairing([], 'start');
                      onClose();
                    }}
                  >
                    <span>作为 Start 原图</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="menu-item-btn"
                    onClick={() => {
                      onSendAssetsToPairing([], 'end');
                      onClose();
                    }}
                  >
                    <span>作为 End 目标图</span>
                  </button>
                </div>
              )}
            </div>
          )}

          {pairUpscaleTargets && pairUpscaleTargets.bothIds.length > 0 ? (
            <div
              style={{ position: 'relative' }}
              onMouseEnter={() => {
                setCropSubOpen(false);
                setPairingSubOpen(false);
                setUpscaleSubOpen(true);
              }}
              onMouseLeave={() => setUpscaleSubOpen(false)}
            >
              <button
                type="button"
                role="menuitem"
                className="menu-item-btn"
                aria-haspopup="menu"
                aria-expanded={upscaleSubOpen}
                onClick={() => setUpscaleSubOpen((v) => !v)}
              >
                <MaterialIcon name="hd" size={18} style={{ color: '#81e6d9' }} />
                <span>SeedVR2 批量放大</span>
                <span className="menu-item-trailing">▸</span>
              </button>
              {upscaleSubOpen && (
                <div className="flow-context-menu" role="menu" style={submenuPosStyle}>
                  <button
                    type="button"
                    role="menuitem"
                    className="menu-item-btn"
                    onClick={() => {
                      onUpscaleAssets(pairUpscaleTargets.startIds);
                      onClose();
                    }}
                  >
                    <span>放大 Start 原图 ({pairUpscaleTargets.startIds.length})</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="menu-item-btn"
                    onClick={() => {
                      onUpscaleAssets(pairUpscaleTargets.endIds);
                      onClose();
                    }}
                  >
                    <span>放大 End 目标图 ({pairUpscaleTargets.endIds.length})</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="menu-item-btn"
                    onClick={() => {
                      onUpscaleAssets(pairUpscaleTargets.bothIds);
                      onClose();
                    }}
                  >
                    <span>同时放大 Start 和 End ({pairUpscaleTargets.bothIds.length})</span>
                  </button>
                </div>
              )}
            </div>
          ) : (
            <button
              type="button"
              role="menuitem"
              className="menu-item-btn"
              onClick={() => {
                onUpscaleAssets([]);
                onClose();
              }}
            >
              <MaterialIcon name="hd" size={18} style={{ color: '#81e6d9' }} />
              <span>SeedVR2 批量放大</span>
            </button>
          )}

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onCaptionAssets([]);
              onClose();
            }}
          >
            <MaterialIcon name="subtitles" size={18} style={{ color: '#a8c7fa' }} />
            <span>AI 批量打标</span>
          </button>

          <div style={{ position: 'relative' }}>
            <button
              type="button"
              role="menuitem"
              className={`menu-item-btn ${cropHolding ? 'crop-holding' : ''}`}
              title="点击或按住展开批量裁切菜单"
              aria-haspopup="menu"
              aria-expanded={cropSubOpen}
              onPointerDown={(e) => startCropPressDrag(e, [])}
              onClick={() => {
                if (suppressCropClickRef.current) return;
                setCropSubOpen((v) => !v);
              }}
            >
              <MaterialIcon name="crop" size={18} style={{ color: '#fdd663' }} />
              <span>批量裁切</span>
              <span className="menu-item-trailing">▸</span>
            </button>
            {cropSubOpen && (
              <div className="flow-context-menu" role="menu" style={submenuPosStyle}>
                <button
                  type="button"
                  role="menuitem"
                  data-crop-sub-action="auto-nearest"
                  className={`menu-item-btn ${
                    dragHoverSubAction === 'auto-nearest' ? 'drag-hover-active' : ''
                  }`}
                  onClick={() => {
                    onAutoCropAssets([]);
                    onClose();
                  }}
                >
                  <MaterialIcon name="auto_fix_high" size={16} style={{ color: '#fdd663' }} />
                  <span>自动裁切到最接近比例</span>
                </button>
              </div>
            )}
          </div>

          <hr className="menu-hr" aria-hidden="true" />

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onBatchDownloadSelection();
              onClose();
            }}
          >
            <MaterialIcon name="download" size={18} />
            <span>下载</span>
          </button>

          {i2iCopySelection && onCopyI2iSelection ? (
            <div
              style={{ position: 'relative' }}
              onMouseEnter={() => {
                setCropSubOpen(false);
                setPairingSubOpen(false);
                setUpscaleSubOpen(false);
                setCopySubOpen(true);
              }}
              onMouseLeave={() => setCopySubOpen(false)}
            >
              <button
                type="button"
                role="menuitem"
                className="menu-item-btn"
                aria-haspopup="menu"
                aria-expanded={copySubOpen}
                onClick={() => setCopySubOpen((v) => !v)}
              >
                <MaterialIcon name="content_copy" size={18} />
                <span>复制</span>
                <span className="menu-item-trailing">▸</span>
              </button>
              {copySubOpen && (
                <div className="flow-context-menu" role="menu" style={submenuPosStyle}>
                  <button
                    type="button"
                    role="menuitem"
                    className="menu-item-btn"
                    disabled={i2iCopySelection.startIds.length === 0}
                    onClick={() => {
                      onCopyI2iSelection('start', i2iCopySelection);
                      onClose();
                    }}
                  >
                    <span>复制 Start ({i2iCopySelection.startIds.length})</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="menu-item-btn"
                    disabled={i2iCopySelection.endIds.length === 0}
                    onClick={() => {
                      onCopyI2iSelection('end', i2iCopySelection);
                      onClose();
                    }}
                  >
                    <span>复制 End ({i2iCopySelection.endIds.length})</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="menu-item-btn"
                    disabled={i2iCopySelection.pairs.length === 0}
                    onClick={() => {
                      onCopyI2iSelection('pair', i2iCopySelection);
                      onClose();
                    }}
                  >
                    <span>复制 Pair ({i2iCopySelection.pairs.length})</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="menu-item-btn"
                    disabled={i2iCopySelection.allIds.length === 0}
                    onClick={() => {
                      onCopyI2iSelection('all', i2iCopySelection);
                      onClose();
                    }}
                  >
                    <span>复制所有单张图片 ({i2iCopySelection.allIds.length})</span>
                  </button>
                </div>
              )}
            </div>
          ) : (
            <button
              type="button"
              role="menuitem"
              className="menu-item-btn"
              onClick={() => {
                onBatchDuplicateSelection();
                onClose();
              }}
            >
              <MaterialIcon name="content_copy" size={18} />
              <span>复制</span>
            </button>
          )}

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onClearSelection();
              onClose();
            }}
          >
            <MaterialIcon name="deselect" size={18} />
            <span>取消选择</span>
          </button>

          <hr className="menu-hr" aria-hidden="true" />

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn danger"
            onClick={() => {
              onTrashAssets([]);
              onClose();
            }}
          >
            <MaterialIcon name="archive" size={18} />
            <span>移至归档</span>
          </button>
        </>
      )}

      {menu.targetType === 'archive' && (
        <>
          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onRestoreSelected(resolveArchiveSelection());
              onClose();
            }}
          >
            <MaterialIcon name="unarchive" size={18} style={{ color: '#a8c7fa' }} />
            <span>
              {selectedCount > 1
                ? `恢复选中 (${selectedCount})`
                : '恢复此归档项'}
            </span>
          </button>

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onBatchDownloadSelection();
              onClose();
            }}
          >
            <MaterialIcon name="download" size={18} />
            <span>下载</span>
          </button>

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onClearSelection();
              onClose();
            }}
          >
            <MaterialIcon name="deselect" size={18} />
            <span>取消选择</span>
          </button>

          <hr className="menu-hr" aria-hidden="true" />

          <button
            type="button"
            role="menuitem"
            className="menu-item-btn danger"
            onClick={() => {
              onDeleteSelected(resolveArchiveSelection());
              onClose();
            }}
          >
            <MaterialIcon name="delete" size={18} />
            <span>永久删除</span>
          </button>
        </>
      )}

      {menu.targetType === 'canvas' && (
        <>
          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onCreateCollection();
              onClose();
            }}
          >
            <MaterialIcon name="folder" size={18} />
            <span>新建集合</span>
          </button>
          {onCreateMergedDataset && (
            <button
              type="button"
              role="menuitem"
              className="menu-item-btn"
              onClick={() => {
                onCreateMergedDataset();
                onClose();
              }}
            >
              <MaterialIcon name="link" size={18} style={{ color: '#a8c7fa' }} />
              <span>新建合并数据集</span>
            </button>
          )}
          <button
            type="button"
            role="menuitem"
            className="menu-item-btn"
            onClick={() => {
              onTriggerUpload();
              onClose();
            }}
          >
            <MaterialIcon name="upload" size={18} />
            <span>上传素材</span>
          </button>
        </>
      )}
    </div>
  );
};
