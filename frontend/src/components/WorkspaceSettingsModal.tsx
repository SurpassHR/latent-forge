import { Button, Modal, useStudioPreferences } from '@xmsthc/studio-ui';
import { useDatasets } from '../api/hooks';
import type { WorkspaceSettingsTab } from '../app/workspaceSettings';
import { TrainingBackendPanel } from './TrainingBackendPanel';
import { ProviderModelsPanel } from '../features/settings/ProviderModelsPanel';
import styles from './WorkspaceSettingsModal.module.css';

const PIPELINE = ['采集', '审核/裁剪', '打标', '放大', '组装'];

function Stat({ label, value, tone = 'default' }: {
  label: string;
  value: number;
  tone?: 'default' | 'accent' | 'warn';
}) {
  return (
    <div className={styles.stat}>
      <strong data-tone={tone}>{value}</strong>
      <span>{label}</span>
    </div>
  );
}

export function WorkspaceSettingsModal({
  open,
  onClose,
  tab,
  onTabChange,
}: {
  open: boolean;
  onClose: () => void;
  tab: WorkspaceSettingsTab;
  onTabChange: (tab: WorkspaceSettingsTab) => void;
}) {
  const datasets = useDatasets().data ?? [];
  const { theme, toggleTheme } = useStudioPreferences();
  const ready = datasets.filter((dataset) => dataset.built && dataset.captioned >= dataset.images).length;

  return (
    <Modal
      open={open}
      wide
      className={`${styles.dialog} ${styles.dialogFixed}`}
      title="工作台设置"
      onClose={onClose}
      footer={(
        <Button onClick={onClose}>关闭</Button>
      )}
    >
      <div className={styles.body}>
        <div className={styles.settingsLayout}>
          <div className={styles.tabs} role="tablist" aria-label="工作台设置分类" aria-orientation="vertical">
            <button id="settings-tab-workspace" type="button" role="tab" aria-controls="settings-panel-workspace" aria-selected={tab === 'workspace'} className={tab === 'workspace' ? styles.tabActive : ''} onClick={() => onTabChange('workspace')}>工作台</button>
            <button id="settings-tab-backend" type="button" role="tab" aria-controls="settings-panel-backend" aria-selected={tab === 'backend'} className={tab === 'backend' ? styles.tabActive : ''} onClick={() => onTabChange('backend')}>训练后端</button>
            <button id="settings-tab-providers" type="button" role="tab" aria-controls="settings-panel-providers" aria-selected={tab === 'providers'} className={tab === 'providers' ? styles.tabActive : ''} onClick={() => onTabChange('providers')}>Provider &amp; Models</button>
          </div>
          <div id={`settings-panel-${tab}`} className={styles.content} role="tabpanel" aria-labelledby={`settings-tab-${tab}`}>
          {tab === 'providers' ? <ProviderModelsPanel /> : tab === 'backend' ? <TrainingBackendPanel /> : <>
          <header className={styles.hero}>
            <span>WORKSPACE</span>
            <h3>全局设置与流水线概览</h3>
            <p>这里只放跨步骤的设置；每个阶段自己的选项直接放在对应步骤页内。</p>
          </header>

          <section className={styles.section}>
            <div className={styles.sectionHead}><strong>工作区</strong><span>{datasets.length} 个项目</span></div>
            <div className={styles.stats}>
              <Stat label="数据集" value={datasets.length} />
              <Stat label="进行中" value={datasets.filter((dataset) => dataset.live).length} tone="accent" />
              <Stat label="可训练" value={ready} />
              <Stat label="待恢复" value={datasets.filter((dataset) => dataset.orphan).length} tone="warn" />
            </div>
          </section>

          <section className={styles.section}>
            <div className={styles.sectionHead}><strong>界面</strong><span>{theme === 'dark' ? '暗色' : '亮色'}</span></div>
            <div className={styles.actions}>
              <Button icon={theme === 'dark' ? 'sun' : 'moon'} onClick={toggleTheme}>
                切换为{theme === 'dark' ? '亮色' : '暗色'}主题
              </Button>
            </div>
          </section>

          <section className={styles.section}>
            <div className={styles.sectionHead}><strong>训练流水线</strong><span>设置随各步骤页面展开</span></div>
            <div className={styles.pipeline}>
              {PIPELINE.map((label, index) => (
                <div key={label}><span>{String(index + 1).padStart(2, '0')}</span><strong>{label}</strong></div>
              ))}
            </div>
          </section>

          <section className={styles.section}>
            <div className={styles.sectionHead}><strong>快捷键</strong><span>全局</span></div>
            <div className={styles.shortcuts}>
              <span><kbd>⌘K</kbd> 搜索与跳转</span>
              <span><kbd>⌘J</kbd> 打开任务助手</span>
            </div>
          </section>
          </>}
          </div>
        </div>
      </div>
    </Modal>
  );
}
