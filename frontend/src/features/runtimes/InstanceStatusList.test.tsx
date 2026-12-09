import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StudioProvider } from '@xmsthc/studio-ui';
import { appLabels } from '../../app/uiLabels';
import { InstanceStatusList } from './InstanceStatusList';

describe('InstanceStatusList', () => {
  it('shows every instance and its own reachability', async () => {
    const probe = vi.fn(async (id: string) => (id === 'modal'
      ? { reachable: true, detail: 'NVIDIA L4' }
      : { reachable: false, detail: '连接超时（5s）' }));
    render(
      <StudioProvider labels={appLabels}>
        <InstanceStatusList
          items={[
            { id: 'modal', name: 'Modal', url: 'https://modal.example',
              href: 'https://modal.example', configured: true },
            { id: 'myhost', name: 'myhost', url: 'http://127.0.0.1:18081',
              href: 'http://127.0.0.1:18081', configured: true },
          ]}
          activeId="modal"
          linkLabel="打开 Fizgig"
          probe={probe}
        />
      </StudioProvider>,
    );

    expect(await screen.findByText('1/2 在线')).toBeInTheDocument();
    expect(screen.getByText('离线')).toBeInTheDocument();
    expect(screen.getByText('NVIDIA L4')).toBeInTheDocument();
    expect(screen.getByText('连接超时（5s）')).toBeInTheDocument();
    expect(screen.getByText('Modal')).toBeInTheDocument();
    expect(screen.getByText('myhost')).toBeInTheDocument();
    const links = screen.getAllByRole('link', { name: /打开 Fizgig/ });
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      'https://modal.example', 'http://127.0.0.1:18081',
    ]);
  });

  it('re-probes all instances from the refresh action', async () => {
    const user = userEvent.setup();
    const probe = vi.fn(async () => ({ reachable: true, detail: 'ready' }));
    render(
      <StudioProvider labels={appLabels}>
        <InstanceStatusList
          items={[
            { id: 'a', name: 'A', url: 'http://a', configured: true },
            { id: 'b', name: 'B', url: 'http://b', configured: true },
          ]}
          activeId="a"
          probe={probe}
        />
      </StudioProvider>,
    );

    await waitFor(() => expect(probe).toHaveBeenCalledTimes(2));
    await user.click(screen.getByRole('button', { name: /检测全部/ }));
    await waitFor(() => expect(probe).toHaveBeenCalledTimes(4));
  });
});
