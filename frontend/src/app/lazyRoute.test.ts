import { createElement, Suspense } from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  CHUNK_RELOAD_STORAGE_PREFIX,
  isChunkLoadError,
  lazyRoute,
  loadLazyRouteModule,
} from './lazyRoute';
import routerSource from './router.tsx?raw';

const guardKey = (assetKey: string) => `${CHUNK_RELOAD_STORAGE_PREFIX}${assetKey}`;
const flushMicrotasks = async () => {
  await Promise.resolve();
  await Promise.resolve();
};

afterEach(() => {
  cleanup();
  window.sessionStorage.clear();
  vi.restoreAllMocks();
});

describe('isChunkLoadError', () => {
  it.each([
    'Failed to fetch dynamically imported module: http://127.0.0.1:8000/assets/CollectPage-B67onUrn.js',
    'Importing a module script failed.',
    'error loading dynamically imported module: http://127.0.0.1:8000/assets/CollectPage.js',
    'Loading chunk 42 failed.',
    'Loading CSS chunk 42 failed.',
    'Failed to load module script: Expected a JavaScript module script',
    'Unable to preload CSS for /assets/CollectPage-B_dQmBGa.css',
  ])('recognizes browser chunk error: %s', (message) => {
    expect(isChunkLoadError(new TypeError(message))).toBe(true);
  });

  it('recognizes ChunkLoadError and nested causes', () => {
    const named = new Error('cannot load route');
    named.name = 'ChunkLoadError';
    expect(isChunkLoadError(named)).toBe(true);

    const wrapped = new Error('route failed', {
      cause: new TypeError('Failed to fetch dynamically imported module: http://127.0.0.1:8000/assets/CollectPage.js'),
    });
    expect(isChunkLoadError(wrapped)).toBe(true);
  });

  it('does not classify ordinary runtime or API errors as chunk failures', () => {
    expect(isChunkLoadError(new Error('Cannot read properties of undefined'))).toBe(false);
    expect(isChunkLoadError(new TypeError('Failed to fetch'))).toBe(false);
    expect(isChunkLoadError(null)).toBe(false);
  });
});

describe('lazyRoute', () => {
  it('reloads once on the first stale chunk failure and waits for navigation', async () => {
    const reload = vi.fn();
    const error = new TypeError(
      'Failed to fetch dynamically imported module: http://127.0.0.1:8000/assets/CollectPage-B67onUrn.js',
    );
    let settled = false;

    const attempt = loadLazyRouteModule('CollectPage', () => Promise.reject(error), { reload });
    attempt.finally(() => { settled = true; }).catch(() => {});
    await flushMicrotasks();

    expect(reload).toHaveBeenCalledTimes(1);
    expect(window.sessionStorage.getItem(guardKey('CollectPage'))).toContain('CollectPage-B67onUrn.js');
    expect(settled).toBe(false);
  });

  it('does not reload again for the same failed asset and surfaces the error', async () => {
    const reload = vi.fn();
    const error = new TypeError(
      'Failed to fetch dynamically imported module: http://127.0.0.1:8000/assets/CollectPage-B67onUrn.js',
    );
    const fail = () => Promise.reject(error);

    void loadLazyRouteModule('CollectPage', fail, { reload });
    await flushMicrotasks();
    await expect(loadLazyRouteModule('CollectPage', fail, { reload })).rejects.toBe(error);

    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('keeps guards independent for different lazy route assets', async () => {
    const reload = vi.fn();
    const collectError = new TypeError(
      'Failed to fetch dynamically imported module: http://127.0.0.1:8000/assets/CollectPage-B67onUrn.js',
    );
    const libraryError = new TypeError(
      'Failed to fetch dynamically imported module: http://127.0.0.1:8000/assets/LibraryPage-oldHash.js',
    );

    void loadLazyRouteModule('CollectPage', () => Promise.reject(collectError), { reload });
    await flushMicrotasks();
    void loadLazyRouteModule('LibraryPage', () => Promise.reject(libraryError), { reload });
    await flushMicrotasks();

    expect(reload).toHaveBeenCalledTimes(2);
    expect(window.sessionStorage.getItem(guardKey('CollectPage'))).toContain('CollectPage-B67onUrn.js');
    expect(window.sessionStorage.getItem(guardKey('LibraryPage'))).toContain('LibraryPage-oldHash.js');
  });

  it('does not reload or persist a guard for non-chunk errors', async () => {
    const reload = vi.fn();
    const error = new Error('Cannot read properties of undefined');

    await expect(
      loadLazyRouteModule('CuratePage', () => Promise.reject(error), { reload }),
    ).rejects.toBe(error);

    expect(reload).not.toHaveBeenCalled();
    expect(window.sessionStorage.getItem(guardKey('CuratePage'))).toBeNull();
  });

  it('surfaces the error instead of reloading when the guard cannot be persisted', async () => {
    const reload = vi.fn();
    const error = new TypeError(
      'Failed to fetch dynamically imported module: http://127.0.0.1:8000/assets/AgentPage-oldHash.js',
    );

    await expect(
      loadLazyRouteModule('AgentPage', () => Promise.reject(error), { reload, storage: null }),
    ).rejects.toBe(error);

    expect(reload).not.toHaveBeenCalled();
  });

  it('loads a normal import without reloading', async () => {
    const reload = vi.fn();
    const module = { default: createElement('h1', null, '已加载') };

    await expect(
      loadLazyRouteModule('LibraryPage', async () => module, { reload }),
    ).resolves.toBe(module);

    expect(reload).not.toHaveBeenCalled();
    expect(window.sessionStorage.getItem(guardKey('LibraryPage'))).toBeNull();
  });

  it('clears the guard after a successful retry so the next build can recover once', async () => {
    const reload = vi.fn();
    const oldError = new TypeError(
      'Failed to fetch dynamically imported module: http://127.0.0.1:8000/assets/CollectPage-B67onUrn.js',
    );
    const newError = new TypeError(
      'Failed to fetch dynamically imported module: http://127.0.0.1:8000/assets/CollectPage-CV-9RMWu.js',
    );

    void loadLazyRouteModule('CollectPage', () => Promise.reject(oldError), { reload });
    await flushMicrotasks();
    expect(window.sessionStorage.getItem(guardKey('CollectPage'))).toContain('B67onUrn');

    await expect(loadLazyRouteModule('CollectPage', async () => ({ default: 'ok' }), { reload })).resolves.toEqual({ default: 'ok' });
    expect(window.sessionStorage.getItem(guardKey('CollectPage'))).toBeNull();

    void loadLazyRouteModule('CollectPage', () => Promise.reject(newError), { reload });
    await flushMicrotasks();
    expect(reload).toHaveBeenCalledTimes(2);
    expect(window.sessionStorage.getItem(guardKey('CollectPage'))).toContain('CV-9RMWu');

    await expect(loadLazyRouteModule('CollectPage', () => Promise.reject(newError), { reload })).rejects.toBe(newError);
    expect(reload).toHaveBeenCalledTimes(2);
  });

  it('creates a lazy React component with the same normal loading behavior', async () => {
    const reload = vi.fn();
    const LazyPage = lazyRoute('RenderedPage', async () => ({
      default: () => createElement('h1', null, '懒加载页面'),
    }), { reload });

    render(createElement(Suspense, { fallback: createElement('p', null, '加载中') }, createElement(LazyPage)));

    expect(await screen.findByRole('heading', { name: '懒加载页面' })).toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
  });
});

describe('router lazy route wiring', () => {
  it('routes every ordinary and preview lazy page through lazyRoute', () => {
    expect(routerSource).not.toMatch(/\blazy\s*\(/);
    expect(routerSource.match(/import\(/g) ?? []).toHaveLength(15);
    expect(routerSource.match(/=\s*lazyRoute\(/g) ?? []).toHaveLength(15);
    expect(routerSource).toContain("path: '/preview'");
  });

  it('assigns the friendly error element to both root and preview routes', () => {
    expect(routerSource.match(/errorElement:\s*<RouteErrorBoundary\s*\/>/g) ?? []).toHaveLength(2);
    expect(routerSource).toContain('createHashRouter([');
  });
});
