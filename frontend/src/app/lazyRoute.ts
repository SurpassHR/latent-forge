import { lazy, type ComponentType, type LazyExoticComponent } from 'react';

export const CHUNK_RELOAD_STORAGE_PREFIX = 'latent-forge:chunk-reload:';

const CHUNK_ERROR_PATTERNS = [
  /failed to fetch dynamically imported module/i,
  /importing a module script failed/i,
  /error loading dynamically imported module/i,
  /loading (?:css |style )?chunk\b[^\n]*failed/i,
  /chunkloaderror/i,
  /failed to load module script/i,
  /unable to (?:preload|load) (?:css|style)(?: for| chunk)?/i,
];

export type LazyRouteOptions = {
  reload?: () => void;
  storage?: Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> | null;
};

function collectErrorTexts(error: unknown): string[] {
  const texts: string[] = [];
  const queue: unknown[] = [error];
  const seen = new Set<object>();

  while (queue.length > 0) {
    const current = queue.shift();
    if (typeof current === 'string') {
      texts.push(current);
      continue;
    }
    if (!current || typeof current !== 'object' || seen.has(current)) continue;

    seen.add(current);
    const record = current as Record<string, unknown>;
    for (const value of [record.name, record.message, record.cause, record.error, record.reason]) {
      if (typeof value === 'string') texts.push(value);
      else if (value && typeof value === 'object') queue.push(value);
    }
  }

  return texts;
}

export function isChunkLoadError(error: unknown): boolean {
  return collectErrorTexts(error).some((text) => CHUNK_ERROR_PATTERNS.some((pattern) => pattern.test(text)));
}

function failureFingerprint(error: unknown): string {
  const texts = collectErrorTexts(error);
  for (const text of texts) {
    const url = text.match(/https?:\/\/[^\s"'<>()]+/i)?.[0]?.replace(/[.,;:]+$/, '');
    if (url) return `url:${url}`;
    const asset = text.match(/(?:assets|static\/(?:js|css))\/[^\s"'<>()]+/i)?.[0]?.replace(/[.,;:]+$/, '');
    if (asset) return `asset:${asset}`;
  }
  const message = texts.join(' ').replace(/\s+/g, ' ').trim().slice(0, 500);
  return `message:${message || 'unknown-chunk-error'}`;
}

function guardKey(assetKey: string): string {
  return `${CHUNK_RELOAD_STORAGE_PREFIX}${assetKey}`;
}

function resolveStorage(options: LazyRouteOptions): Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> | null {
  if (options.storage !== undefined) return options.storage;
  if (typeof window === 'undefined') return null;
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

function readGuard(storage: Pick<Storage, 'getItem'> | null, key: string): string | null {
  if (!storage) return null;
  try {
    return storage.getItem(key);
  } catch {
    return null;
  }
}

function writeGuard(storage: Pick<Storage, 'setItem'> | null, key: string, value: string): void {
  if (!storage) return;
  try {
    storage.setItem(key, value);
  } catch {
    // Storage may be unavailable in private browsing or embedded contexts.
  }
}

function clearGuard(storage: Pick<Storage, 'removeItem'> | null, key: string): void {
  if (!storage) return;
  try {
    storage.removeItem(key);
  } catch {
    // Ignore storage cleanup failures; the route itself loaded successfully.
  }
}

export async function loadLazyRouteModule<T>(
  assetKey: string,
  loader: () => Promise<T>,
  options: LazyRouteOptions = {},
): Promise<T> {
  try {
    const module = await loader();
    clearGuard(resolveStorage(options), guardKey(assetKey));
    return module;
  } catch (error) {
    if (!isChunkLoadError(error)) throw error;

    const storage = resolveStorage(options);
    const key = guardKey(assetKey);
    const fingerprint = failureFingerprint(error);
    if (readGuard(storage, key) === fingerprint) throw error;

    writeGuard(storage, key, fingerprint);
    if (!storage || readGuard(storage, key) !== fingerprint) throw error;
    const reload = options.reload ?? (() => window.location.reload());
    try {
      reload();
    } catch {
      throw error;
    }
    // Keep Suspense pending while the browser navigates away; the reloaded
    // document either loads the fresh chunk or reaches the guarded error page.
    return new Promise<T>(() => {});
  }
}

export function lazyRoute<T extends ComponentType<any>>(
  assetKey: string,
  loader: () => Promise<{ default: T }>,
  options: LazyRouteOptions = {},
): LazyExoticComponent<T> {
  return lazy(() => loadLazyRouteModule(assetKey, loader, options));
}
