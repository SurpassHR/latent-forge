import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import { ProjectWorkspace } from '../../app/ProjectWorkspace';
import { Button, InspectorSection, Page, PageHeader, useToast } from '@xmsthc/studio-ui';
import { WorkbenchCommandBar as CommandBar } from '@xmsthc/studio-ui';
import type { DatasetDetail } from '../../api/types';
import styles from './I2iStages.module.css';

export function I2iPackagePanel({ name, dataset }: { name: string; dataset: DatasetDetail }) {
  const source = useStudioSource();
  const navigate = useWorkspaceNavigate();
  const client = useQueryClient();
  const { pushToast } = useToast();
  const state = dataset.i2i;
  const pairs = state?.pairs.length ?? 0;
  const endCaptioned = state?.sides.end.captioned ?? 0;
  const startCaptioned = state?.sides.start.captioned ?? 0;
  const [building, setBuilding] = useState(false);
  const canBuild = Boolean(state?.finalized && pairs > 0 && endCaptioned >= pairs);

  const build = async () => {
    if (!canBuild || building) return;
    setBuilding(true);
    try {
      await source.buildI2i(name);
      await Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.dataset(name) }),
        client.invalidateQueries({ queryKey: queryKeys.datasets }),
      ]);
      pushToast({ message: `已组装 ${pairs} 对：end 训练集 + _control 控制集`, tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '组装失败', tone: 'danger' });
    } finally {
      setBuilding(false);
    }
  };

  const inspector = (
    <div className={styles.inspector}>
      <InspectorSection title="组装检查">
        <div className={styles.facts}>
          <div><span>配对</span><strong>{pairs} 对</strong></div>
          <div><span>start caption</span><strong>{startCaptioned}/{pairs}</strong></div>
          <div><span>end caption</span><strong>{endCaptioned}/{pairs}</strong></div>
          <div><span>状态</span><strong>{dataset.built ? '已组装' : '未组装'}</strong></div>
        </div>
      </InspectorSection>
      <InspectorSection title="Fizgig 布局">
        <p className={styles.text}>end 图 + .txt 进 data/dataset/{name}；start 图进同名 _control/。上传时会拆成两个 Fizgig 文件夹。</p>
      </InspectorSection>
      <Button variant="primary" icon="package" onClick={() => void build()} disabled={!canBuild || building}>
        {building ? '组装中…' : dataset.built ? '重新组装' : '组装数据集'}
      </Button>
    </div>
  );

  return (
    <ProjectWorkspace
      name={name}
      stage="package"
      inspectorTitle="i2i 组装"
      inspectorEyebrow="I2I PACKAGE"
      inspector={inspector}
      commandBar={
        <CommandBar
          left={<span className={styles.barMeta}>{pairs} 对 · end {endCaptioned}/{pairs} 已打标</span>}
          center={dataset.built ? '已组装，可进入训练' : '需要 finalize + 两侧 caption'}
          actions={
            <>
              <Button size="sm" icon="package" onClick={() => void build()} disabled={!canBuild || building}>
                {building ? '组装中…' : dataset.built ? '重新组装' : '组装'}
              </Button>
              <Button size="sm" variant="primary" icon="play" onClick={() => navigate(`/project/${encodeURIComponent(name)}/train`)} disabled={!dataset.built}>
                去训练
              </Button>
            </>
          }
        />
      }
    >
      <Page>
        <PageHeader
          kicker="I2I · PACKAGE"
          title={name}
          description="把配对的 end 组装成训练集，start 放进 _control；Fizgig Edit LoRA 会读取这两个文件夹。"
          actions={<Button variant="primary" icon="package" onClick={() => void build()} disabled={!canBuild || building}>{building ? '组装中…' : dataset.built ? '重新组装' : '组装数据集'}</Button>}
        />
        <div className={styles.stats}>
          <div className={styles.stat}><b>{pairs}</b><span>配对</span></div>
          <div className={styles.stat}><b>{endCaptioned}/{pairs}</b><span>END 已打标</span></div>
          <div className={styles.stat}><b>{state?.finalized ? '是' : '否'}</b><span>已写 start/end</span></div>
          <div className={styles.stat}><b>{dataset.built ? '是' : '否'}</b><span>已组装</span></div>
        </div>
        <div className={styles.sideGrid}>
          <section className={styles.sideCard}>
            <div className={styles.sideHead}><strong>TRAIN · END</strong><span>{pairs} 张</span></div>
            <p className={styles.text}>end 图复制成 0000、0001…，同名 .txt = 触发词 + end caption。Fizgig 把它当 Edited folder。</p>
          </section>
          <section className={styles.sideCard}>
            <div className={styles.sideHead}><strong>CONTROL · START</strong><span>{pairs} 张</span></div>
            <p className={styles.text}>start 图复制到 _control/，同名 stem。上传到 Fizgig 的 <code>&lt;name&gt;_start</code>，作为 Originals folder。</p>
          </section>
        </div>
        <ul className={styles.checkList}>
          <li className={endCaptioned >= pairs ? '' : styles.warnText}>END 侧 caption 必须覆盖全部 {pairs} 对（当前 {endCaptioned}）。</li>
          <li className={state?.finalized ? '' : styles.warnText}>必须先在配对页点「完成配对」写出 start/ 与 end/。</li>
          <li>start/end 长宽比已在配对时校验（≤ 2%）。</li>
          <li>Fizgig 训练只使用 end caption；start caption 只存档。</li>
        </ul>
      </Page>
    </ProjectWorkspace>
  );
}
