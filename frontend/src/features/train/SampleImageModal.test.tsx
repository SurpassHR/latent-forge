import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import type { TrainingQueueJob, TrainingSample } from '../../api/types';
import { SampleImageModal } from './SampleImageModal';

const samples: TrainingSample[] = [
  { name: 'epoch-2.png', path: '/samples/epoch-2.png', epoch: 2 },
  { name: 'epoch-4.png', path: '/samples/epoch-4.png', epoch: 4 },
  { name: 'epoch-6.png', path: '/samples/epoch-6.png', epoch: 6 },
];

const job = {
  id: 'job-1',
  name: 'example_style',
  lora_name: 'example_style_edit',
  samples,
} as TrainingQueueJob;

describe('SampleImageModal', () => {
  it('moves between samples with the arrow keys', async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();
    render(
      <SampleImageModal
        sample={samples[1]}
        job={job}
        url="/api/sample/epoch-4.png"
        onNavigate={onNavigate}
        onClose={() => undefined}
      />,
    );

    expect(screen.getByText('P1 · 2 / 3 · ← → 切换')).toBeInTheDocument();
    await user.keyboard('{ArrowLeft}');
    expect(onNavigate).toHaveBeenLastCalledWith(samples[0]);
    await user.keyboard('{ArrowRight}');
    expect(onNavigate).toHaveBeenLastCalledWith(samples[2]);
  });

  it('supports the previous and next buttons and disables them at the ends', async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();
    const { rerender } = render(
      <SampleImageModal
        sample={samples[0]}
        job={job}
        url="/api/sample/epoch-2.png"
        onNavigate={onNavigate}
        onClose={() => undefined}
      />,
    );

    expect(screen.getByRole('button', { name: '上一张样例图' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: '下一张样例图' }));
    expect(onNavigate).toHaveBeenCalledWith(samples[1]);

    rerender(
      <SampleImageModal
        sample={samples[2]}
        job={job}
        url="/api/sample/epoch-6.png"
        onNavigate={onNavigate}
        onClose={() => undefined}
      />,
    );
    expect(screen.getByRole('button', { name: '下一张样例图' })).toBeDisabled();
  });

  it('does not cross into another prompt row', async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();
    const prompted = [
      { name: 'run_e000001_00_1.png', path: '/p0-e1.png', epoch: 1 },
      { name: 'run_e000002_00_2.png', path: '/p0-e2.png', epoch: 2 },
      { name: 'run_e000001_01_1.png', path: '/p1-e1.png', epoch: 1 },
      { name: 'run_e000002_01_2.png', path: '/p1-e2.png', epoch: 2 },
    ] as TrainingSample[];
    render(
      <SampleImageModal
        sample={prompted[1]}
        job={{
          ...job,
          samples: prompted,
          sample_prompts: ['prompt zero', 'prompt one'],
        }}
        url="/api/sample/p0-e2.png"
        onNavigate={onNavigate}
        onClose={() => undefined}
      />,
    );

    expect(screen.getByText('P1 · 2 / 2 · ← → 切换')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '下一张样例图' })).toBeDisabled();
    await user.keyboard('{ArrowRight}');
    expect(onNavigate).not.toHaveBeenCalled();
    await user.keyboard('{ArrowLeft}');
    expect(onNavigate).toHaveBeenLastCalledWith(prompted[0]);
  });
});
