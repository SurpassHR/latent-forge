import { useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { useDataset, useSchemes } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { Button, Field, Input, InspectorSection, Modal, Page, PageHeader, useToast } from '@xmsthc/studio-ui';
import styles from './I2iStages.module.css';

export function DatasetStartPage() {
  const { name = '' } = useParams();
  const navigate = useWorkspaceNavigate();
  const source = useStudioSource();
  const client = useQueryClient();
  const datasetQuery = useDataset(name);
  const schemesQuery = useSchemes();
  const dataset = datasetQuery.data;
  const items = dataset?.items ?? [];
  const schemeLabel = schemesQuery.data?.schemes
    .find((item) => item.id === dataset?.scheme)?.label || dataset?.scheme || '—';
  const { pushToast } = useToast();
  const [importOpen, setImportOpen] = useState(false);
  const [files, setFiles] = useState<File[]>([]);
  const [trigger, setTrigger] = useState('');
  const [importing, setImporting] = useState(false);
  const folderInput = useRef<HTMLInputElement>(null);
  const zipInput = useRef<HTMLInputElement>(null);

  const refresh = async () => {
    await Promise.all([
      client.invalidateQueries({ queryKey: queryKeys.dataset(name) }),
      client.invalidateQueries({ queryKey: queryKeys.datasets }),
    ]);
  };

  const openImport = () => {
    setTrigger(dataset?.trigger || '');
    setFiles([]);
    setImportOpen(true);
  };

  const runImport = async () => {
    if (!files.length || importing) return;
    setImporting(true);
    try {
      const result = await source.importIntoDataset(name, files, trigger.trim());
      await refresh();
      setImportOpen(false);
      pushToast({ message: `已导入 ${result.imported} 张，数据集已组装`, tone: 'success' });
      navigate(`/project/${encodeURIComponent(name)}/package`);
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '导入失败', tone: 'danger' });
    } finally {
      setImporting(false);
    }
  };

  const inspector = (
    <div className={styles.inspector}>
      <InspectorSection title="数据集">
        <div className={styles.facts}>
          <div><span>类型</span><strong>T2I</strong></div>
          <div><span>图片</span><strong>{items.length}</strong></div>
          <div><span>触发词</span><strong>{dataset?.trigger || '—'}</strong></div>
          <div><span>Scheme</span><strong>{schemeLabel}</strong></div>
        </div>
      </InspectorSection>
      <InspectorSection title="下一步">
        <p className={styles.text}>先采集或导入图片；已经导入/采集的数据可以直接去审核或组装。</p>
        {items.length > 0 && (
          <Button icon="curate" onClick={() => navigate(`/project/${encodeURIComponent(name)}/curate`)}>去审核</Button>
        )}
      </InspectorSection>
    </div>
  );

  return (
    <ProjectWorkspace
      name={name}
      stage="start"
      inspectorTitle="数据集开始"
      inspectorEyebrow="START"
      inspector={inspector}
    >
      <Page>
        <PageHeader
          kicker="T2I · DATASET START"
          title={name}
          description="数据集已经建好。采集和导入都可以随时在这里选择，不需要在新建时决定。"
        />
        <div className={styles.sideGrid}>
          <section className={styles.sideCard}>
            <div className={styles.sideHead}><strong>采集</strong><span>Danbooru · Bing · Google · X</span></div>
            <p className={styles.text}>去采集页抓取新图片；名称会预填为「{name}」，采集完成后进入审核。</p>
            <Button variant="primary" icon="collect" onClick={() => navigate(`/collect?name=${encodeURIComponent(name)}&trigger=${encodeURIComponent(dataset?.trigger || '')}&mode=${encodeURIComponent(dataset?.caption_mode || 'long')}&scheme=${encodeURIComponent(dataset?.scheme || '')}`)}>去采集</Button>
          </section>
          <section className={styles.sideCard}>
            <div className={styles.sideHead}><strong>导入</strong><span>文件夹 / .zip</span></div>
            <p className={styles.text}>导入已经成对的图片 + 同名 .txt，或本站导出的 .zip；会合并进当前数据集并重新组装。</p>
            <Button variant="primary" icon="upload" onClick={openImport}>导入图片</Button>
          </section>
        </div>
        {items.length > 0 && (
          <div className={styles.sideCard}>
            <div className={styles.sideHead}><strong>已有 {items.length} 张</strong><span>继续流水线</span></div>
            <p className={styles.text}>数据已经进入当前数据集；可以继续审核、裁剪、打标或组装。</p>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <Button icon="curate" onClick={() => navigate(`/project/${encodeURIComponent(name)}/curate`)}>去审核</Button>
              <Button icon="package" onClick={() => navigate(`/project/${encodeURIComponent(name)}/package`)}>去组装</Button>
            </div>
          </div>
        )}
      </Page>

      <Modal
        open={importOpen}
        title="导入到当前数据集"
        onClose={() => !importing && setImportOpen(false)}
        footer={
          <>
            <Button onClick={() => setImportOpen(false)} disabled={importing}>取消</Button>
            <Button variant="primary" icon="upload" onClick={() => void runImport()} disabled={!files.length || importing}>
              {importing ? '导入中…' : '导入并组装'}
            </Button>
          </>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <input ref={folderInput} type="file" multiple hidden {...({ webkitdirectory: '', directory: '' } as Record<string, string>)} onChange={(event) => setFiles([...(event.target.files || [])])} />
            <input ref={zipInput} type="file" accept=".zip" hidden onChange={(event) => setFiles(event.target.files ? [event.target.files[0]] : [])} />
            <Button icon="folder" onClick={() => folderInput.current?.click()}>选择文件夹</Button>
            <Button icon="package" onClick={() => zipInput.current?.click()}>选择 .zip</Button>
            <span className={styles.text}>{files.length ? `已选择 ${files.length} 个文件` : '尚未选择'}</span>
          </div>
          <Field label="触发词" hint="可选；写入导入数据集的 caption">
            <Input value={trigger} onChange={(event) => setTrigger(event.target.value)} placeholder="例如 miku" />
          </Field>
        </div>
      </Modal>
    </ProjectWorkspace>
  );
}
