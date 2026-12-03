import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom';
import { ApiLayout } from './ApiLayout';
import { DataSourceProvider } from './DataSourceContext';
import { createPreviewDataSource } from '../preview/previewSource';

describe('ApiLayout', () => {
  it('keeps the temporary agent conversation when the page changes', async () => {
    const user = userEvent.setup();
    const source = createPreviewDataSource();
    const client = new QueryClient({ defaultOptions: { queries: { retry: 0 } } });
    render(
      <DataSourceProvider source={source}>
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={['/one']}>
            <Routes>
              <Route element={<ApiLayout />}>
                <Route path="/one" element={(
                  <>
                    <h1>第一页</h1>
                    <Link to="/two">前往第二页</Link>
                  </>
                )} />
                <Route path="/two" element={<h1>第二页</h1>} />
                <Route path="/agent" element={<h1>Agent 对话</h1>} />
              </Route>
            </Routes>
          </MemoryRouter>
        </QueryClientProvider>
      </DataSourceProvider>,
    );

    const launch = await screen.findByRole('button', { name: '打开 Agent 助手' }, { timeout: 5_000 });
    await user.hover(launch);
    const input = await screen.findByLabelText('Agent 指令');
    await user.type(input, '检查这个项目下一步该做什么');
    await user.keyboard('{Control>}{Enter}{/Control}');
    await screen.findByRole('region', { name: 'Agent 输出' }, { timeout: 8_000 });

    await user.click(screen.getByRole('link', { name: '前往第二页' }));
    expect(await screen.findByRole('heading', { name: '第二页' })).toBeInTheDocument();

    const nextLaunch = await screen.findByRole('button', { name: '打开 Agent 助手' });
    await user.hover(nextLaunch);
    expect(await screen.findByRole('region', { name: 'Agent 输出' }, { timeout: 4_000 })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '工作区检查' })).toBeInTheDocument();
  }, 15_000);

  it('mounts the floating composer on the dedicated Agent page', async () => {
    const source = createPreviewDataSource();
    const client = new QueryClient({ defaultOptions: { queries: { retry: 0 } } });
    render(
      <DataSourceProvider source={source}>
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={['/agent']}>
            <Routes>
              <Route element={<ApiLayout />}>
                <Route path="/agent" element={<h1>Agent 对话</h1>} />
              </Route>
            </Routes>
          </MemoryRouter>
        </QueryClientProvider>
      </DataSourceProvider>,
    );

    expect(screen.getByRole('heading', { name: 'Agent 对话' })).toBeInTheDocument();
    expect(await screen.findByRole('textbox', { name: 'Agent 指令' }, { timeout: 5_000 })).toBeEnabled();
  });
});
