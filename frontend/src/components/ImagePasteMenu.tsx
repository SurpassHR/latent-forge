import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
} from 'react';
import { useToast } from '@xmsthc/studio-ui';
import {
  CLIPBOARD_NO_IMAGE_MESSAGE,
  NO_SUPPORTED_IMAGE_MESSAGE,
  canReadClipboard,
  clipboardDataFiles,
  clipboardUserMessage,
  fileBatchSignature,
  filterSupportedImages,
  hasOpenModal,
  isBlankPasteTarget,
  isEditableElement,
  readClipboardFiles,
} from '../lib/clipboard';
import { ThumbnailContextMenu } from './ThumbnailContextMenu';

const PASTE_BATCH_WINDOW_MS = 1_000;

export interface UseImagePasteMenuOptions {
  /** Menu copy, e.g. 粘贴图片 / 粘贴到 START. */
  label: string;
  onFiles: (files: File[]) => void | Promise<void>;
  disabled?: boolean;
  busy?: boolean;
  onOpen?: (event: ReactMouseEvent<HTMLElement>) => void;
}

/**
 * Shared blank-area paste controller: validates real blank targets, owns the
 * portal menu, reads clipboard image files, filters formats and deduplicates
 * menu-paste vs native paste-event batches.
 */
export function useImagePasteMenu({
  label,
  onFiles,
  disabled = false,
  busy = false,
  onOpen,
}: UseImagePasteMenuOptions) {
  const { pushToast } = useToast();
  const [position, setPosition] = useState<{ x: number; y: number } | null>(null);
  const accepting = useRef(false);
  const lastBatch = useRef<{ signature: string; at: number } | null>(null);

  const acceptPasteFiles = useCallback(async (
    rawFiles: File[],
    source: 'menu' | 'event' = 'event',
  ): Promise<boolean> => {
    if (disabled || busy || accepting.current) return false;
    const files = filterSupportedImages(rawFiles);
    if (!files.length) {
      pushToast({
        message: rawFiles.length ? NO_SUPPORTED_IMAGE_MESSAGE : CLIPBOARD_NO_IMAGE_MESSAGE,
        tone: rawFiles.length ? 'danger' : 'default',
      });
      return false;
    }
    const signature = fileBatchSignature(files);
    const now = Date.now();
    if (
      source === 'event'
      && lastBatch.current
      && lastBatch.current.signature === signature
      && now - lastBatch.current.at < PASTE_BATCH_WINDOW_MS
    ) {
      return false;
    }
    lastBatch.current = { signature, at: now };
    accepting.current = true;
    try {
      await onFiles(files);
      return true;
    } finally {
      accepting.current = false;
    }
  }, [busy, disabled, onFiles, pushToast]);

  const pasteFromClipboard = useCallback(async () => {
    if (disabled || busy) return false;
    if (!canReadClipboard()) {
      pushToast({ message: '当前浏览器不支持读取剪贴板图片', tone: 'danger' });
      return false;
    }
    try {
      const rawFiles = await readClipboardFiles();
      if (!rawFiles.length) {
        pushToast({ message: CLIPBOARD_NO_IMAGE_MESSAGE });
        return false;
      }
      return await acceptPasteFiles(rawFiles, 'menu');
    } catch (error) {
      pushToast({ message: clipboardUserMessage(error, 'paste'), tone: 'danger' });
      return false;
    }
  }, [acceptPasteFiles, busy, disabled, pushToast]);

  const openPasteMenu = useCallback((event: ReactMouseEvent<HTMLElement>) => {
    if (disabled || busy) return false;
    if (!isBlankPasteTarget(event.target, event.currentTarget)) return false;
    event.preventDefault();
    onOpen?.(event);
    setPosition({ x: event.clientX, y: event.clientY });
    return true;
  }, [busy, disabled, onOpen]);

  const clipboardAvailable = canReadClipboard();
  const menu = (
    <ThumbnailContextMenu
      open={Boolean(position)}
      x={position?.x ?? 0}
      y={position?.y ?? 0}
      label={label}
      items={[{
        id: 'paste-image',
        label,
        disabled: !clipboardAvailable || busy,
        title: clipboardAvailable ? undefined : '当前浏览器不支持读取剪贴板',
        onSelect: () => void pasteFromClipboard(),
      }]}
      onClose={() => setPosition(null)}
    />
  );

  return {
    openPasteMenu,
    pasteFromClipboard,
    acceptPasteFiles,
    closePasteMenu: () => setPosition(null),
    menu,
  };
}

/**
 * Global Ctrl/Cmd+V bridge. Native paste events carry clipboardData in real
 * browsers; editables and open modals are never intercepted.
 */
export function useClipboardPasteListener<T>({
  enabled,
  resolveTarget,
  onPaste,
}: {
  enabled: boolean;
  resolveTarget: (event: ClipboardEvent) => T | null | undefined;
  onPaste: (files: File[], target: T) => void | Promise<unknown>;
}) {
  useEffect(() => {
    if (!enabled) return;
    const onPasteEvent = (event: ClipboardEvent) => {
      if (
        isEditableElement(event.target)
        || isEditableElement(document.activeElement)
        || hasOpenModal()
      ) return;
      const target = resolveTarget(event);
      if (target === null || target === undefined) return;
      const rawFiles = clipboardDataFiles(event.clipboardData);
      if (!rawFiles.length) return;
      event.preventDefault();
      void onPaste(rawFiles, target);
    };
    window.addEventListener('paste', onPasteEvent);
    return () => window.removeEventListener('paste', onPasteEvent);
  }, [enabled, onPaste, resolveTarget]);
}
