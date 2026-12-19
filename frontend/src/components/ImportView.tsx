import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { apiClient } from '../services/apiClient';
import type {
  ImportExecutePayload,
  ImportFolderCandidate,
  ImportScanResult,
} from '../types/flow';
import { MaterialIcon } from './MaterialIcon';

interface ImportViewProps {
  onExecuteImport: (payload: ImportExecutePayload) => Promise<{
    collectionsCreated: number;
    assetsImported: number;
    trainingJobsImported: number;
    serversImported: number;
    message: string;
  }>;
  onToast: (msg: string) => void;
}

type ImportTab = 'all' | 'raw' | 'dataset' | 'training' | 'servers' | 'custom';

export const ImportView: React.FC<ImportViewProps> = ({ onExecuteImport, onToast }) => {
  const [scan, setScan] = useState<ImportScanResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [importing, setImporting] = useState(false);
  const [tab, setTab] = useState<ImportTab>('all');
  const [search, setSearch] = useState('');

  const [selectedFolderIds, setSelectedFolderIds] = useState<Set<string>>(new Set());
  const [targetNames, setTargetNames] = useState<Record<string, string>>({});
  const [selectedJobIds, setSelectedJobIds] = useState<Set<string>>(new Set());
  const [selectedServerIds, setSelectedServerIds] = useState<Set<string>>(new Set());
  const [customPath, setCustomPath] = useState('');
  const [customName, setCustomName] = useState('');

  const loadScan = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiClient.scanImportSources();
      setScan(res);
    } catch (err) {
      onToast(`扫描可导入目录失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  }, [onToast]);

  useEffect(() => {
    loadScan();
  }, [loadScan]);

  const visibleFolders = useMemo(() => {
    if (!scan) return [];
    const q = search.trim().toLowerCase();
    return scan.folders.filter((f) => {
      if (tab === 'raw' && f.kind !== 'raw') return false;
      if (tab === 'dataset' && f.kind !== 'dataset') return false;
      if (tab === 'training' || tab === 'servers' || tab === 'custom') return false;
      if (q && !f.name.toLowerCase().includes(q) && !f.triggerWord.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [scan, tab, search]);

  const visibleJobs = useMemo(() => {
    if (!scan) return [];
    if (tab !== 'all' && tab !== 'training') return [];
    const q = search.trim().toLowerCase();
    return scan.trainingJobs.filter(
      (j) =>
        !q ||
        j.loraName.toLowerCase().includes(q) ||
        j.datasetName.toLowerCase().includes(q) ||
        j.id.toLowerCase().includes(q)
    );
  }, [scan, tab, search]);

  const visibleServers = useMemo(() => {
    if (!scan) return [];
    if (tab !== 'all' && tab !== 'servers') return [];
    const q = search.trim().toLowerCase();
    return scan.servers.filter(
      (s) =>
        !q ||
        s.name.toLowerCase().includes(q) ||
        s.url.toLowerCase().includes(q) ||
        s.kind.toLowerCase().includes(q)
    );
  }, [scan, tab, search]);

  const totalSelected =
    selectedFolderIds.size +
    selectedJobIds.size +
    selectedServerIds.size +
    (customPath.trim() ? 1 : 0);

  const toggleFolder = (folder: ImportFolderCandidate) => {
    setSelectedFolderIds((prev) => {
      const next = new Set(prev);
      if (next.has(folder.id)) next.delete(folder.id);
      else next.add(folder.id);
      return next;
    });
  };

  const toggleJob = (id: string) => {
    setSelectedJobIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleServer = (id: string) => {
    setSelectedServerIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleSelectAllVisibleFolders = () => {
    setSelectedFolderIds((prev) => {
      const next = new Set(prev);
      visibleFolders.forEach((f) => next.add(f.id));
      return next;
    });
  };

  const handleClearAll = () => {
    setSelectedFolderIds(new Set());
    setSelectedJobIds(new Set());
    setSelectedServerIds(new Set());
  };

  const handleImport = async () => {
    if (totalSelected === 0 || importing || !scan) return;
    setImporting(true);
    try {
      const folderMap = new Map(scan.folders.map((f) => [f.id, f]));
      const sources = Array.from(selectedFolderIds)
        .map((id) => folderMap.get(id))
        .filter((f): f is ImportFolderCandidate => !!f)
        .map((f) => ({
          kind: f.kind,
          name: f.name,
          targetName: targetNames[f.id]?.trim() || f.name,
        }));

      await onExecuteImport({
        sources,
        customFolderPath: customPath.trim() || undefined,
        customCollectionName: customName.trim() || undefined,
        trainingJobIds: Array.from(selectedJobIds),
        serverIds: Array.from(selectedServerIds),
      });
    } catch (err) {
      onToast(`导入失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setImporting(false);
    }
  };

  const rawCount = scan?.folders.filter((f) => f.kind === 'raw').length || 0;
  const dsCount = scan?.folders.filter((f) => f.kind === 'dataset').length || 0;

  return (
    <div className="workspace-scroll" style={{ paddingBottom: 100 }}>
      {/* Top Heading + Action Bar */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
          marginBottom: 16,
          flexWrap: 'wrap',
        }}
      >
        <div>
          <h2 style={{ margin: 0, fontFamily: 'var(--font-display)', fontSize: 20, fontWeight: 500 }}>
            导入历史数据与本地目录
          </h2>
          <div style={{ fontSize: 12.5, color: 'rgba(255,255,255,0.58)', marginTop: 4 }}>
            以只读方式扫描 {scan?.sourceRoot || 'data/'}，手动勾选需要的数据集、训练记录或服务节点导入当前工作区（不会修改源目录）
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <button
            type="button"
            style={{
              height: 34,
              padding: '0 14px',
              borderRadius: 999,
              background: 'rgba(255,255,255,0.08)',
              fontSize: 12.5,
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
            }}
            onClick={loadScan}
          >
            <MaterialIcon name="refresh" size={16} />
            <span>刷新扫描</span>
          </button>
          <button
            type="button"
            className="editor-primary-pill"
            disabled={totalSelected === 0 || importing}
            style={{
              opacity: totalSelected === 0 || importing ? 0.5 : 1,
              cursor: totalSelected === 0 || importing ? 'not-allowed' : 'pointer',
            }}
            onClick={handleImport}
          >
            <MaterialIcon name="download_done" size={16} />
            <span>{importing ? '导入中…' : `导入所选 (${totalSelected})`}</span>
          </button>
        </div>
      </div>

      {/* Category Filter Tabs */}
      <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(6, 1fr)', marginBottom: 12 }}>
        {(
          [
            { id: 'all', label: '全部' },
            { id: 'raw', label: `原始素材 (${rawCount})` },
            { id: 'dataset', label: `数据集 (${dsCount})` },
            { id: 'training', label: `训练历史 (${scan?.trainingJobs.length || 0})` },
            { id: 'servers', label: `服务配置 (${scan?.servers.length || 0})` },
            { id: 'custom', label: '自定义目录' },
          ] as const
        ).map((t) => (
          <button
            key={t.id}
            type="button"
            className={`segmented-btn ${tab === t.id ? 'active' : ''}`}
            onClick={() => setTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* Search & Bulk Select Controls */}
      {tab !== 'custom' && (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 10,
            marginBottom: 16,
            flexWrap: 'wrap',
          }}
        >
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜索目录名称、触发词、模型或节点…"
            style={{
              flex: '1 1 240px',
              maxWidth: 360,
              height: 34,
              padding: '0 12px',
              borderRadius: 999,
              border: '1px solid rgba(255,255,255,0.14)',
              background: '#131314',
              color: '#fff',
              fontSize: 12.5,
            }}
          />
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {visibleFolders.length > 0 && (
              <button
                type="button"
                style={{
                  height: 30,
                  padding: '0 12px',
                  borderRadius: 999,
                  background: 'rgba(255,255,255,0.08)',
                  fontSize: 12,
                }}
                onClick={handleSelectAllVisibleFolders}
              >
                全选可见目录 ({visibleFolders.length})
              </button>
            )}
            <button
              type="button"
              disabled={totalSelected === 0}
              style={{
                height: 30,
                padding: '0 12px',
                borderRadius: 999,
                background: 'rgba(255,255,255,0.08)',
                fontSize: 12,
                color: 'rgba(255,255,255,0.75)',
                opacity: totalSelected === 0 ? 0.4 : 1,
                cursor: totalSelected === 0 ? 'not-allowed' : 'pointer',
              }}
              onClick={handleClearAll}
            >
              清空勾选
            </button>
          </div>
        </div>
      )}

      {/* Custom Local Directory Tab */}
      {(tab === 'custom' || tab === 'all') && (
        <div
          className="train-job-card"
          style={{
            marginBottom: 16,
            padding: 16,
            display: tab === 'custom' ? 'flex' : 'none',
            flexDirection: 'column',
            gap: 10,
          }}
        >
          <div style={{ fontSize: 14, fontWeight: 600 }}>从本机任意目录导入图片集</div>
          <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)' }}>
            输入本地图片文件夹绝对路径（将只读复制顶层图片与同名 .txt 打标文件到工作区集合）
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: '1.6fr 1fr', gap: 10 }}>
            <input
              value={customPath}
              onChange={(e) => setCustomPath(e.target.value)}
              placeholder="/Users/.../my_images"
              style={{
                height: 36,
                padding: '0 12px',
                borderRadius: 10,
                background: '#131314',
                border: '1px solid rgba(255,255,255,0.16)',
                color: '#fff',
                fontSize: 12.5,
              }}
            />
            <input
              value={customName}
              onChange={(e) => setCustomName(e.target.value)}
              placeholder="目标集合名称（可选，默认目录名）"
              style={{
                height: 36,
                padding: '0 12px',
                borderRadius: 10,
                background: '#131314',
                border: '1px solid rgba(255,255,255,0.16)',
                color: '#fff',
                fontSize: 12.5,
              }}
            />
          </div>
        </div>
      )}

      {loading ? (
        <div style={{ padding: '60px 20px', textAlign: 'center', color: 'rgba(255,255,255,0.55)' }}>
          正在扫描本地历史数据目录…
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {/* Folder Candidates (raw + dataset) */}
          {visibleFolders.map((folder) => {
            const checked = selectedFolderIds.has(folder.id);
            return (
              <div
                key={folder.id}
                className="train-job-card"
                style={{
                  borderColor: checked ? 'rgba(168,199,250,0.48)' : undefined,
                  background: checked ? 'rgba(168,199,250,0.06)' : undefined,
                  cursor: 'pointer',
                }}
                onClick={() => toggleFolder(folder)}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 12,
                    flexWrap: 'wrap',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                    <input
                      type="checkbox"
                      checked={checked}
                      aria-label={`选择 ${folder.name}`}
                      onChange={() => toggleFolder(folder)}
                      onClick={(e) => e.stopPropagation()}
                    />
                    <span style={{ fontFamily: 'var(--font-display)', fontSize: 15.5, fontWeight: 600 }}>
                      {folder.name}
                    </span>
                    <span className="forge-micro-badge">
                      {folder.kind === 'raw' ? 'raw 原始素材' : 'dataset 已组装'}
                    </span>
                    <span className="forge-micro-badge">{folder.imageCount} 张图片</span>
                    {folder.captionedCount > 0 && (
                      <span className="forge-micro-badge captioned">
                        已打标 {folder.captionedCount}
                      </span>
                    )}
                    {folder.hasHr && <span className="forge-micro-badge hr">HR</span>}
                    {folder.triggerWord && (
                      <span className="forge-micro-badge">{folder.triggerWord}</span>
                    )}
                    {folder.alreadyImported && (
                      <span
                        className="forge-micro-badge"
                        style={{ color: '#fdd663', borderColor: 'rgba(253,214,99,0.3)' }}
                      >
                        工作区已有同名集合
                      </span>
                    )}
                  </div>

                  {folder.previewUrls.length > 0 && (
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      {folder.previewUrls.map((url, idx) => (
                        <img
                          key={idx}
                          src={url}
                          alt=""
                          loading="lazy"
                          style={{
                            width: 44,
                            height: 44,
                            objectFit: 'cover',
                            borderRadius: 8,
                            border: '1px solid rgba(255,255,255,0.12)',
                            background: '#131314',
                          }}
                        />
                      ))}
                    </div>
                  )}
                </div>

                {checked && (
                  <div
                    style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 4 }}
                    onClick={(e) => e.stopPropagation()}
                  >
                    <span style={{ fontSize: 12, color: 'rgba(255,255,255,0.65)' }}>
                      导入集合名称：
                    </span>
                    <input
                      value={targetNames[folder.id] ?? folder.name}
                      onChange={(e) =>
                        setTargetNames((prev) => ({ ...prev, [folder.id]: e.target.value }))
                      }
                      style={{
                        height: 30,
                        width: 260,
                        padding: '0 10px',
                        borderRadius: 8,
                        background: '#131314',
                        border: '1px solid rgba(255,255,255,0.18)',
                        color: '#fff',
                        fontSize: 12.5,
                      }}
                    />
                  </div>
                )}
              </div>
            );
          })}

          {/* Training History Candidates */}
          {visibleJobs.map((job) => {
            const checked = selectedJobIds.has(job.id);
            return (
              <div
                key={job.id}
                className="train-job-card"
                style={{
                  borderColor: checked ? 'rgba(168,199,250,0.48)' : undefined,
                  background: checked ? 'rgba(168,199,250,0.06)' : undefined,
                  cursor: 'pointer',
                }}
                onClick={() => toggleJob(job.id)}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                  <input
                    type="checkbox"
                    checked={checked}
                    aria-label={`选择训练任务 ${job.loraName}`}
                    onChange={() => toggleJob(job.id)}
                    onClick={(e) => e.stopPropagation()}
                  />
                  <span style={{ fontWeight: 600, fontSize: 14.5 }}>{job.loraName}</span>
                  <span className="forge-micro-badge">训练历史</span>
                  <span className="forge-micro-badge">{job.epochs} epochs</span>
                  <span className="forge-micro-badge">{job.status}</span>
                  {job.sampleCount > 0 && (
                    <span className="forge-micro-badge">{job.sampleCount} 张采样图</span>
                  )}
                  {job.alreadyImported && (
                    <span className="forge-micro-badge captioned">已导入</span>
                  )}
                </div>
              </div>
            );
          })}

          {/* Server Config Candidates */}
          {visibleServers.map((srv) => {
            const checked = selectedServerIds.has(srv.id);
            return (
              <div
                key={srv.id}
                className="train-job-card"
                style={{
                  borderColor: checked ? 'rgba(168,199,250,0.48)' : undefined,
                  background: checked ? 'rgba(168,199,250,0.06)' : undefined,
                  cursor: 'pointer',
                }}
                onClick={() => toggleServer(srv.id)}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                  <input
                    type="checkbox"
                    checked={checked}
                    aria-label={`选择节点 ${srv.name}`}
                    onChange={() => toggleServer(srv.id)}
                    onClick={(e) => e.stopPropagation()}
                  />
                  <span style={{ fontWeight: 600, fontSize: 14.5 }}>{srv.name}</span>
                  <span className="forge-micro-badge">{srv.kind}</span>
                  <span style={{ fontSize: 12, color: 'rgba(255,255,255,0.62)' }}>{srv.url}</span>
                  {srv.gpu && <span className="forge-micro-badge">{srv.gpu}</span>}
                  {srv.hasSecret && (
                    <span className="forge-micro-badge">含凭证（安全模式：不迁移明文）</span>
                  )}
                  {srv.alreadyImported && (
                    <span className="forge-micro-badge captioned">已存在</span>
                  )}
                </div>
              </div>
            );
          })}

          {tab !== 'custom' &&
            visibleFolders.length === 0 &&
            visibleJobs.length === 0 &&
            visibleServers.length === 0 && (
              <div
                style={{
                  padding: '50px 20px',
                  textAlign: 'center',
                  color: 'rgba(255,255,255,0.52)',
                  fontSize: 13.5,
                }}
              >
                当前分类或搜索条件下没有可导入项。可切换「自定义目录」从任意本地路径导入。
              </div>
            )}
        </div>
      )}
    </div>
  );
};
