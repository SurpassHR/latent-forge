import React, { useEffect, useRef, useState } from 'react';
import {
  IMAGE_ASPECT_RATIOS,
  IMAGE_MODELS,
  VIDEO_ASPECT_RATIOS,
  VIDEO_MODELS,
} from '../data/initialData';
import { MCP_TOOLS_CATALOG } from '../services/forgeAdapter';
import { MaterialIcon } from './MaterialIcon';
import type { AgentConfig, MediaAsset, PromptSettings, ThinkingLevel } from '../types/flow';

interface PromptComposerProps {
  promptText: string;
  onPromptTextChange: (val: string) => void;
  attachments: MediaAsset[];
  allAssets: MediaAsset[];
  startFrame: MediaAsset | null;
  endFrame: MediaAsset | null;
  onSetStartFrame: (id: string | null) => void;
  onSetEndFrame: (id: string | null) => void;
  onRemoveAttachment: (id: string) => void;
  onClearAllAttachments: () => void;
  onAddAttachments: (ids: string[]) => void;
  promptSettings: PromptSettings;
  onPromptSettingsChange: (next: PromptSettings) => void;
  agentConfig: AgentConfig;
  onAgentConfigChange: (next: AgentConfig) => void;
  isDragOverPrompt: boolean;
  dragCount: number;
  onSubmit: () => void;
  onTriggerUpload: () => void;
}

export const PromptComposer: React.FC<PromptComposerProps> = ({
  promptText,
  onPromptTextChange,
  attachments,
  allAssets,
  startFrame,
  endFrame,
  onSetStartFrame,
  onSetEndFrame,
  onRemoveAttachment,
  onClearAllAttachments,
  onAddAttachments,
  promptSettings,
  onPromptSettingsChange,
  agentConfig,
  onAgentConfigChange,
  isDragOverPrompt,
  dragCount,
  onSubmit,
  onTriggerUpload,
}) => {
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [ratioMenuOpen, setRatioMenuOpen] = useState(false);
  const [modelMenuOpen, setModelMenuOpen] = useState(false);
  const [pickerOpen, setPickerOpen] = useState<null | 'ingredients' | 'startFrame' | 'endFrame'>(null);
  const [pickerFilter, setPickerFilter] = useState<string>('all');
  const [pickerSearch, setPickerSearch] = useState('');
  const [pickerPreviewId, setPickerPreviewId] = useState<string | null>(null);

  const settingsRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(112, Math.max(34, el.scrollHeight))}px`;
  }, [promptText]);

  useEffect(() => {
    if (!settingsOpen) return;
    const onDown = (e: PointerEvent) => {
      const target = e.target as HTMLElement;
      if (settingsRef.current?.contains(target) || target.closest('[data-settings-trigger]')) {
        return;
      }
      setSettingsOpen(false);
      setRatioMenuOpen(false);
      setModelMenuOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      setSettingsOpen(false);
      setRatioMenuOpen(false);
      setModelMenuOpen(false);
    };
    window.addEventListener('pointerdown', onDown);
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('pointerdown', onDown);
      window.removeEventListener('keydown', onKey, true);
    };
  }, [settingsOpen]);

  useEffect(() => {
    if (!pickerOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      setPickerOpen(null);
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [pickerOpen]);

  const currentModelLabel =
    promptSettings.mode === 'image'
      ? IMAGE_MODELS.find((m) => m.id === promptSettings.imageModel)?.label ?? 'Flux.1 Dev (本地)'
      : VIDEO_MODELS.find((m) => m.id === promptSettings.videoModel)?.label ?? 'Wan 2.1 (本地)';

  const durationSeconds = Math.max(3, Math.min(15, promptSettings.durationStep + 3));
  const canSubmit = promptText.trim().length > 0 || attachments.length > 0 || !!startFrame;

  const pickerFilteredAssets = allAssets.filter((a) => {
    if (pickerFilter === 'image' && a.kind !== 'image') return false;
    if (pickerFilter === 'video' && a.kind !== 'video') return false;
    if (pickerFilter === 'uploaded' && a.origin !== 'uploaded') return false;
    if (pickerSearch.trim()) {
      const q = pickerSearch.trim().toLowerCase();
      if (!a.title.toLowerCase().includes(q) && !(a.prompt || '').toLowerCase().includes(q)) {
        return false;
      }
    }
    return true;
  });

  const activePickerPreview =
    allAssets.find((a) => a.id === pickerPreviewId) || pickerFilteredAssets[0] || null;

  const thinkingSubtitle =
    promptSettings.thinkingLevel === 'low'
      ? '极速响应'
      : promptSettings.thinkingLevel === 'high'
      ? '深度推理'
      : '深度适中';

  return (
    <>
      <div className="prompt-bar-anchor">
        <div
          data-drop-prompt="true"
          className={`base-prompt-box ${
            attachments.length > 0 || isDragOverPrompt || agentConfig.enabled ? 'expanded' : ''
          } ${isDragOverPrompt ? 'drag-over' : ''}`}
          style={{ position: 'relative' }}
        >
          {agentConfig.enabled && promptText.startsWith('/?') && (
            <div
              className="mcp-slash-popover"
              style={{ left: 0, right: 0, bottom: 'calc(100% + 10px)' }}
            >
              <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.55)', padding: '4px 8px' }}>
                latent-forge MCP 工具（点击插入指令）
              </div>
              {MCP_TOOLS_CATALOG.filter((t) => {
                const sq = promptText.slice(2).trim().toLowerCase();
                return (
                  !sq ||
                  t.name.toLowerCase().includes(sq) ||
                  t.description.toLowerCase().includes(sq)
                );
              }).map((tool) => (
                <button
                  key={tool.name}
                  type="button"
                  className="menu-item-btn"
                  style={{ flexDirection: 'column', alignItems: 'flex-start', gap: 2 }}
                  onClick={() => onPromptTextChange(tool.examplePrompt)}
                >
                  <span style={{ fontSize: 12, fontWeight: 600, color: '#a8c7fa' }}>
                    {tool.name}
                  </span>
                  <span style={{ fontSize: 11, color: 'rgba(255,255,255,0.65)' }}>
                    {tool.description}
                  </span>
                </button>
              ))}
            </div>
          )}
          {/* Flow Agent Top Banner when active */}
          {agentConfig.enabled && (
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                padding: '2px 6px 4px',
                borderBottom: '1px solid rgba(255,255,255,0.08)',
              }}
            >
              <span style={{ fontSize: 13, color: 'rgba(255,255,255,0.72)' }}>
                Pi 全局 Agent · 输入指令或 /? 查看 MCP 工具
              </span>
              <button
                type="button"
                style={{
                  height: 28,
                  padding: '0 12px',
                  borderRadius: 999,
                  background: 'rgba(255,255,255,0.1)',
                  fontSize: 12,
                  fontWeight: 500,
                }}
                onClick={() =>
                  onAgentConfigChange({ ...agentConfig, sidebarOpen: !agentConfig.sidebarOpen })
                }
              >
                使用侧边栏
              </button>
            </div>
          )}

          {/* Drag Drop Slot OR Selected Attachments Row */}
          {isDragOverPrompt ? (
            <div className="prompt-drop-slot">
              <MaterialIcon name="add" size={18} />
              <span>{dragCount > 1 ? `添加 ${dragCount} 个参考素材` : '添加参考素材'}</span>
            </div>
          ) : (
            attachments.length > 0 && (
              <div className="prompt-attachments-row">
                <div className="prompt-thumb-list">
                  {attachments.map((item) => (
                    <div key={item.id} className="prompt-ref-thumb" title={item.title}>
                      <img src={item.thumbnailUrl} alt={item.title} />
                      <button
                        type="button"
                        className="prompt-ref-remove"
                        aria-label={`移除 ${item.title}`}
                        onClick={() => onRemoveAttachment(item.id)}
                      >
                        ×
                      </button>
                    </div>
                  ))}
                  <button
                    type="button"
                    className="prompt-circle-btn"
                    style={{ width: 44, height: 44, borderRadius: 10 }}
                    title="添加更多素材"
                    onClick={() => setPickerOpen('ingredients')}
                  >
                    <MaterialIcon name="add" size={18} />
                  </button>
                </div>
                <button
                  type="button"
                  className="mini-icon-btn"
                  title="清除提示"
                  aria-label="清除提示"
                  onClick={onClearAllAttachments}
                >
                  <MaterialIcon name="close" size={16} />
                </button>
              </div>
            )
          )}

          {/* Main Input Control Row */}
          <div className="prompt-main-row">
            {promptSettings.mode === 'video' && promptSettings.videoSubMode === 'frames' && !agentConfig.enabled ? (
              <div className="frame-slots-group">
                <button
                  type="button"
                  className="frame-slot-btn"
                  onClick={() => setPickerOpen('startFrame')}
                >
                  {startFrame ? <img src={startFrame.thumbnailUrl} alt="" /> : <MaterialIcon name="add" size={14} />}
                  <span>开始</span>
                </button>
                <button
                  type="button"
                  className="mini-icon-btn"
                  title="交换首尾帧"
                  onClick={() => {
                    const s = startFrame?.id ?? null;
                    const e = endFrame?.id ?? null;
                    onSetStartFrame(e);
                    onSetEndFrame(s);
                  }}
                >
                  <MaterialIcon name="swap_horiz" size={16} />
                </button>
                <button
                  type="button"
                  className="frame-slot-btn"
                  onClick={() => setPickerOpen('endFrame')}
                >
                  {endFrame ? <img src={endFrame.thumbnailUrl} alt="" /> : <MaterialIcon name="add" size={14} />}
                  <span>结束</span>
                </button>
              </div>
            ) : (
              <button
                type="button"
                className="prompt-circle-btn"
                title="在提示框中添加素材"
                aria-label="在提示框中添加素材"
                onClick={() => setPickerOpen('ingredients')}
              >
                <MaterialIcon name="add" size={18} />
              </button>
            )}

            <textarea
              ref={textareaRef}
              rows={1}
              className="prompt-textarea"
              placeholder={agentConfig.enabled ? '描述目标' : '您希望创作什么？'}
              value={promptText}
              onChange={(e) => onPromptTextChange(e.target.value)}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey || !e.shiftKey) && e.key === 'Enter') {
                  e.preventDefault();
                  onSubmit();
                }
              }}
            />

            {agentConfig.enabled ? (
              <button
                type="button"
                className="prompt-circle-btn"
                title="智能体设置"
                aria-label="智能体设置"
                onClick={() =>
                  onAgentConfigChange({ ...agentConfig, sidebarOpen: !agentConfig.sidebarOpen })
                }
              >
                <MaterialIcon name="settings" size={18} />
              </button>
            ) : (
              <button
                type="button"
                data-settings-trigger
                className="settings-trigger-pill"
                aria-expanded={settingsOpen}
                onClick={() => setSettingsOpen((v) => !v)}
              >
                {promptSettings.mode === 'image' ? (
                  <>
                    <span>{currentModelLabel}</span>
                    <MaterialIcon
                      name={
                        IMAGE_ASPECT_RATIOS.find((r) => r.value === promptSettings.aspectRatio)
                          ?.category === 'landscape'
                          ? 'crop_landscape'
                          : 'crop_portrait'
                      }
                      size={15}
                    />
                    <span>x{promptSettings.count}</span>
                  </>
                ) : (
                  <>
                    <span>
                      视频 · {promptSettings.videoResolution} · {durationSeconds} 秒
                    </span>
                    <span>x{promptSettings.count}</span>
                  </>
                )}
              </button>
            )}

            {/* Pi Global Agent Switch */}
            <button
              type="button"
              role="switch"
              aria-checked={agentConfig.enabled}
              aria-label="Pi 全局 Agent"
              title="Pi 全局 Agent"
              className={`agent-switch-btn ${agentConfig.enabled ? 'active' : ''}`}
              onClick={() =>
                onAgentConfigChange({
                  ...agentConfig,
                  enabled: !agentConfig.enabled,
                  sidebarOpen: !agentConfig.enabled ? agentConfig.sidebarOpen : false,
                })
              }
            >
              <span className="agent-switch-knob">
                <MaterialIcon name="auto_awesome" size={14} filled={agentConfig.enabled} />
              </span>
            </button>

            <button
              type="button"
              className={`prompt-submit-btn ${canSubmit ? 'ready' : ''}`}
              title="生成 (Enter)"
              aria-label="生成"
              onClick={onSubmit}
            >
              <MaterialIcon name="arrow_forward" size={18} />
            </button>
          </div>
        </div>
      </div>

      {/* Prompt Settings Popover */}
      {settingsOpen && (
        <div
          ref={settingsRef}
          className="flow-popover-panel"
          role="dialog"
          aria-label="生成设置"
          style={{
            bottom: 92,
            left: '50%',
            transform: 'translateX(-50%)',
            width: 356,
            padding: 16,
            display: 'flex',
            flexDirection: 'column',
            gap: 12,
          }}
        >
          {/* 图片 | 视频 */}
          <div className="segmented-group" style={{ gridTemplateColumns: '1fr 1fr' }}>
            <button
              type="button"
              className={`segmented-btn ${promptSettings.mode === 'image' ? 'active' : ''}`}
              onClick={() =>
                onPromptSettingsChange({
                  ...promptSettings,
                  mode: 'image',
                  aspectRatio:
                    IMAGE_ASPECT_RATIOS.some((r) => r.value === promptSettings.aspectRatio)
                      ? promptSettings.aspectRatio
                      : '2:3',
                })
              }
            >
              <MaterialIcon name="image" size={16} />
              <span>图片</span>
            </button>
            <button
              type="button"
              className={`segmented-btn ${promptSettings.mode === 'video' ? 'active' : ''}`}
              onClick={() =>
                onPromptSettingsChange({
                  ...promptSettings,
                  mode: 'video',
                  aspectRatio:
                    VIDEO_ASPECT_RATIOS.some((r) => r.value === promptSettings.aspectRatio)
                      ? promptSettings.aspectRatio
                      : '16:9',
                })
              }
            >
              <MaterialIcon name="videocam" size={16} />
              <span>视频</span>
            </button>
          </div>

          {promptSettings.mode === 'video' && (
            <div className="segmented-group" style={{ gridTemplateColumns: '1fr 1fr' }}>
              <button
                type="button"
                className={`segmented-btn ${promptSettings.videoSubMode === 'frames' ? 'active' : ''}`}
                onClick={() =>
                  onPromptSettingsChange({ ...promptSettings, videoSubMode: 'frames' })
                }
              >
                <span>帧</span>
              </button>
              <button
                type="button"
                className={`segmented-btn ${
                  promptSettings.videoSubMode === 'ingredients' ? 'active' : ''
                }`}
                onClick={() =>
                  onPromptSettingsChange({ ...promptSettings, videoSubMode: 'ingredients' })
                }
              >
                <span>素材</span>
              </button>
            </div>
          )}

          {/* Aspect Ratio + Output Count Row */}
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, position: 'relative' }}>
            <button
              type="button"
              style={{
                height: 36,
                padding: '0 12px',
                borderRadius: 12,
                background: 'rgba(255,255,255,0.08)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                fontSize: 12,
              }}
              onClick={() => {
                setRatioMenuOpen((v) => !v);
                setModelMenuOpen(false);
              }}
            >
              <span>{promptSettings.aspectRatio}</span>
              <MaterialIcon name="expand_more" size={16} />
            </button>

            <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(4, 1fr)' }}>
              {([1, 2, 3, 4] as const).map((cnt) => (
                <button
                  key={cnt}
                  type="button"
                  className={`segmented-btn ${promptSettings.count === cnt ? 'active' : ''}`}
                  style={{ padding: 0, height: 28 }}
                  onClick={() => onPromptSettingsChange({ ...promptSettings, count: cnt })}
                >
                  x{cnt}
                </button>
              ))}
            </div>

            {ratioMenuOpen && (
              <div
                className="flow-popover-panel"
                style={{
                  position: 'absolute',
                  bottom: 'calc(100% + 8px)',
                  left: 0,
                  width: promptSettings.mode === 'image' ? 324 : 210,
                  padding: 12,
                  zIndex: 80,
                }}
              >
                {promptSettings.mode === 'image' ? (
                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                    <div>
                      <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.5)', marginBottom: 6 }}>
                        横向
                      </div>
                      {IMAGE_ASPECT_RATIOS.filter((r) => r.category === 'landscape').map((r) => (
                        <button
                          key={r.value}
                          type="button"
                          className="menu-item-btn"
                          style={{
                            minHeight: 30,
                            background:
                              promptSettings.aspectRatio === r.value
                                ? 'rgba(255,255,255,0.14)'
                                : undefined,
                          }}
                          onClick={() => {
                            onPromptSettingsChange({ ...promptSettings, aspectRatio: r.value });
                            setRatioMenuOpen(false);
                          }}
                        >
                          <span style={{ fontSize: 12 }}>{r.label}</span>
                        </button>
                      ))}
                    </div>
                    <div>
                      <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.5)', marginBottom: 6 }}>
                        纵向与方形
                      </div>
                      {IMAGE_ASPECT_RATIOS.filter((r) => r.category === 'portrait').map((r) => (
                        <button
                          key={r.value}
                          type="button"
                          className="menu-item-btn"
                          style={{
                            minHeight: 30,
                            background:
                              promptSettings.aspectRatio === r.value
                                ? 'rgba(255,255,255,0.14)'
                                : undefined,
                          }}
                          onClick={() => {
                            onPromptSettingsChange({ ...promptSettings, aspectRatio: r.value });
                            setRatioMenuOpen(false);
                          }}
                        >
                          <span style={{ fontSize: 12 }}>{r.label}</span>
                        </button>
                      ))}
                    </div>
                  </div>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                    {VIDEO_ASPECT_RATIOS.map((r) => (
                      <button
                        key={r.value}
                        type="button"
                        className="menu-item-btn"
                        style={{
                          minHeight: 32,
                          background:
                            promptSettings.aspectRatio === r.value
                              ? 'rgba(255,255,255,0.14)'
                              : undefined,
                        }}
                        onClick={() => {
                          onPromptSettingsChange({ ...promptSettings, aspectRatio: r.value });
                          setRatioMenuOpen(false);
                        }}
                      >
                        <span style={{ fontSize: 12 }}>{r.label}</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Model Dropdown */}
          <div style={{ position: 'relative' }}>
            <button
              type="button"
              style={{
                width: '100%',
                height: 38,
                padding: '0 12px',
                borderRadius: 12,
                background: 'rgba(255,255,255,0.08)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                fontSize: 13,
              }}
              onClick={() => {
                setModelMenuOpen((v) => !v);
                setRatioMenuOpen(false);
              }}
            >
              <span>{currentModelLabel}</span>
              <MaterialIcon name="expand_more" size={18} />
            </button>
            {modelMenuOpen && (
              <div
                className="flow-context-menu"
                style={{ position: 'absolute', bottom: 'calc(100% + 6px)', left: 0, width: '100%' }}
              >
                {(promptSettings.mode === 'image' ? IMAGE_MODELS : VIDEO_MODELS).map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    className="menu-item-btn"
                    onClick={() => {
                      if (promptSettings.mode === 'image') {
                        onPromptSettingsChange({
                          ...promptSettings,
                          imageModel: m.id as PromptSettings['imageModel'],
                        });
                      } else {
                        onPromptSettingsChange({
                          ...promptSettings,
                          videoModel: m.id as PromptSettings['videoModel'],
                        });
                      }
                      setModelMenuOpen(false);
                    }}
                  >
                    <span>{m.label}</span>
                    <span className="menu-item-trailing">{m.badge}</span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Resolution & Thinking Level OR Video Duration */}
          {promptSettings.mode === 'image' ? (
            <>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <span style={{ fontSize: 12, color: 'rgba(255,255,255,0.68)' }}>分辨率</span>
                <div className="segmented-group" style={{ gridTemplateColumns: '1fr 1fr', width: 130 }}>
                  {(['1K', '2K'] as const).map((res) => (
                    <button
                      key={res}
                      type="button"
                      className={`segmented-btn ${
                        promptSettings.imageResolution === res ? 'active' : ''
                      }`}
                      style={{ height: 26 }}
                      onClick={() =>
                        onPromptSettingsChange({ ...promptSettings, imageResolution: res })
                      }
                    >
                      {res}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    marginBottom: 6,
                  }}
                >
                  <span style={{ fontSize: 12, color: 'rgba(255,255,255,0.68)' }}>思考等级</span>
                  <span style={{ fontSize: 11, color: 'rgba(255,255,255,0.5)' }}>
                    {thinkingSubtitle}
                  </span>
                </div>
                <div className="segmented-group" style={{ gridTemplateColumns: 'repeat(3, 1fr)' }}>
                  {(
                    [
                      { id: 'low', label: '低' },
                      { id: 'medium', label: '中' },
                      { id: 'high', label: '高' },
                    ] as const
                  ).map((lvl) => (
                    <button
                      key={lvl.id}
                      type="button"
                      className={`segmented-btn ${
                        promptSettings.thinkingLevel === lvl.id ? 'active' : ''
                      }`}
                      onClick={() =>
                        onPromptSettingsChange({
                          ...promptSettings,
                          thinkingLevel: lvl.id as ThinkingLevel,
                        })
                      }
                    >
                      {lvl.label}
                    </button>
                  ))}
                </div>
              </div>
            </>
          ) : (
            <>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <span style={{ fontSize: 12, color: 'rgba(255,255,255,0.68)' }}>分辨率</span>
                <div className="segmented-group" style={{ gridTemplateColumns: '1fr 1fr', width: 140 }}>
                  {(['360p', '720p'] as const).map((res) => (
                    <button
                      key={res}
                      type="button"
                      className={`segmented-btn ${
                        promptSettings.videoResolution === res ? 'active' : ''
                      }`}
                      style={{ height: 26 }}
                      onClick={() =>
                        onPromptSettingsChange({ ...promptSettings, videoResolution: res })
                      }
                    >
                      {res}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    marginBottom: 6,
                  }}
                >
                  <span style={{ fontSize: 12, color: 'rgba(255,255,255,0.68)' }}>时长</span>
                  <span style={{ fontSize: 12, fontWeight: 500 }}>{durationSeconds} 秒</span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={12}
                  value={promptSettings.durationStep}
                  onChange={(e) =>
                    onPromptSettingsChange({
                      ...promptSettings,
                      durationStep: Number(e.target.value),
                    })
                  }
                  style={{ width: '100%', accentColor: '#a8c7fa' }}
                />
              </div>
            </>
          )}
        </div>
      )}

      {/* Two-Pane Add Asset Modal (+ Button or Frame Slot) */}
      {pickerOpen && (
        <div className="flow-modal-backdrop" onClick={() => setPickerOpen(null)}>
          <div
            className="flow-modal-card"
            style={{ width: 820, height: 540 }}
            onClick={(e) => e.stopPropagation()}
          >
            <div style={{ display: 'flex', flex: 1, minHeight: 0 }}>
              {/* Left Rail */}
              <div
                style={{
                  width: 170,
                  borderRight: '1px solid rgba(255,255,255,0.08)',
                  padding: 12,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 4,
                }}
              >
                {[
                  { id: 'all', label: '全部', icon: 'dashboard' },
                  { id: 'image', label: '图片', icon: 'image' },
                  { id: 'video', label: '视频', icon: 'videocam' },
                  { id: 'uploaded', label: '上传的内容', icon: 'drive_folder_upload' },
                ].map((cat) => (
                  <button
                    key={cat.id}
                    type="button"
                    className="menu-item-btn"
                    style={{
                      background: pickerFilter === cat.id ? 'rgba(255,255,255,0.12)' : undefined,
                    }}
                    onClick={() => setPickerFilter(cat.id)}
                  >
                    <MaterialIcon name={cat.icon} size={17} />
                    <span>{cat.label}</span>
                  </button>
                ))}
                <div style={{ flex: 1 }} />
                <button
                  type="button"
                  className="menu-item-btn"
                  style={{ background: 'rgba(255,255,255,0.08)', justifyContent: 'center' }}
                  onClick={() => {
                    onTriggerUpload();
                  }}
                >
                  <MaterialIcon name="add" size={16} />
                  <span>上传媒体</span>
                </button>
              </div>

              {/* Middle Asset List */}
              <div
                style={{
                  flex: 1,
                  padding: 14,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 10,
                  minWidth: 0,
                }}
              >
                <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                  <div
                    style={{
                      flex: 1,
                      display: 'flex',
                      alignItems: 'center',
                      gap: 8,
                      padding: '6px 12px',
                      borderRadius: 10,
                      background: 'rgba(255,255,255,0.07)',
                    }}
                  >
                    <MaterialIcon name="search" size={17} />
                    <input
                      value={pickerSearch}
                      onChange={(e) => setPickerSearch(e.target.value)}
                      placeholder="搜索资源"
                      style={{
                        flex: 1,
                        background: 'transparent',
                        border: 'none',
                        outline: 'none',
                        color: '#fff',
                        fontSize: 13,
                      }}
                    />
                  </div>
                  <span style={{ fontSize: 12, color: 'rgba(255,255,255,0.6)', padding: '0 8px' }}>
                    最近 ▾
                  </span>
                </div>

                <div
                  style={{
                    flex: 1,
                    overflowY: 'auto',
                    display: 'grid',
                    gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
                    gap: 10,
                    alignContent: 'start',
                  }}
                >
                  {pickerFilteredAssets.map((a) => {
                    const isFocused = activePickerPreview?.id === a.id;
                    return (
                      <div
                        key={a.id}
                        onClick={() => setPickerPreviewId(a.id)}
                        style={{
                          borderRadius: 12,
                          overflow: 'hidden',
                          border: isFocused
                            ? '2px solid #fff'
                            : '1px solid rgba(255,255,255,0.1)',
                          cursor: 'pointer',
                          aspectRatio: '1 / 1',
                          position: 'relative',
                        }}
                      >
                        <img
                          src={a.thumbnailUrl}
                          alt={a.title}
                          style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                        />
                        <div
                          style={{
                            position: 'absolute',
                            inset: 'auto 0 0 0',
                            padding: '14px 8px 6px',
                            background: 'linear-gradient(transparent, rgba(0,0,0,0.75))',
                            fontSize: 11,
                            whiteSpace: 'nowrap',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                          }}
                        >
                          {a.title}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Right Live Preview */}
              <div
                style={{
                  width: 240,
                  borderLeft: '1px solid rgba(255,255,255,0.08)',
                  padding: 16,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 12,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span style={{ fontSize: 13, fontWeight: 500 }}>预览</span>
                  <button
                    type="button"
                    className="mini-icon-btn"
                    onClick={() => setPickerOpen(null)}
                  >
                    <MaterialIcon name="close" size={18} />
                  </button>
                </div>
                {activePickerPreview ? (
                  <>
                    <div
                      style={{
                        flex: 1,
                        minHeight: 0,
                        borderRadius: 14,
                        overflow: 'hidden',
                        background: '#131314',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                      }}
                    >
                      <img
                        src={activePickerPreview.thumbnailUrl}
                        alt={activePickerPreview.title}
                        style={{ maxWidth: '100%', maxHeight: '100%', objectFit: 'contain' }}
                      />
                    </div>
                    <div style={{ fontSize: 13, fontWeight: 500 }}>{activePickerPreview.title}</div>
                    <button
                      type="button"
                      className="editor-primary-pill"
                      style={{ justifyContent: 'center', width: '100%' }}
                      onClick={() => {
                        if (pickerOpen === 'startFrame') onSetStartFrame(activePickerPreview.id);
                        else if (pickerOpen === 'endFrame') onSetEndFrame(activePickerPreview.id);
                        else onAddAttachments([activePickerPreview.id]);
                        setPickerOpen(null);
                      }}
                    >
                      {pickerOpen === 'startFrame'
                        ? '设为开始帧'
                        : pickerOpen === 'endFrame'
                        ? '设为结束帧'
                        : '添加到提示'}
                    </button>
                  </>
                ) : (
                  <div style={{ color: 'rgba(255,255,255,0.5)', fontSize: 13 }}>暂无匹配素材</div>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </>
  );
};
