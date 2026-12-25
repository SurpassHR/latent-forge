import React from 'react';
import type { TrainingJob } from '../../types/flow';
import { FilterSelect } from '../FilterSelect';
import { MaterialIcon } from '../MaterialIcon';
import { hfBackupFiles } from './trainingFormatters';

interface TrainingHfBackupPanelProps {
  job: TrainingJob;
  hasHfLora: boolean;
  selectedLoraFileByJob: Record<string, string>;
  setSelectedLoraFileByJob: React.Dispatch<React.SetStateAction<Record<string, string>>>;
  onCopyCommand: (cmd: string, label: string) => Promise<void>;
}

export const TrainingHfBackupPanel: React.FC<TrainingHfBackupPanelProps> = ({
  job,
  hasHfLora,
  selectedLoraFileByJob,
  setSelectedLoraFileByJob,
  onCopyCommand,
}) => {
  if (!job.hfBackup) return null;
  const archivedLoraCount = hfBackupFiles(job).filter((f) => f.kind === 'lora').length;
  const executorLabel =
    job.hfBackup.executor === 'modal-cpu'
      ? 'Modal CPU'
      : job.hfBackup.executor === 'colab-auto'
        ? 'Colab 自动归档'
        : job.hfBackup.executor === 'fizgig-auto'
          ? 'Fizgig 自动归档'
          : '训练机直传';

  return (
                  <div className="train-hf-backup-bar">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <span className="forge-micro-badge">
                        {executorLabel}
                      </span>
                      <span
                        style={{
                          fontSize: 12,
                          color:
                            job.hfBackup.state === 'done'
                              ? hasHfLora
                                ? '#34d399'
                                : '#fdd663'
                              : job.hfBackup.state === 'running'
                                ? '#a8c7fa'
                                : '#f28b82',
                        }}
                      >
                        {job.hfBackup.state === 'done'
                          ? hasHfLora
                            ? `HF 已归档${archivedLoraCount ? ` (${archivedLoraCount} 个 LoRA)` : ''}${job.hfBackup.repo ? ` · ${job.hfBackup.repo}` : ''}`
                            : `仅归档数据集（无 LoRA）${job.hfBackup.repo ? ` · ${job.hfBackup.repo}` : ''}`
                          : job.hfBackup.state === 'running'
                            ? `上传中${
                                job.hfBackup.total
                                  ? ` (${job.hfBackup.done || 0}/${job.hfBackup.total})`
                                  : '…'
                              }`
                            : job.hfBackup.state === 'partial'
                              ? `部分完成：${job.hfBackup.error || '存在缺失文件'}`
                              : `上传失败：${job.hfBackup.error || '未知错误'}`}
                      </span>
                    </div>

                    <div className="train-hf-actions">
                      {job.hfBackup.repoUrl &&
                        (job.hfBackup.repoUrl.startsWith('https://') ||
                          job.hfBackup.repoUrl.startsWith('http://')) && (
                          <a
                            className="train-hf-link-pill"
                            href={job.hfBackup.repoUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            <MaterialIcon name="open_in_new" size={13} />
                            <span>打开 HF 仓库</span>
                          </a>
                        )}
                      {(() => {
                        const loraFiles = hfBackupFiles(job).filter(
                          (f) =>
                            f.kind === 'lora' &&
                            f.downloadUrl &&
                            (f.downloadUrl.startsWith('https://') ||
                              f.downloadUrl.startsWith('http://'))
                        );
                        if (loraFiles.length === 0) return null;
                        const finalName = job.loraName ? `${job.loraName}.safetensors` : '';
                        const defaultFile =
                          loraFiles.find((f) => finalName && f.name === finalName) ||
                          loraFiles[loraFiles.length - 1];
                        const chosenKey =
                          selectedLoraFileByJob[job.id] ||
                          defaultFile.repoPath ||
                          defaultFile.name;
                        const activeFile =
                          loraFiles.find((f) => (f.repoPath || f.name) === chosenKey) ||
                          defaultFile;
                        const safeName = activeFile.name.replace(/"/g, '');
                        const curlCmd = `curl -L -H "Authorization: Bearer $HF_TOKEN" -o "${safeName}" "${activeFile.downloadUrl}"`;
                        const wgetCmd = `wget --header="Authorization: Bearer $HF_TOKEN" -O "${safeName}" "${activeFile.downloadUrl}"`;
                        const hfCliCmd =
                          job.hfBackup.repo && activeFile.repoPath
                            ? `hf download "${job.hfBackup.repo}" "${activeFile.repoPath}" --local-dir .`
                            : '';
                        return (
                          <div className="train-hf-download-control">
                            <FilterSelect
                              className="train-hf-select"
                              ariaLabel={`选择 ${job.loraName || job.datasetName} 的 LoRA 文件`}
                              value={activeFile.repoPath || activeFile.name}
                              onChange={(val) =>
                                setSelectedLoraFileByJob((prev) => ({
                                  ...prev,
                                  [job.id]: val,
                                }))
                              }
                              options={[...loraFiles].reverse().map((f) => {
                                const sizeMb =
                                  typeof f.size === 'number' && f.size > 0
                                    ? ` · ${(f.size / (1024 * 1024)).toFixed(1)} MB`
                                    : '';
                                const tag = finalName && f.name === finalName ? '（最终）' : '';
                                return {
                                  value: f.repoPath || f.name,
                                  label: `${f.name}${tag}${sizeMb}`,
                                };
                              })}
                            />
                            <a
                              className="train-hf-link-pill"
                              href={activeFile.downloadUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                              title={activeFile.repoPath || activeFile.name}
                            >
                              <MaterialIcon name="download" size={13} />
                              <span>下载</span>
                            </a>
                            <button
                              type="button"
                              className="train-hf-link-pill"
                              title={`复制命令：${curlCmd}`}
                              onClick={() => void onCopyCommand(curlCmd, 'curl')}
                            >
                              <MaterialIcon name="content_copy" size={12} />
                              <span>curl</span>
                            </button>
                            <button
                              type="button"
                              className="train-hf-link-pill"
                              title={`复制命令：${wgetCmd}`}
                              onClick={() => void onCopyCommand(wgetCmd, 'wget')}
                            >
                              <MaterialIcon name="content_copy" size={12} />
                              <span>wget</span>
                            </button>
                            {hfCliCmd && (
                              <button
                                type="button"
                                className="train-hf-link-pill"
                                title={`复制命令：${hfCliCmd}`}
                                onClick={() => void onCopyCommand(hfCliCmd, 'hf')}
                              >
                                <MaterialIcon name="content_copy" size={12} />
                                <span>hf</span>
                              </button>
                            )}
                          </div>
                        );
                      })()}
                    </div>
                  </div>
  );
};
