import React, { useEffect, useRef, useState } from 'react';
import { MCP_TOOLS_CATALOG } from '../services/forgeAdapter';
import type {
  AgentConfig,
  AgentMessage,
  AgentSession,
  AgentToolCall,
  MediaAsset,
  ServerInstance,
  TrainingJob,
} from '../types/flow';
import { MaterialIcon } from './MaterialIcon';
import { FilterSelect } from './FilterSelect';

interface AgentSidebarProps {
  config: AgentConfig;
  sessions: AgentSession[];
  activeSessionId: string;
  selectedIds: string[];
  allAssets: MediaAsset[];
  servers: ServerInstance[];
  trainingJobs: TrainingJob[];
  onChange: (next: AgentConfig) => void;
  onSelectSession: (id: string) => void;
  onCreateSession: () => void;
  onUpdateModel: (sessionId: string, model: string) => void;
  onAppendMessage: (sessionId: string, msg: AgentMessage) => void;
  onUpdateMessage: (sessionId: string, msgId: string, patch: Partial<AgentMessage>) => void;
  onSendMessage?: (sessionId: string, text: string) => Promise<unknown>;
  onRunAgentPrompt: (goal: string) => void;
  onAgentUpscale: (ids: string[]) => number;
  onAgentCaption: (ids: string[]) => number;
  onAgentToggleModal: () => string;
  onAgentOpenPushTrain: () => void;
}

export const AgentSidebar: React.FC<AgentSidebarProps> = ({
  config,
  sessions,
  activeSessionId,
  selectedIds,
  allAssets,
  servers,
  trainingJobs,
  onChange,
  onSelectSession,
  onCreateSession,
  onUpdateModel,
  onAppendMessage,
  onUpdateMessage,
  onSendMessage,
  onRunAgentPrompt,
  onAgentUpscale,
  onAgentCaption,
  onAgentToggleModal,
  onAgentOpenPushTrain,
}) => {
  const [newMemory, setNewMemory] = useState('');
  const [addingMemory, setAddingMemory] = useState(false);
  const [agentGoal, setAgentGoal] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [expandedBlocks, setExpandedBlocks] = useState<Record<string, boolean>>({});
  const resizeRef = useRef<{ x: number; w: number } | null>(null);
  const streamTimerRef = useRef<number | null>(null);
  const scrollEndRef = useRef<HTMLDivElement>(null);

  const activeSession =
    sessions.find((s) => s.id === activeSessionId) || sessions[0];

  useEffect(() => {
    scrollEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [activeSession?.messages.length, streaming]);

  useEffect(() => {
    return () => {
      if (streamTimerRef.current) window.clearTimeout(streamTimerRef.current);
    };
  }, []);

  if (!config.sidebarOpen || !activeSession) return null;

  const handleResizeDown = (e: React.PointerEvent) => {
    e.preventDefault();
    resizeRef.current = { x: e.clientX, w: config.sidebarWidth };
    const onMove = (ev: PointerEvent) => {
      if (!resizeRef.current) return;
      const nextW = Math.max(
        290,
        Math.min(480, resizeRef.current.w + (resizeRef.current.x - ev.clientX))
      );
      onChange({ ...config, sidebarWidth: nextW });
    };
    const onUp = () => {
      resizeRef.current = null;
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  };

  const slashQuery = agentGoal.startsWith('/?') ? agentGoal.slice(2).trim().toLowerCase() : null;
  const filteredMcpTools =
    slashQuery !== null
      ? MCP_TOOLS_CATALOG.filter(
          (t) =>
            t.name.toLowerCase().includes(slashQuery) ||
            t.description.toLowerCase().includes(slashQuery)
        )
      : [];

  const stopStreaming = () => {
    if (streamTimerRef.current) {
      window.clearTimeout(streamTimerRef.current);
      streamTimerRef.current = null;
    }
    setStreaming(false);
  };

  const handleSend = () => {
    const q = agentGoal.trim();
    if (!q || streaming) return;
    setAgentGoal('');

    if (onSendMessage) {
      setStreaming(true);
      onSendMessage(activeSession.id, q).finally(() => {
        setStreaming(false);
      });
      return;
    }

    const userMsg: AgentMessage = {
      id: `u-${Date.now()}`,
      role: 'user',
      text: q,
      createdAt: Date.now(),
    };
    onAppendMessage(activeSession.id, userMsg);

    const agentMsgId = `a-${Date.now() + 1}`;
    const lower = q.toLowerCase();

    let toolCall: AgentToolCall = {
      id: `tc-${Date.now()}`,
      tool: 'ldp_dataset_status',
      argsSummary: `{ selected: ${selectedIds.length} }`,
      status: 'running',
      resultSummary: '',
    };
    let thinking = '正在读取当前工作区选中素材、服务器健康度与数据集配置…';
    let finalReply = '';

    if (lower.includes('放大') || lower.includes('upscale')) {
      const targetIds =
        selectedIds.length > 0
          ? selectedIds
          : allAssets.filter((a) => a.kind === 'image' && !a.upscaled).map((a) => a.id).slice(0, 3);
      toolCall = {
        id: `tc-${Date.now()}`,
        tool: 'ldp_upscale_batch',
        argsSummary: `{ files: ${targetIds.length}, engine: "SeedVR2-T4" }`,
        status: 'running',
        resultSummary: '',
      };
      thinking = `检测到 ${targetIds.length} 张待放大图片，准备调度 ComfyUI SeedVR2 进行 2x 高清放大（保留原图）。`;
      const dispatched = onAgentUpscale(targetIds);
      toolCall.resultSummary = `已派发 ${dispatched} 张图片至 SeedVR2 队列`;
      finalReply = `已通过 MCP \`ldp_upscale_batch\` 为 ${dispatched} 张图片启动 SeedVR2 高清放大，卡片上会显示绿色流光进度并自动写入 \`HR\` 标记。`;
    } else if (lower.includes('打标') || lower.includes('caption')) {
      const targetIds =
        selectedIds.length > 0
          ? selectedIds
          : allAssets.filter(
              (a) =>
                a.kind === 'image' &&
                !Boolean((a.description || '').trim())
            ).map((a) => a.id);
      toolCall = {
        id: `tc-${Date.now()}`,
        tool: 'ldp_caption_batch',
        argsSummary: `{ files: ${targetIds.length}, backend: "JoyCaption Metal" }`,
        status: 'running',
        resultSummary: '',
      };
      thinking = `识别到 ${targetIds.length} 张目标图片，调用本机 JoyCaption Beta One (Metal) 逐张推理并实时回填。`;
      const dispatched = onAgentCaption(targetIds);
      toolCall.resultSummary = `已触发 ${dispatched} 张图片打标任务`;
      finalReply = `已调用 \`ldp_caption_batch\` 为 ${dispatched} 张图片执行 AI 打标，完成后会自动高亮 \`已打标\` 徽章。`;
    } else if (lower.includes('唤醒') || lower.includes('modal') || lower.includes('启动服务器')) {
      toolCall = {
        id: `tc-${Date.now()}`,
        tool: 'studio_modal_control',
        argsSummary: `{ action: "toggle_or_wake", gpu: "L40S" }`,
        status: 'running',
        resultSummary: '',
      };
      thinking = '正在检查 Modal · modal-fizgig 容器状态并切换远端 GPU 生命周期…';
      const statusMsg = onAgentToggleModal();
      toolCall.resultSummary = statusMsg;
      finalReply = `已执行 \`studio_modal_control\`：${statusMsg}。`;
    } else if (lower.includes('推送') || lower.includes('训练') || lower.includes('train')) {
      toolCall = {
        id: `tc-${Date.now()}`,
        tool: 'studio_train_enqueue',
        argsSummary: `{ dataset: "test", low_res_test: true }`,
        status: 'running',
        resultSummary: '',
      };
      thinking = '训练推送涉及算力与测试门禁，为你打开数据集推送训练确认面板…';
      onAgentOpenPushTrain();
      toolCall.resultSummary = '已打开推送训练参数确认弹窗';
      finalReply =
        '已为你准备好 `test` 数据集的训练就绪度检查并打开「推送训练」确认面板，确认 LoRA 参数与 0.25 MP 测试开关后即可入队。';
    } else if (lower.includes('状态') || lower.includes('服务器') || lower.includes('检查') || lower.includes('status')) {
      const hrCount = allAssets.filter((a) => a.upscaled).length;
      const capCount = allAssets.filter((a) =>
        Boolean((a.description || '').trim())
      ).length;
      const onlineCount = servers.filter((s) => s.status === 'online').length;
      const activeJobs = trainingJobs.filter(
        (j) => j.phase !== 'completed' && j.phase !== 'stopped'
      ).length;
      toolCall.resultSummary = `assets=${allAssets.length}, HR=${hrCount}, captioned=${capCount}, servers=${onlineCount}/${servers.length}`;
      finalReply = `当前工作区状态汇总：\n• 媒体资产：共 ${allAssets.length} 项（已放大 HR ${hrCount} 项 · 已打标 ${capCount} 项）\n• 训练与推理节点：${onlineCount}/${servers.length} 在线\n• 训练队列：${trainingJobs.length} 个任务（运行中/待确认 ${activeJobs} 个）`;
    } else {
      toolCall = {
        id: `tc-${Date.now()}`,
        tool: 'flow_creative_planner',
        argsSummary: `{ mode: "${config.defaultMode}", confirm: "${config.confirmBeforeGenerate}" }`,
        status: 'running',
        resultSummary: '分镜与参考策略规划完成',
      };
      if (config.confirmBeforeGenerate === 'never') {
        onRunAgentPrompt(q);
        finalReply = `已直接为你调度「${q}」至主画布生成队列。`;
      } else {
        finalReply = `已为你规划方向「${q}」（模型：${
          config.defaultMode === 'image' ? 'Flux.1 Dev' : 'Wan 2.1'
        }），点击下方「立即生成」即可开始。`;
      }
    }

    setStreaming(true);
    onAppendMessage(activeSession.id, {
      id: agentMsgId,
      role: 'agent',
      text: '正在思考并调用工具…',
      thinking,
      toolCalls: [toolCall],
      createdAt: Date.now() + 1,
    });

    streamTimerRef.current = window.setTimeout(() => {
      onUpdateMessage(activeSession.id, agentMsgId, {
        text: finalReply,
        toolCalls: [{ ...toolCall, status: 'done' }],
      });
      setStreaming(false);
      streamTimerRef.current = null;
    }, 650);
  };

  return (
    <aside
      className="agent-docked-panel"
      style={{ width: `${config.sidebarWidth}px` }}
      aria-label="全局 Pi Agent 侧边栏"
    >
      <div className="panel-resize-handle-left" onPointerDown={handleResizeDown} />

      {/* Top Header with Session & Model Controls */}
      <div
        style={{
          padding: '12px 14px',
          borderBottom: '1px solid rgba(255,255,255,0.08)',
          display: 'flex',
          flexDirection: 'column',
          gap: 8,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
            <MaterialIcon name="auto_awesome" size={18} filled style={{ color: '#a8c7fa' }} />
            <span style={{ fontFamily: 'var(--font-display)', fontSize: 15, fontWeight: 500 }}>
              Pi 全局 Agent
            </span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
            <button
              type="button"
              className="mini-icon-btn"
              title="新建对话"
              onClick={onCreateSession}
            >
              <MaterialIcon name="add_comment" size={17} />
            </button>
            <button
              type="button"
              className="mini-icon-btn"
              title="Agent 参数与记忆"
              onClick={() => setShowSettings((v) => !v)}
            >
              <MaterialIcon name="tune" size={17} />
            </button>
            <button
              type="button"
              className="mini-icon-btn"
              onClick={() => onChange({ ...config, sidebarOpen: false })}
              title="关闭侧边栏"
            >
              <MaterialIcon name="close" size={18} />
            </button>
          </div>
        </div>

        {/* Session & Model Switcher */}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
          <FilterSelect
            className="compact"
            ariaLabel="切换 Agent 会话"
            value={activeSession.id}
            onChange={(value) => onSelectSession(value)}
            options={sessions.map((s) => ({ value: s.id, label: s.title }))}
          />

          <FilterSelect
            className="compact"
            ariaLabel="选择 Agent 模型"
            value={activeSession.model}
            onChange={(value) => onUpdateModel(activeSession.id, value)}
            options={[
              { value: 'Gemini 2.5 Pro', label: 'Gemini 2.5 Pro' },
              { value: 'Claude Sonnet 4', label: 'Claude Sonnet 4' },
              { value: 'GPT-4o (兼容)', label: 'GPT-4o (兼容)' },
            ]}
          />
        </div>
      </div>

      <div
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: 14,
          display: 'flex',
          flexDirection: 'column',
          gap: 14,
        }}
      >
        {/* Collapsible Agent Settings & Memory */}
        {showSettings && (
          <div
            style={{
              padding: 12,
              borderRadius: 14,
              background: 'rgba(255,255,255,0.04)',
              border: '1px solid rgba(255,255,255,0.09)',
              display: 'flex',
              flexDirection: 'column',
              gap: 12,
            }}
          >
            <div>
              <div style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.6)', marginBottom: 5 }}>
                生成前先确认
              </div>
              <div className="segmented-group" style={{ gridTemplateColumns: '1fr 1fr' }}>
                <button
                  type="button"
                  className={`segmented-btn ${config.confirmBeforeGenerate === 'always' ? 'active' : ''}`}
                  onClick={() => onChange({ ...config, confirmBeforeGenerate: 'always' })}
                >
                  始终
                </button>
                <button
                  type="button"
                  className={`segmented-btn ${config.confirmBeforeGenerate === 'never' ? 'active' : ''}`}
                  onClick={() => onChange({ ...config, confirmBeforeGenerate: 'never' })}
                >
                  永不
                </button>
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
                <span style={{ fontSize: 11.5, color: 'rgba(255,255,255,0.6)' }}>记忆</span>
                <button
                  type="button"
                  style={{ fontSize: 11.5, color: '#a8c7fa' }}
                  onClick={() => setAddingMemory(true)}
                >
                  + 新增
                </button>
              </div>
              {addingMemory && (
                <div style={{ display: 'flex', gap: 6, marginBottom: 6 }}>
                  <input
                    autoFocus
                    value={newMemory}
                    onChange={(e) => setNewMemory(e.target.value)}
                    placeholder="输入风格或数据集记忆…"
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && newMemory.trim()) {
                        onChange({ ...config, memories: [...config.memories, newMemory.trim()] });
                        setNewMemory('');
                        setAddingMemory(false);
                      }
                    }}
                    style={{
                      flex: 1,
                      padding: '5px 8px',
                      borderRadius: 8,
                      border: '1px solid rgba(255,255,255,0.18)',
                      background: '#131314',
                      color: '#fff',
                      fontSize: 11.5,
                    }}
                  />
                  <button
                    type="button"
                    className="editor-primary-pill"
                    style={{ height: 28, padding: '0 10px', fontSize: 11 }}
                    onClick={() => {
                      if (newMemory.trim()) {
                        onChange({ ...config, memories: [...config.memories, newMemory.trim()] });
                        setNewMemory('');
                      }
                      setAddingMemory(false);
                    }}
                  >
                    保存
                  </button>
                </div>
              )}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                {config.memories.map((mem, idx) => (
                  <div
                    key={idx}
                    style={{
                      padding: '6px 8px',
                      borderRadius: 8,
                      background: 'rgba(255,255,255,0.05)',
                      fontSize: 11.5,
                      display: 'flex',
                      justifyContent: 'space-between',
                      gap: 6,
                    }}
                  >
                    <span>{mem}</span>
                    <button
                      type="button"
                      className="mini-icon-btn"
                      style={{ width: 18, height: 18 }}
                      onClick={() =>
                        onChange({
                          ...config,
                          memories: config.memories.filter((_, i) => i !== idx),
                        })
                      }
                    >
                      <MaterialIcon name="close" size={12} />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}

        {/* Messages */}
        {activeSession.messages.map((m, i) => {
          const blockOpen = expandedBlocks[m.id] ?? false;
          return (
            <div
              key={m.id}
              style={{
                alignSelf: m.role === 'user' ? 'flex-end' : 'flex-start',
                maxWidth: '94%',
                padding: '10px 12px',
                borderRadius: 14,
                background:
                  m.role === 'user' ? 'rgba(168,199,250,0.18)' : 'rgba(255,255,255,0.06)',
                fontSize: 12.5,
                lineHeight: '18px',
                color: 'rgba(255,255,255,0.92)',
              }}
            >
              {m.role === 'agent' && (m.thinking || (m.toolCalls && m.toolCalls.length > 0)) && (
                <div style={{ marginBottom: 6 }}>
                  <button
                    type="button"
                    style={{
                      fontSize: 11,
                      color: 'rgba(255,255,255,0.62)',
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 4,
                      marginBottom: blockOpen ? 6 : 0,
                    }}
                    onClick={() =>
                      setExpandedBlocks((prev) => ({ ...prev, [m.id]: !blockOpen }))
                    }
                  >
                    <MaterialIcon
                      name={blockOpen ? 'expand_more' : 'chevron_right'}
                      size={15}
                    />
                    <span>
                      执行过程 ({m.toolCalls?.length || 0} 次 MCP 工具调用)
                    </span>
                  </button>

                  {blockOpen && (
                    <div>
                      {m.thinking && <div className="agent-thinking-box">{m.thinking}</div>}
                      {m.toolCalls?.map((tc) => (
                        <div key={tc.id} className="agent-tool-card">
                          <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                            <strong style={{ color: '#34d399' }}>{tc.tool}</strong>
                            <span>{tc.status === 'running' ? '运行中…' : '✓ 完成'}</span>
                          </div>
                          <div style={{ color: 'rgba(255,255,255,0.6)' }}>{tc.argsSummary}</div>
                          {tc.resultSummary && <div>{tc.resultSummary}</div>}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              <div style={{ whiteSpace: 'pre-line' }}>{m.text}</div>

              {m.role === 'agent' &&
                i > 0 &&
                config.confirmBeforeGenerate === 'always' &&
                !m.toolCalls?.[0]?.tool.startsWith('ldp_') &&
                !m.toolCalls?.[0]?.tool.startsWith('studio_') && (
                  <div style={{ marginTop: 8 }}>
                    <button
                      type="button"
                      className="editor-primary-pill"
                      style={{ height: 26, padding: '0 12px', fontSize: 11 }}
                      onClick={() =>
                        onRunAgentPrompt(activeSession.messages[i - 1]?.text || '智能体创作')
                      }
                    >
                      立即生成
                    </button>
                  </div>
                )}
            </div>
          );
        })}
        <div ref={scrollEndRef} />
      </div>

      {/* Quick Action Chips */}
      <div
        style={{
          padding: '6px 12px 0',
          display: 'flex',
          gap: 6,
          overflowX: 'auto',
          flexShrink: 0,
        }}
      >
        {[
          { label: '/? 工具清单', text: '/?' },
          { label: '放大选中图', text: '使用 SeedVR2 放大当前选中的图片' },
          { label: '批量打标', text: '为当前所有未打标图片执行 AI 批量打标' },
          { label: '检查状态', text: '检查当前数据集与服务器状态' },
        ].map((chip) => (
          <button
            key={chip.label}
            type="button"
            style={{
              height: 24,
              padding: '0 9px',
              borderRadius: 999,
              background: 'rgba(255,255,255,0.07)',
              fontSize: 11,
              whiteSpace: 'nowrap',
              color: 'rgba(255,255,255,0.8)',
            }}
            onClick={() => setAgentGoal(chip.text)}
          >
            {chip.label}
          </button>
        ))}
      </div>

      {/* Sidebar Input + /? MCP Tool Palette */}
      <div
        style={{
          padding: 12,
          borderTop: '1px solid rgba(255,255,255,0.08)',
          display: 'flex',
          gap: 8,
          position: 'relative',
        }}
      >
        {slashQuery !== null && (
          <div className="mcp-slash-popover" role="listbox" aria-label="MCP 工具清单">
            <div style={{ fontSize: 11, color: 'rgba(255,255,255,0.55)', padding: '4px 8px' }}>
              latent-forge MCP 工具（点击插入指令）
            </div>
            {filteredMcpTools.map((tool) => (
              <button
                key={tool.name}
                type="button"
                className="menu-item-btn"
                style={{ flexDirection: 'column', alignItems: 'flex-start', gap: 2 }}
                onClick={() => setAgentGoal(tool.examplePrompt)}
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

        <input
          value={agentGoal}
          onChange={(e) => setAgentGoal(e.target.value)}
          placeholder="输入指令或 /? 查看 MCP 工具…"
          onKeyDown={(e) => e.key === 'Enter' && handleSend()}
          style={{
            flex: 1,
            height: 36,
            padding: '0 12px',
            borderRadius: 999,
            border: '1px solid rgba(255,255,255,0.14)',
            background: '#202124',
            color: '#fff',
            fontSize: 12.5,
            outline: 'none',
          }}
        />
        {streaming ? (
          <button
            type="button"
            className="prompt-submit-btn ready"
            style={{ background: '#f28b82' }}
            title="停止"
            onClick={stopStreaming}
          >
            <MaterialIcon name="stop" size={16} />
          </button>
        ) : (
          <button
            type="button"
            className={`prompt-submit-btn ${agentGoal.trim() ? 'ready' : ''}`}
            onClick={handleSend}
          >
            <MaterialIcon name="arrow_forward" size={16} />
          </button>
        )}
      </div>
    </aside>
  );
};
