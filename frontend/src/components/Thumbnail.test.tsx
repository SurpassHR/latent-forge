import { createRef } from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StudioProvider } from '@xmsthc/studio-ui';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { appLabels } from '../app/uiLabels';
import { LightboxImage } from './LightboxImage';
import { Thumbnail } from './Thumbnail';

const originalClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  if (originalClipboard) Object.defineProperty(navigator, 'clipboard', originalClipboard);
  else delete (navigator as unknown as { clipboard?: unknown }).clipboard;
});

class FakeClipboardItem {
  readonly types: string[];
  constructor(readonly data: Record<string, Blob>) {
    this.types = Object.keys(data);
  }
}

describe('Thumbnail', () => {
  it('renders the thumb URL while keeping src and copySrc distinct', () => {
    const { rerender } = render(
      <Thumbnail src="/full/photo.jpg" thumb="/thumbs/photo.jpg" copySrc="/original/photo.jpg" alt="sample" data-testid="thumb" />,
    );
    const image = screen.getByTestId('thumb');
    expect(image).toHaveAttribute('src', '/thumbs/photo.jpg');
    expect(image).toHaveAttribute('alt', 'sample');
    expect(image).toHaveAttribute('data-copy-src', '/original/photo.jpg');
    expect(image).toHaveAttribute('loading', 'lazy');
    expect(image).toHaveAttribute('decoding', 'async');

    rerender(<Thumbnail src="/full/photo.jpg" alt="sample" data-testid="thumb" />);
    expect(screen.getByTestId('thumb')).toHaveAttribute('src', '/full/photo.jpg');
    expect(screen.getByTestId('thumb')).toHaveAttribute('data-copy-src', '/full/photo.jpg');
  });

  it('defaults to cover and supports contain with loading overrides', () => {
    const { rerender } = render(<Thumbnail src="/a.jpg" alt="a" data-testid="thumb" />);
    expect(screen.getByTestId('thumb')).toHaveAttribute('data-fit', 'cover');

    rerender(<Thumbnail src="/a.jpg" alt="a" data-testid="thumb" fit="contain" loading="eager" decoding="sync" />);
    const image = screen.getByTestId('thumb');
    expect(image).toHaveAttribute('data-fit', 'contain');
    expect(image).toHaveAttribute('loading', 'eager');
    expect(image).toHaveAttribute('decoding', 'sync');
  });

  it('hides or replaces a failed image without removing sibling overlays', () => {
    const onError = vi.fn();
    const { rerender } = render(
      <div>
        <Thumbnail src="/clip.mp4" thumb="/clip-poster.jpg" copySrc="/clip.mp4" alt="poster" media="video" hideOnError onError={onError} />
        <span>play overlay</span>
      </div>,
    );
    const poster = screen.getByAltText('poster');
    expect(poster).toHaveAttribute('src', '/clip-poster.jpg');
    expect(poster).toHaveAttribute('data-media', 'video');
    expect(poster).toHaveAttribute('data-copy-src', '/clip-poster.jpg');

    fireEvent.error(poster);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(screen.queryByAltText('poster')).not.toBeInTheDocument();
    expect(screen.getByText('play overlay')).toBeInTheDocument();

    rerender(<Thumbnail src="/refreshed-poster.jpg" alt="poster" fallback={<span>unavailable</span>} />);
    expect(screen.getByAltText('poster')).toHaveAttribute('src', '/refreshed-poster.jpg');
    fireEvent.error(screen.getByAltText('poster'));
    expect(screen.getByText('unavailable')).toBeInTheDocument();
  });

  it('forwards refs, events, context-menu data and interactive image attributes', async () => {
    const user = userEvent.setup();
    const ref = createRef<HTMLImageElement>();
    const onClick = vi.fn();
    const onContextMenu = vi.fn();
    const onKeyDown = vi.fn();
    render(
      <Thumbnail
        ref={ref}
        src="/photo.jpg"
        copySrc="/original/photo.jpg"
        alt="interactive"
        role="button"
        tabIndex={0}
        draggable
        title="open photo"
        data-testid="interactive-thumb"
        onClick={onClick}
        onContextMenu={onContextMenu}
        onKeyDown={onKeyDown}
      />,
    );
    const image = screen.getByTestId('interactive-thumb');
    expect(ref.current).toBe(image);
    expect(image).toHaveAttribute('role', 'button');
    expect(image).toHaveAttribute('tabindex', '0');
    expect(image).toHaveAttribute('draggable', 'true');
    expect(image).toHaveAttribute('title', 'open photo');

    await user.click(image);
    fireEvent.contextMenu(image, { clientX: 18, clientY: 24 });
    fireEvent.keyDown(image, { key: 'Enter' });
    expect(onClick).toHaveBeenCalledTimes(1);
    expect(onContextMenu).toHaveBeenCalledTimes(1);
    expect(onContextMenu.mock.calls[0][0]).toMatchObject({ clientX: 18, clientY: 24 });
    expect(onKeyDown).toHaveBeenCalledTimes(1);
  });

  it('right-click opens copy without activating the parent button and writes the full PNG image', async () => {
    const user = userEvent.setup();
    const write = vi.fn(async (_items: unknown[]) => undefined);
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { write } });
    vi.stubGlobal('ClipboardItem', FakeClipboardItem);
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      blob: async () => new Blob(['png'], { type: 'image/png' }),
    }));
    vi.stubGlobal('fetch', fetchMock);
    const parentClick = vi.fn();
    const imageClick = vi.fn();
    render(
      <StudioProvider labels={appLabels}>
        <button type="button" onClick={parentClick}>
          <Thumbnail
            src="/full/photo.jpg"
            thumb="/thumbs/photo-360.jpg"
            copySrc="/original/photo.jpg"
            alt="copy source"
            onClick={imageClick}
          />
        </button>
      </StudioProvider>,
    );
    const image = screen.getByRole('img', { name: 'copy source' });

    fireEvent.contextMenu(image, { clientX: 14, clientY: 22 });
    fireEvent.click(image, { button: 2 });
    expect(parentClick).not.toHaveBeenCalled();
    expect(imageClick).not.toHaveBeenCalled();
    expect(await screen.findByRole('menu')).toBeInTheDocument();

    await user.click(screen.getByRole('menuitem', { name: '复制图片' }));

    await waitFor(() => expect(write).toHaveBeenCalledTimes(1));
    expect(fetchMock).toHaveBeenCalledWith('/original/photo.jpg', { credentials: 'same-origin' });
    const item = write.mock.calls[0][0][0] as unknown as FakeClipboardItem;
    expect(item.data['image/png'].type).toBe('image/png');
    expect(await screen.findByText('已复制图片')).toBeInTheDocument();
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(parentClick).not.toHaveBeenCalled();
    expect(imageClick).not.toHaveBeenCalled();
  });

  it('shows a readable toast when clipboard image writing is unavailable', async () => {
    const user = userEvent.setup();
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { write: vi.fn() } });
    vi.stubGlobal('ClipboardItem', undefined);
    render(
      <StudioProvider labels={appLabels}>
        <Thumbnail src="/full/photo.jpg" alt="unavailable" />
      </StudioProvider>,
    );
    fireEvent.contextMenu(screen.getByRole('img', { name: 'unavailable' }));
    await user.click(screen.getByRole('menuitem', { name: '复制图片' }));
    expect(await screen.findByText('当前浏览器不支持写入剪贴板图片')).toBeInTheDocument();
  });

  it('opens and closes the shared LightboxImage preview', async () => {
    const user = userEvent.setup();
    render(
      <StudioProvider labels={appLabels}>
        <LightboxImage src="/full/photo.jpg" thumb="/thumb/photo.jpg" alt="preview photo" caption="caption text" />
      </StudioProvider>,
    );
    const trigger = screen.getByRole('button', { name: '查看大图 preview photo' });
    expect(within(trigger).getByRole('img', { name: 'preview photo' })).toHaveAttribute('src', '/thumb/photo.jpg');

    await user.click(trigger);
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('img', { name: 'preview photo' })).toHaveAttribute('src', '/full/photo.jpg');
    expect(within(dialog).getByText('caption text')).toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: '关闭' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });
});
