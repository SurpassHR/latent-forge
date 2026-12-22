import { cloneEffects, restoredEffects } from './engine';
import type { MaskEffect, MaskSourceInfo } from './types';

const DB_VERSION = 1;
const IMAGE_STORE = 'images';
const EFFECT_STORE = 'effects';
const WORKSPACE_STORE = 'workspace';
const WORKSPACE_KEY = 'current';
const PERSIST_DEBOUNCE_MS = 180;

export interface PersistedSnapshot {
  order: string[];
  selectedId: string | null;
}

export interface PersistedImageInput {
  id: string;
  key: string;
  name: string;
  path: string;
  file: File;
  source: MaskSourceInfo | null;
  order: number;
  effects?: MaskEffect[];
}

export interface RestoredMaskRecord {
  id: string;
  key: string;
  name: string;
  path: string;
  type: string;
  lastModified: number;
  blob: Blob;
  source: MaskSourceInfo | null;
  order: number;
  effects: MaskEffect[];
}

export interface RestoreResult {
  records: RestoredMaskRecord[];
  selectedId: string | null;
  invalidCount: number;
}

export function maskDeskDbName(workspaceId: string | null): string {
  const raw = String(workspaceId || 'default').trim() || 'default';
  const safe = raw.replace(/[^a-zA-Z0-9._-]/g, '_').slice(0, 96) || 'default';
  return `latent-forge-mask-desk:${safe}`;
}

export function persistenceErrorMessage(error: unknown): string {
  const candidate = error as { name?: string; message?: string; code?: number } | null;
  const name = String(candidate?.name || '');
  const message = String(candidate?.message || '');
  if (/quota/i.test(name) || /quota/i.test(message) || candidate?.code === 22) {
    return '本地保存空间不足，当前仍可正常打码，但刷新后新改动可能丢失。请先导出图片，或清理浏览器存储空间。';
  }
  if (typeof window !== 'undefined' && window.location.protocol === 'file:') {
    return '当前以本地文件方式打开，浏览器可能限制持久化；仍可正常打码，但刷新后可能无法恢复。';
  }
  return '浏览器本地保存不可用（可能是隐私模式或存储权限限制），仍可正常打码，但刷新后数据可能丢失。';
}

function requestResult<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error || new Error('本地读取失败'));
  });
}

function transactionDone(transaction: IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    transaction.oncomplete = () => resolve();
    transaction.onabort = () =>
      reject(transaction.error || new Error('本地保存事务被中止'));
    transaction.onerror = () =>
      reject(transaction.error || new Error('本地保存事务失败'));
  });
}

export class MaskDeskPersistence {
  private dbName: string;
  private db: IDBDatabase | null = null;
  private openPromise: Promise<IDBDatabase> | null = null;
  private writeDisabled = false;
  private warningShown = false;
  private pendingEffects = new Map<string, MaskEffect[]>();
  private pendingSnapshot: PersistedSnapshot | null = null;
  private flushTimer: number | null = null;
  private chain: Promise<void> = Promise.resolve();
  private disposed = false;
  private onError: (error: unknown, force: boolean) => void;

  constructor(
    workspaceId: string | null,
    onError: (error: unknown, force: boolean) => void
  ) {
    this.dbName = maskDeskDbName(workspaceId);
    this.onError = onError;
  }

  private open(): Promise<IDBDatabase> {
    if (this.db) return Promise.resolve(this.db);
    if (this.openPromise) return this.openPromise;
    if (typeof window === 'undefined' || !window.indexedDB) {
      const error = new Error('IndexedDB 不可用');
      error.name = 'IndexedDBUnavailable';
      this.openPromise = Promise.reject(error);
      return this.openPromise;
    }
    const promise = new Promise<IDBDatabase>((resolve, reject) => {
      let request: IDBOpenDBRequest;
      try {
        request = window.indexedDB.open(this.dbName, DB_VERSION);
      } catch (error) {
        reject(error);
        return;
      }
      request.onupgradeneeded = () => {
        const database = request.result;
        if (!database.objectStoreNames.contains(IMAGE_STORE)) {
          database.createObjectStore(IMAGE_STORE, { keyPath: 'id' });
        }
        if (!database.objectStoreNames.contains(EFFECT_STORE)) {
          database.createObjectStore(EFFECT_STORE, { keyPath: 'id' });
        }
        if (!database.objectStoreNames.contains(WORKSPACE_STORE)) {
          database.createObjectStore(WORKSPACE_STORE, { keyPath: 'key' });
        }
      };
      request.onsuccess = () => {
        const database = request.result;
        database.onversionchange = () => {
          database.close();
          if (this.db === database) {
            this.db = null;
            this.openPromise = null;
          }
        };
        this.db = database;
        resolve(database);
      };
      request.onerror = () => {
        reject(request.error || new Error('无法打开本地数据库'));
      };
    });
    this.openPromise = promise;
    return promise;
  }

  private handleError(error: unknown, force = false): void {
    this.writeDisabled = true;
    if (!force && this.warningShown) return;
    this.warningShown = true;
    this.onError(error, force);
  }

  private enqueue(
    task: (database: IDBDatabase) => Promise<void>,
    options: { allowWhenDisabled?: boolean } = {}
  ): Promise<void> {
    const run = async () => {
      if (this.disposed) return;
      if (this.writeDisabled && !options.allowWhenDisabled) return;
      try {
        const database = await this.open();
        await task(database);
      } catch (error) {
        this.handleError(error);
      }
    };
    this.chain = this.chain.then(run, run);
    return this.chain;
  }

  async restore(): Promise<RestoreResult> {
    let database: IDBDatabase;
    try {
      database = await this.open();
    } catch (error) {
      this.handleError(error, true);
      return { records: [], selectedId: null, invalidCount: 0 };
    }

    let imageRecords: Array<Record<string, unknown>>;
    let effectRecords: Array<Record<string, unknown>>;
    let workspace: Record<string, unknown> | undefined;
    try {
      const transaction = database.transaction(
        [IMAGE_STORE, EFFECT_STORE, WORKSPACE_STORE],
        'readonly'
      );
      const imagesRequest = requestResult(
        transaction.objectStore(IMAGE_STORE).getAll() as IDBRequest<
          Array<Record<string, unknown>>
        >
      );
      const effectsRequest = requestResult(
        transaction.objectStore(EFFECT_STORE).getAll() as IDBRequest<
          Array<Record<string, unknown>>
        >
      );
      const workspaceRequest = requestResult(
        transaction.objectStore(WORKSPACE_STORE).get(WORKSPACE_KEY) as IDBRequest<
          Record<string, unknown> | undefined
        >
      );
      const done = transactionDone(transaction);
      [imageRecords, effectRecords, workspace] = await Promise.all([
        imagesRequest,
        effectsRequest,
        workspaceRequest,
        done,
      ]);
    } catch (error) {
      this.handleError(error, true);
      return { records: [], selectedId: null, invalidCount: 0 };
    }

    let invalidCount = 0;
    const imageMap = new Map<string, Record<string, unknown>>();
    for (const record of imageRecords || []) {
      if (
        !record ||
        typeof record.id !== 'string' ||
        !record.id ||
        !(record.blob instanceof Blob) ||
        record.blob.size === 0 ||
        imageMap.has(record.id)
      ) {
        invalidCount += 1;
        continue;
      }
      imageMap.set(record.id, record);
    }

    const effectsMap = new Map<string, MaskEffect[]>();
    for (const record of effectRecords || []) {
      if (!record || typeof record.id !== 'string') continue;
      effectsMap.set(record.id, restoredEffects(record.effects));
    }

    const hasStoredOrder = Boolean(workspace && Array.isArray(workspace.order));
    let orderedIds: string[];
    if (hasStoredOrder) {
      orderedIds = [];
      const seen = new Set<string>();
      for (const id of (workspace?.order as unknown[]) || []) {
        if (typeof id !== 'string' || seen.has(id) || !imageMap.has(id)) {
          if (typeof id === 'string' && !imageMap.has(id)) invalidCount += 1;
          continue;
        }
        seen.add(id);
        orderedIds.push(id);
      }
    } else {
      orderedIds = Array.from(imageMap.values())
        .sort((a, b) => {
          const orderA = Number.isFinite(a.order)
            ? Number(a.order)
            : Number.MAX_SAFE_INTEGER;
          const orderB = Number.isFinite(b.order)
            ? Number(b.order)
            : Number.MAX_SAFE_INTEGER;
          return orderA - orderB;
        })
        .map((record) => String(record.id));
    }

    const orderedSet = new Set(orderedIds);
    const orphanIds = Array.from(imageMap.keys()).filter((id) => !orderedSet.has(id));
    invalidCount += orphanIds.length;

    const records: RestoredMaskRecord[] = [];
    orderedIds.forEach((id, index) => {
      const record = imageMap.get(id);
      if (!record) return;
      const blob = record.blob as Blob;
      const name = String(record.name || 'image');
      const path = String(record.path || name);
      const type = String(record.type || blob.type || 'application/octet-stream');
      const lastModified = Number.isFinite(record.lastModified)
        ? Number(record.lastModified)
        : Date.now();
      const source =
        record.source && typeof record.source === 'object'
          ? ({ ...(record.source as MaskSourceInfo) } as MaskSourceInfo)
          : null;
      records.push({
        id,
        key: String(record.key || `${path}|${blob.size}|${lastModified}`),
        name,
        path,
        type,
        lastModified,
        blob,
        source,
        order: Number.isFinite(record.order) ? Number(record.order) : index,
        effects: effectsMap.get(id) || [],
      });
    });

    const validIds = new Set(records.map((record) => record.id));
    const cleanupImageIds = Array.from(imageMap.keys()).filter(
      (id) => !validIds.has(id)
    );
    const cleanupEffectIds = Array.from(
      new Set(
        (effectRecords || [])
          .map((record) => record?.id)
          .filter(
            (id): id is string => typeof id === 'string' && !validIds.has(id)
          )
      )
    );
    if (cleanupImageIds.length > 0 || cleanupEffectIds.length > 0) {
      try {
        const transaction = database.transaction(
          [IMAGE_STORE, EFFECT_STORE],
          'readwrite'
        );
        const imageStore = transaction.objectStore(IMAGE_STORE);
        const effectStore = transaction.objectStore(EFFECT_STORE);
        cleanupImageIds.forEach((id) => imageStore.delete(id));
        cleanupEffectIds.forEach((id) => effectStore.delete(id));
        await transactionDone(transaction);
      } catch {
        // A failed cleanup must not discard otherwise valid restored images.
      }
    }

    const storedSelected =
      workspace && typeof workspace.selectedId === 'string'
        ? workspace.selectedId
        : null;
    const selectedId =
      storedSelected && validIds.has(storedSelected) ? storedSelected : null;
    return { records, selectedId, invalidCount };
  }

  persistImages(
    items: PersistedImageInput[],
    snapshot: PersistedSnapshot
  ): Promise<void> {
    return this.enqueue(async (database) => {
      const transaction = database.transaction(
        [IMAGE_STORE, EFFECT_STORE, WORKSPACE_STORE],
        'readwrite'
      );
      const imageStore = transaction.objectStore(IMAGE_STORE);
      const effectStore = transaction.objectStore(EFFECT_STORE);
      for (const item of items) {
        imageStore.put({
          id: item.id,
          key: item.key,
          name: item.name,
          path: item.path,
          size: item.file.size,
          type: item.file.type || '',
          lastModified: item.file.lastModified || Date.now(),
          blob: item.file,
          source: item.source ? { ...item.source } : null,
          order: item.order,
        });
        effectStore.put({ id: item.id, effects: cloneEffects(item.effects || []) });
      }
      transaction.objectStore(WORKSPACE_STORE).put({
        key: WORKSPACE_KEY,
        ...snapshot,
      });
      await transactionDone(transaction);
    });
  }

  persistRemoved(id: string, snapshot: PersistedSnapshot): Promise<void> {
    this.pendingEffects.delete(id);
    return this.enqueue(
      async (database) => {
        const transaction = database.transaction(
          [IMAGE_STORE, EFFECT_STORE, WORKSPACE_STORE],
          'readwrite'
        );
        transaction.objectStore(IMAGE_STORE).delete(id);
        transaction.objectStore(EFFECT_STORE).delete(id);
        transaction.objectStore(WORKSPACE_STORE).put({
          key: WORKSPACE_KEY,
          ...snapshot,
        });
        await transactionDone(transaction);
      },
      { allowWhenDisabled: true }
    );
  }

  scheduleEffects(
    effectUpdates: Array<{ id: string; effects: MaskEffect[] }>,
    snapshot?: PersistedSnapshot
  ): void {
    for (const update of effectUpdates) {
      this.pendingEffects.set(update.id, cloneEffects(update.effects));
    }
    if (snapshot) this.pendingSnapshot = snapshot;
    this.scheduleFlush();
  }

  scheduleWorkspace(snapshot: PersistedSnapshot): void {
    this.pendingSnapshot = snapshot;
    this.scheduleFlush();
  }

  private scheduleFlush(): void {
    if (this.flushTimer !== null) window.clearTimeout(this.flushTimer);
    this.flushTimer = window.setTimeout(() => {
      this.flushTimer = null;
      void this.flush();
    }, PERSIST_DEBOUNCE_MS);
  }

  flush(): Promise<void> {
    if (this.flushTimer !== null) {
      window.clearTimeout(this.flushTimer);
      this.flushTimer = null;
    }
    if (this.pendingEffects.size === 0 && !this.pendingSnapshot) {
      return this.chain;
    }
    const effectEntries = Array.from(this.pendingEffects.entries()).map(
      ([id, effects]) => ({ id, effects })
    );
    const snapshot = this.pendingSnapshot;
    this.pendingEffects.clear();
    this.pendingSnapshot = null;
    return this.enqueue(async (database) => {
      const stores = [EFFECT_STORE];
      if (snapshot) stores.push(WORKSPACE_STORE);
      const transaction = database.transaction(stores, 'readwrite');
      const effectStore = transaction.objectStore(EFFECT_STORE);
      for (const entry of effectEntries) {
        effectStore.put({ id: entry.id, effects: entry.effects });
      }
      if (snapshot) {
        transaction.objectStore(WORKSPACE_STORE).put({
          key: WORKSPACE_KEY,
          ...snapshot,
        });
      }
      await transactionDone(transaction);
    });
  }

  clear(): Promise<{ ok: boolean; error?: unknown }> {
    const run = async (): Promise<{ ok: boolean; error?: unknown }> => {
      if (this.flushTimer !== null) {
        window.clearTimeout(this.flushTimer);
        this.flushTimer = null;
      }
      this.pendingEffects.clear();
      this.pendingSnapshot = null;
      try {
        const database = await this.open();
        const transaction = database.transaction(
          [IMAGE_STORE, EFFECT_STORE, WORKSPACE_STORE],
          'readwrite'
        );
        transaction.objectStore(IMAGE_STORE).clear();
        transaction.objectStore(EFFECT_STORE).clear();
        transaction.objectStore(WORKSPACE_STORE).clear();
        await transactionDone(transaction);
        this.writeDisabled = false;
        this.warningShown = false;
        return { ok: true };
      } catch (error) {
        this.writeDisabled = true;
        return { ok: false, error };
      }
    };
    const result = this.chain.then(run, run);
    this.chain = result.then(
      () => undefined,
      () => undefined
    );
    return result;
  }

  dispose(): void {
    this.disposed = true;
    if (this.flushTimer !== null) {
      window.clearTimeout(this.flushTimer);
      this.flushTimer = null;
    }
    if (this.db) {
      this.db.close();
      this.db = null;
    }
  }
}
