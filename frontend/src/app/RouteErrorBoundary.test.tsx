import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { StudioProvider } from '@xmsthc/studio-ui';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import { RouteErrorBoundary } from './RouteErrorBoundary';

const chunkError = new TypeError(
  'Failed to fetch dynamically imported module: http://127.0.0.1:8000/assets/CollectPage-B67onUrn.js',
);

function ThrowingRoute({ error }: { error: Error }): ReactNode {
  throw error;
}

function renderErrorRoute(error: Error, onReload?: () => void) {
  const router = createMemoryRouter([
    {
      path: '*',
      element: <ThrowingRoute error={error} />,
      errorElement: <RouteErrorBoundary onReload={onReload} />,
    },
  ], { initialEntries: ['/collect'] });
  return render(<RouterProvider router={router} />);
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('RouteErrorBoundary', () => {
  it('shows a friendly Chinese stale-chunk page instead of the default router error page', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    const onReload = vi.fn();

    renderErrorRoute(chunkError, onReload);

    expect(await screen.findByRole('heading', { name: '页面资源已更新或加载失败' })).toBeInTheDocument();
    expect(screen.getByText(/旧标签页请求的带哈希 chunk 已被新版本替换/)).toBeInTheDocument();
    expect(screen.getByText('资源版本不匹配')).toBeInTheDocument();
    expect(screen.queryByText(/Unexpected Application Error|Hey developer/i)).not.toBeInTheDocument();
    expect(consoleError).toHaveBeenCalledWith('[RouteErrorBoundary] 未捕获的路由错误', chunkError);

    await userEvent.setup().click(screen.getByRole('button', { name: '刷新页面' }));
    expect(onReload).toHaveBeenCalledTimes(1);
  });

  it('shows a generic readable message without treating ordinary errors as chunk failures', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    const onReload = vi.fn();
    const error = new Error('Cannot read properties of undefined');

    renderErrorRoute(error, onReload);

    expect(await screen.findByRole('heading', { name: '页面暂时无法显示' })).toBeInTheDocument();
    expect(screen.getByText(/刷新页面通常可以恢复/)).toBeInTheDocument();
    expect(screen.getByText('页面异常')).toBeInTheDocument();
    expect(screen.queryByText('页面资源已更新或加载失败')).not.toBeInTheDocument();
    expect(consoleError).toHaveBeenCalledWith('[RouteErrorBoundary] 未捕获的路由错误', error);

    await userEvent.setup().click(screen.getByRole('button', { name: '刷新页面' }));
    expect(onReload).toHaveBeenCalledTimes(1);
  });

  it.each(['dark', 'light'] as const)('renders with Studio %s theme tokens and an enabled refresh action', async (theme) => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const router = createMemoryRouter([
      {
        path: '*',
        element: <ThrowingRoute error={chunkError} />,
        errorElement: <RouteErrorBoundary onReload={vi.fn()} />,
      },
    ], { initialEntries: ['/preview/collect'] });

    render(
      <StudioProvider theme={theme}>
        <RouterProvider router={router} />
      </StudioProvider>,
    );

    expect(await screen.findByRole('heading', { name: '页面资源已更新或加载失败' })).toBeInTheDocument();
    expect(document.documentElement.dataset.studioTheme).toBe(theme);
    expect(screen.getByRole('button', { name: '刷新页面' })).toBeEnabled();
  });
});
