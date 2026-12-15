import { describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { StudioProvider } from '@xmsthc/studio-ui';
import { TrainingQueuePage } from './TrainingQueuePage';
import { DataSourceProvider } from '../../app/DataSourceContext';
import { PreviewProvider } from '../../app/PreviewContext';
import { appLabels } from '../../app/uiLabels';
import { createPreviewDataSource } from '../../preview/previewSource';
import { formatTrainingDate } from '../../lib/training';
import type { TrainingQueueJob } from '../../api/types';

function renderQueue(source: ReturnType<typeof createPreviewDataSource>, name = 'example_dataset') {
  render(
    <DataSourceProvider source={source}>
      <QueryClientProvider client={new QueryClient({
        defaultOptions: { queries: { retry: 0, refetchInterval: false, refetchOnWindowFocus: false } },
      })}>
        <PreviewProvider value>
          <MemoryRouter initialEntries={[`/preview/train/${name}`]}>
            <StudioProvider labels={appLabels}>
              <Routes>
                <Route path="/preview/train/:name" element={<TrainingQueuePage />} />
              </Routes>
            </StudioProvider>
          </MemoryRouter>
        </PreviewProvider>
      </QueryClientProvider>
    </DataSourceProvider>,
  );
}

describe('TrainingQueuePage job presentation', () => {
  it('uses the same status, strategy, tone, date and file size in the queue card and detail modal', async () => {
    const created = Date.UTC(2026, 11, 15, 14, 30, 45) / 1000;
    const job: TrainingQueueJob = {
      id: 'tq_example',
      name: 'example_dataset',
      strategy: 'test',
      status: 'waiting_approval',
      family: 'krea2',
      target_lora: 'example_lora',
      lora_name: 'example_lora_test',
      epochs: 2,
      megapixels: '0.25',
      formal_epochs: 12,
      formal_megapixels: '1.0',
      preset: 'Krea 2 · 1024',
      sample_prompt: 'example prompt',
      force: false,
      created,
      started: created + 60,
      ended: created + 120,
      progress: { epoch: 2, total_epochs: 2, percent: 100 },
      run: {
        state: 'completed',
        lora: 'example_lora_test',
        started_at: created + 60,
        training_at: created + 70,
        ended_at: created + 120,
      },
      artifacts: [{
        name: 'example_lora_test_r16_e2.safetensors',
        path: '/out/example_lora_test_r16_e2.safetensors',
        size: 1_572_864,
        url: '#example-artifact',
      }],
      samples: [],
    };
    const source = createPreviewDataSource();
    source.getTrainingQueue = vi.fn(async () => ({
      jobs: [job],
      counts: { waiting_approval: 1 },
      active: null,
    }));
    const date = formatTrainingDate(created, { seconds: true });

    renderQueue(source);

    const card = await screen.findByRole('article', {
      name: '查看 example_dataset 训练任务详情',
    });
    const cardStatus = within(card).getByText('测试完成 · 待确认');
    expect(within(card).getByText('测试训练')).toBeInTheDocument();
    expect(within(card).getByText(date)).toBeInTheDocument();
    expect(within(card).getByText('2 MB')).toBeInTheDocument();

    await userEvent.setup().click(within(card).getByRole('button', { name: '详情' }));

    const dialog = await screen.findByRole('dialog');
    const detailStatuses = within(dialog).getAllByText('测试完成 · 待确认');
    expect(detailStatuses).toHaveLength(2);
    const detailStatus = detailStatuses.find((node) => node.className.includes('badge'));
    expect(within(dialog).getByText('测试训练 · krea2')).toBeInTheDocument();
    expect(within(dialog).getByText(date)).toBeInTheDocument();
    expect(within(dialog).getByText('2 MB')).toBeInTheDocument();
    expect(detailStatus?.className).toBe(cardStatus.className);
    expect(cardStatus.className).toMatch(/badgeWarn/);
  });
});
