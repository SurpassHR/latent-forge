"""Source-level regression tests for the integrated Mask Desk (遮一下) page."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_mask_desk_page_wiring_and_controls():
    app = (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
    sidebar = (ROOT / "frontend/src/components/LeftSidebar.tsx").read_text(
        encoding="utf-8"
    )
    header = (ROOT / "frontend/src/components/HeaderBar.tsx").read_text(
        encoding="utf-8"
    )
    menu = (ROOT / "frontend/src/components/ContextMenu.tsx").read_text(
        encoding="utf-8"
    )
    store = (ROOT / "frontend/src/hooks/useFlowStore.ts").read_text(
        encoding="utf-8"
    )
    flow_types = (ROOT / "frontend/src/types/flow.ts").read_text(encoding="utf-8")
    page = (ROOT / "frontend/src/components/mask-desk/MaskDeskPage.tsx").read_text(
        encoding="utf-8"
    )
    controller = (ROOT / "frontend/src/components/mask-desk/controller.ts").read_text(
        encoding="utf-8"
    )
    engine = (ROOT / "frontend/src/components/mask-desk/engine.ts").read_text(
        encoding="utf-8"
    )
    storage = (ROOT / "frontend/src/components/mask-desk/storage.ts").read_text(
        encoding="utf-8"
    )
    mask_types = (ROOT / "frontend/src/components/mask-desk/types.ts").read_text(
        encoding="utf-8"
    )
    styles = (ROOT / "frontend/src/styles/mask-desk.css").read_text(encoding="utf-8")
    main = (ROOT / "frontend/src/main.tsx").read_text(encoding="utf-8")

    # Route + draggable workspace-level sidebar entry
    assert re.search(r"export type ActiveRoute =[\s\S]*?'mask'", flow_types)
    assert re.search(r"export type SidebarNavItemId =[\s\S]*?'mask'", flow_types)
    default_order = re.search(
        r"const DEFAULT_SIDEBAR_ORDER: SidebarNavItemId\[\] = \[([^\]]*)\]", store
    )
    assert default_order and "'mask'" in default_order.group(1)
    sortable = re.search(
        r"const valid: SidebarNavItemId\[\] = \[([^\]]*)\]", store
    )
    assert sortable and "'mask'" in sortable.group(1)

    assert "onOpenMaskDesk" in sidebar
    assert "mask-nav-entry" in sidebar
    assert "遮一下" in sidebar
    # The entry is rendered inside renderSortableBlock like privacy/trash.
    mask_entry_pos = sidebar.find("mask-nav-entry")
    sortable_pos = sidebar.find("sidebarOrder.map((itemId) => renderSortableBlock(itemId))")
    assert mask_entry_pos != -1 and sortable_pos != -1
    assert mask_entry_pos < sortable_pos
    assert "openMaskDesk" in app
    assert "MaskDeskPage" in app
    assert "maskDeskSeed={store.maskDeskSeed}" in app
    assert "onApplyAssetMask" in app and "onCreateMaskedAsset" in app
    asset_editor = (ROOT / "frontend/src/components/AssetEditor.tsx").read_text(encoding="utf-8")
    assert "AssetMaskEditor" in asset_editor
    assert "hasEditableMask" not in asset_editor
    assert "subMode === 'edit' && asset.kind === 'image'" in asset_editor
    assert "onSubModeChange('mask')" not in asset_editor
    mask_editor = (ROOT / "frontend/src/components/AssetMaskEditor.tsx").read_text(encoding="utf-8")
    assert "打码" in mask_editor
    assert "应用打码修改" in mask_editor and "生成打码资产" in mask_editor
    assert "is-compact" in mask_editor
    assert "ResizeObserver" in mask_editor
    flow_styles = (ROOT / "frontend/src/styles/flow.css").read_text(encoding="utf-8")
    assert ".editor-mask-toolbar.is-compact" in flow_styles
    assert "span:not(.mat-symbol)" in flow_styles
    assert ".mask-canvas-frame.editor-mask-frame" in flow_styles
    assert "flex: 1 1 0" in flow_styles
    assert "width: min(100%, 980px)" not in flow_styles
    assert "height: min(58vh, 620px)" not in flow_styles
    assert "loadEmbeddedAsset" in controller
    assert "persistence: false" in mask_editor
    assert "maskData" in mask_editor and "maskBase" in mask_editor
    api_client = (ROOT / "frontend/src/services/apiClient.ts").read_text(encoding="utf-8")
    assert "updateAssetMask" in api_client and "mask-base" in api_client
    assert "maskData" in flow_types and "maskBaseUrl" in flow_types
    assert "export type EditorSubMode = 'view' | 'edit' | 'crop';" in flow_types
    assert "route === 'mask'" in header
    assert "遮一下" in header
    assert "route !== 'mask'" not in header
    assert "mask-nav-entry" in (ROOT / "frontend/src/styles/flow.css").read_text(encoding="utf-8")
    assert "onOpenMaskDeskAsset" in app and "onOpenMaskDeskAsset" in menu
    assert "onOpenMaskDeskCollection" in app and "onOpenMaskDeskCollection" in menu
    assert "onOpenMaskDeskAssets" in app and "onOpenMaskDeskAssets" in menu
    assert "用遮一下打码" in menu
    assert "用遮一下打开集合" in menu

    # Page controls and feature parity
    for label in (
        "添加图片",
        "文件夹",
        "从工作区导入",
        "示例",
        "导回工作区",
        "导出这张",
        "全部打包成 ZIP",
        "撤销",
        "重做",
        "PNG",
        "JPG",
        "图像队列",
        "打码记录",
        "快捷键",
    ):
        assert label in page, label
    assert "setActiveColor" in page and "toggleRandomColorMode" in page
    assert "setBrushSize" in page and "setStrength" in page
    assert "HEART_PALETTE" in page
    assert "setMode" in controller and "mode: 'brush'" in controller
    assert "MODE_KEYS" in controller and "MODE_KEYS" in engine
    assert "b: 'brush'" in engine and "v: 'cursor'" in engine
    assert "g: 'blur'" in engine
    assert "blur: 'G'" in page and "blur: 'G'" in mask_editor
    assert "mask-mode-btn" in page and "mask-mode-btn" in mask_editor
    assert "画笔" in page and "光标" in page and "光标调整" in page
    assert "画笔" in mask_editor and "光标" in mask_editor
    assert "is-cursor-mode" in page and "is-cursor-mode" in mask_editor
    assert "is-cursor-mode" in styles
    assert "mask-mode-switch" in styles and "mask-tool-divider" in styles
    assert "onWheel" in controller and "'wheel'" in controller
    assert "adjustBrushSizeByWheel" in controller
    assert "zoomCanvasAt" in controller
    assert "event.ctrlKey" in controller and "event.metaKey" in controller
    assert "MIN_VIEW_ZOOM" in controller and "MAX_VIEW_ZOOM" in controller
    assert "resetViewport" in controller
    assert "mode: 'pan'" in controller
    assert "event.button === 1" in controller
    assert "spacePressed" in controller
    assert "onWindowKeyUp" in controller
    assert "selectedEffectIds" in controller
    assert "event.ctrlKey || event.metaKey" in controller
    assert "getSelectedEffects" in controller
    assert "applySelectedSize" in controller
    assert "applySelectedStrength" in controller
    assert "removeSelectedEffects" in controller
    assert "mode: 'marquee'" in controller
    assert "MarqueeDrag" in controller
    assert "startMarqueeDrag" in controller
    assert "applyMarqueeSelection" in controller
    assert "effectIntersectsMarquee" in controller
    assert "MARQUEE_THRESHOLD_PX" in controller
    assert "setLineDash([5, 4])" in controller
    assert "空白拖动框选" in page and "空白拖动框选" in mask_editor
    assert "selectedEffectIds.includes(effect.id)" in page
    assert "selectedEffectIds.includes(effect.id)" in mask_editor
    assert "additive: event.ctrlKey || event.metaKey" in page
    assert "additive: event.ctrlKey || event.metaKey" in mask_editor
    assert "拖动画面" in page and "拖动画面" in mask_editor
    assert "Ctrl" in mask_editor and "缩放画布" in mask_editor
    assert "Alt" in page and "Alt" in mask_editor
    assert "滚轮" in page and "滚轮" in mask_editor
    assert "mask-page" in page
    assert "mask-hero" in page
    assert "mask-layout" in page
    assert "mask-card" in page
    assert "app-shell" not in page
    assert "topbar" not in page
    assert "brand-mark" not in page
    assert "editor-primary-pill" in page and "pairing-btn" in page
    assert "MaterialIcon" in page
    assert "FilterSelect" in page
    assert "CascadeMenu" in page
    assert page.count("<CascadeMenu") >= 3
    assert "selectableBranches" in page
    assert "buildCollectionTree" in page
    assert "<select" not in page
    assert "cascade-menu-panel" in controller
    assert "flow-modal-backdrop" in page and "flow-modal-card" in page

    # Local mask engine semantics
    assert "function renderItemCanvas" in engine
    assert "function makeZip" in engine
    assert "function heartPath" in engine
    assert "function renderBrushEffect" in engine
    assert "function getTransformFrame" in engine
    assert "function hitTestTransform" in engine
    assert "export const BAR_WIDTH_MIN = 1" in engine
    assert "export const BRUSH_SIZE_MIN = 10" in engine
    assert "function outputName" in engine and "-masked." in engine
    assert "canvas.toBlob" in engine and "image/jpeg" in engine

    # Persistence is workspace-scoped and clears only through explicit action.
    assert "latent-forge-mask-desk:" in storage
    assert "persistImages" in storage and "persistRemoved" in storage
    assert "clear(): Promise" in storage
    assert "IndexedDB" in storage
    assert "window.confirm" in controller
    assert "cp -p" not in controller

    # Workspace bridge: read-only import, verified export, no source overwrite
    assert "fetchAssetBlob" in controller
    assert "apiClient.uploadAssets" in controller
    assert "createCollection" in controller
    assert "拒绝导回" in controller
    assert "标注数据集" in controller
    assert "合并数据集" in controller
    assert "uniqueLocalCollectionName" in controller
    assert "singleUploads" in controller
    assert "exportRun" in controller
    assert "maskData: cloneEffects(item.effects)" in controller
    assert "exportMaskBase" in controller
    assert "mask-base" in controller
    assert "maskEffects" in controller and "maskEffects?: MaskEffect[]" in mask_types
    assert "demosByName" in controller
    assert "当前图片没有打码记录" in page
    assert "mask-export-empty-hint" in styles
    assert "getExportTargetCollections" in controller
    assert "getImportCollections" in controller

    # Stylesheet is a native Studio page, not the standalone app shell.
    assert "mask-desk.css" in main
    assert ".mask-page {" in styles
    assert "@container maskpage" in styles
    assert ".mask-card {" in styles
    assert ".mask-modal" in styles
    assert ".mask-field .filter-select-trigger" in styles
    assert ".mask-field .cascade-menu-trigger" in styles
    assert ".mask-toast" in styles
    assert ".app-shell" not in styles
    assert ".topbar" not in styles
    assert ".brand-mark" not in styles
    assert ".lf-modal-backdrop" not in styles
    assert ".mask-desk-page" not in styles
