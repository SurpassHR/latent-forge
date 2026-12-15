import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StudioProvider } from '@xmsthc/studio-ui';
import { describe, expect, it, vi } from 'vitest';
import { appLabels } from '../app/uiLabels';
import { LightboxImage } from './LightboxImage';
import { MediaLightbox } from './MediaPreview';

function renderLightbox(extra: Partial<React.ComponentProps<typeof LightboxImage>> = {}) {
  return render(
    <StudioProvider labels={appLabels}>
      <LightboxImage
        src="/full/portrait.jpg"
        thumb="/thumb/portrait.jpg"
        alt="portrait"
        caption="a caption"
        {...extra}
      />
    </StudioProvider>,
  );
}

describe('LightboxImage', () => {
  it('shows an accessible contained dialog and restores focus after closing', async () => {
    const user = userEvent.setup();
    renderLightbox();
    const trigger = screen.getByRole('button', { name: '查看大图 portrait' });
    trigger.focus();

    await user.click(trigger);
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    const titleId = dialog.getAttribute('aria-labelledby');
    expect(titleId).toBeTruthy();
    expect(document.getElementById(titleId || '')).toHaveTextContent('portrait');

    const image = within(dialog).getByRole('img', { name: 'portrait' });
    expect(image).toHaveAttribute('src', '/full/portrait.jpg');
    expect(image).toHaveAttribute('data-fit', 'contain');
    expect(image).toHaveAttribute('data-copy-src', '/full/portrait.jpg');
    expect(image).toHaveAttribute('loading', 'eager');
    expect(within(dialog).getByText('a caption')).toBeInTheDocument();

    const close = within(dialog).getByRole('button', { name: '关闭' });
    await waitFor(() => expect(close).toHaveFocus());
    await user.click(close);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(trigger).toHaveFocus();
  });

  it('closes from Escape, the close button, and only the backdrop click', async () => {
    const user = userEvent.setup();
    renderLightbox({ caption: undefined });
    const trigger = screen.getByRole('button', { name: '查看大图 portrait' });

    await user.click(trigger);
    let dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('img', { name: 'portrait' }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    await user.click(trigger);
    dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: '关闭' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    await user.click(trigger);
    dialog = await screen.findByRole('dialog');
    const overlay = dialog.parentElement;
    expect(overlay).toHaveAttribute('data-media-lightbox', 'dialog');
    fireEvent.click(overlay as HTMLElement);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('preserves selection mode and empty-caption rendering', async () => {
    const user = userEvent.setup();
    const onClick = vi.fn();
    const { unmount } = renderLightbox({ openOnClick: false, caption: '', onClick });
    const trigger = screen.getByRole('button', { name: '选中 portrait' });
    await user.click(trigger);
    expect(onClick).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    unmount();

    renderLightbox({ caption: '' });
    await user.click(screen.getByRole('button', { name: '查看大图 portrait' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('（空描述）')).toBeInTheDocument();
  });

  it('supports the shared bare preview variant with aria-modal, Escape and backdrop close', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const { rerender } = render(
      <StudioProvider labels={appLabels}>
        <button type="button">opener</button>
        <MediaLightbox
          open
          src="/full/start.png"
          alt="start.png"
          variant="bare"
          closeLabel="关闭预览"
          onClose={onClose}
        />
      </StudioProvider>,
    );
    const dialog = await screen.findByRole('dialog', { name: 'start.png' });
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    expect(within(dialog).getByRole('img', { name: 'start.png' })).toHaveAttribute('data-fit', 'contain');
    const close = within(dialog).getByRole('button', { name: '关闭预览' });
    await waitFor(() => expect(close).toHaveFocus());

    await user.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalledTimes(1);
    fireEvent.click(dialog);
    expect(onClose).toHaveBeenCalledTimes(2);
    fireEvent.click(within(dialog).getByRole('img', { name: 'start.png' }));
    expect(onClose).toHaveBeenCalledTimes(2);
    await user.click(close);
    expect(onClose).toHaveBeenCalledTimes(3);

    rerender(
      <StudioProvider labels={appLabels}>
        <button type="button">opener</button>
        <MediaLightbox open={false} src="/full/start.png" alt="start.png" variant="bare" onClose={onClose} />
      </StudioProvider>,
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });
});
