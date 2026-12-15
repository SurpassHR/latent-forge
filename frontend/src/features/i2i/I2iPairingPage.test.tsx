import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { StudioProvider } from '@xmsthc/studio-ui';
import { I2iPairingPage } from './I2iPairingPage';
import { DataSourceProvider } from '../../app/DataSourceContext';
import { appLabels } from '../../app/uiLabels';
import { createPreviewDataSource } from '../../preview/previewSource';
import type { DatasetDetail, I2iState } from '../../api/types';

const i2i: I2iState = {
  type: 'i2i',
  trigger: 'pair',
  edit_instruction: '',
  caption_mode: 'long',
  finalized: true,
  sides: {
    start: { total: 1, available: [{ file: 'inbox_start.png', width: 800, height: 1000 }], paired: 1, finalized: 1, captioned: 1 },
    end: { total: 1, available: [{ file: 'inbox_end.png', width: 800, height: 1000 }], paired: 1, finalized: 1, captioned: 1 },
  },
  pairs: [{
    id: '0001',
    start: 'start_a.png',
    end: 'end_a.png',
    start_width: 800,
    start_height: 1000,
    end_width: 800,
    end_height: 1000,
    start_captioned: true,
    end_captioned: true,
  }],
};

const dataset: DatasetDetail = {
  name: 'i2i_demo',
  type: 'i2i',
  built: false,
  has_raw: true,
  trigger: 'pair',
  caption_mode: 'long',
  items: [],
  i2i,
};

function renderPairing() {
  const source = createPreviewDataSource();
  source.getDataset = async (name) => (name === 'i2i_demo' ? dataset : Promise.reject(new Error('missing')));
  render(
    <DataSourceProvider source={source}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}>
        <MemoryRouter initialEntries={['/project/i2i_demo/pairs']}>
          <StudioProvider labels={appLabels}>
            <Routes>
              <Route path="/project/:name/pairs" element={<I2iPairingPage />} />
            </Routes>
          </StudioProvider>
        </MemoryRouter>
      </QueryClientProvider>
    </DataSourceProvider>,
  );
}

describe('I2iPairingPage preview', () => {
  it('uses the shared accessible lightbox for paired images', async () => {
    const user = userEvent.setup();
    renderPairing();

    const pairImage = await screen.findByRole('button', { name: 'start_a.png' });
    expect(pairImage).toHaveAttribute('data-copy-src', '/data/raw/i2i_demo/_i2i/inbox/start/start_a.png');
    pairImage.focus();
    await user.click(pairImage);

    const dialog = await screen.findByRole('dialog', { name: 'start_a.png' });
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    expect(within(dialog).getByRole('img', { name: 'start_a.png' })).toHaveAttribute(
      'src',
      '/data/raw/i2i_demo/_i2i/inbox/start/start_a.png',
    );
    expect(within(dialog).getByRole('button', { name: '关闭预览' })).toHaveFocus();

    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(pairImage).toHaveFocus();

    await user.click(pairImage);
    const reopened = await screen.findByRole('dialog', { name: 'start_a.png' });
    fireEvent.click(reopened);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });
});
