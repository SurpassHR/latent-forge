# Studio UI 组件库

`frontend/packages/studio-ui` 是 Latent Forge（潜像工坊）的可复用 React UI 层，包名为 `@xmsthc/studio-ui`。
它只负责视觉令牌、基础控件、弹层反馈和工作台布局，不包含数据集 API、路由、Zustand store、
Agent 面板、裁剪画布或工作流图。

## 使用

```tsx
import '@xmsthc/studio-ui/styles.css';
import { StudioProvider, WorkbenchShell } from '@xmsthc/studio-ui';

<StudioProvider storageKey="my-app-ui" labels={{ loading: '正在读取…' }}>
  <WorkbenchShell
    brand={{ name: 'My Studio' }}
    navItems={navItems}
    activeNavId={active}
    onNavigate={setActive}
    commands={commands}
    inspectorTitle="Inspector"
    inspector={<Inspector />}
  >
    <Page><PageHeader title="Workspace" /></Page>
  </WorkbenchShell>
</StudioProvider>
```

只使用视觉语言时可以导入 `@xmsthc/studio-ui/tokens.css`。所有变量使用 `--studio-*` 前缀，
避免与宿主项目的 `--bg`、`--surface` 等变量冲突。

## 兼容性

- React 18.3 和 React 19，ReactDOM 使用同一范围。
- 以 Vite SPA 为主要场景；组件导入不访问 `window`/`document`，SSR 可以安全导入。
- 交互式组件和弹层是客户端组件；Next App Router 中放在 `'use client'` 边界内使用。
- CSS Modules 和 `color-mix()` 是当前目标，不兼容需要旧浏览器的项目。

## 展厅与验证

- `npm run dev:gallery --workspace @xmsthc/studio-ui`：组件展厅。
- `npm run test --workspace @xmsthc/studio-ui`：组件行为、主题、SSR 测试。
- `npm run test:gallery --workspace @xmsthc/studio-ui`：明暗主题、桌面/移动端截图回归。
- `npm run test:pack --workspace @xmsthc/studio-ui`：打包后安装与渲染冒烟。
- `npm run test:react18 --workspace @xmsthc/studio-ui`：React 18.3 打包兼容冒烟。
- `npm run test:ui:full`：串联组件单测、视觉回归、打包冒烟和 React 18 冒烟。
