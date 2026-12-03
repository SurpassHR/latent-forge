import { useEffect, useMemo, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type {
  AgentAssistantMessage,
  AgentCommandMessage,
  AgentContext,
  AgentErrorMessage,
  AgentMcpTool,
  AgentMessage,
  AgentNoticeMessage,
  AgentSession,
  AgentThinkingMessage,
  AgentToolMessage,
} from '../api/types';
import { useAgentMcp, useAgentSession, useAgentStatus, useAgentStream } from '../api/hooks';
import { StudioApiError } from '../api/client';
import { useStudioSource } from '../app/DataSourceContext';
import { queryKeys } from '../app/query';
import { useWorkspaceNavigate } from '../app/useWorkspaceNavigate';
import { openWorkspaceSettings } from '../app/workspaceSettings';
import { usePreviewMode } from '../app/PreviewContext';
import {
  agentSessionIdFromPath,
  FOCUS_AGENT_INPUT_EVENT,
  isAgentPagePath,
} from '../app/workspaceRoutes';
import { useAgentStore } from '../store/agent';
import { Badge, Icon } from '@xmsthc/studio-ui';
import styles from './AgentPanel.module.css';

interface AgentPanelError {
  message: string;
  code?: string;
  suggestions?: string[];
}

const MCP_GROUPS = [
  ['ldp', '数据流水线（ldp_*）'],
  ['studio', 'Studio 编排（studio_*）'],
  ['other', '其他工具'],
] as const;

function panelErrorFrom(error: unknown, fallback: string): AgentPanelError {
  if (error instanceof StudioApiError) {
    return {
      message: error.message || fallback,
      code: String(error.payload.code || ''),
      suggestions: Array.isArray(error.payload.suggestions)
        ? error.payload.suggestions.map(String) : [],
    };
  }
  return { message: error instanceof Error ? error.message : fallback };
}

function contextFromLocation(location: ReturnType<typeof useLocation>, preview: boolean): AgentContext {
  const parts = location.pathname.split('/').filter(Boolean);
  const offset = preview && parts[0] === 'preview' ? 1 : 0;
  const project = parts[offset] === 'project' && parts[offset + 1]
    ? decodeURIComponent(parts[offset + 1])
    : undefined;
  const stage = parts[offset] === 'project' ? parts[offset + 2] : parts[offset];
  return { route: location.pathname + location.search, project, stage, preview };
}

function turnMessages(session: AgentSession | null): AgentMessage[] {
  const messages = session?.messages ?? [];
  let lastUser = -1;
  messages.forEach((message, index) => {
    if (message.role === 'user') lastUser = index;
  });
  return lastUser >= 0 ? messages.slice(lastUser + 1) : [];
}

function lastAssistant(messages: AgentMessage[]): AgentAssistantMessage | undefined {
  return [...messages].reverse().find((message): message is AgentAssistantMessage => (
    message.role === 'assistant'
  ));
}

function lastError(messages: AgentMessage[]): AgentErrorMessage | undefined {
  return [...messages].reverse().find((message): message is AgentErrorMessage => (
    message.role === 'error'
  ));
}

function activityMessages(messages: AgentMessage[]): Array<
  AgentThinkingMessage | AgentToolMessage | AgentCommandMessage | AgentNoticeMessage
> {
  return messages.filter((message): message is AgentThinkingMessage | AgentToolMessage | AgentCommandMessage | AgentNoticeMessage => (
    message.role === 'thinking' || message.role === 'tool' || message.role === 'command' || message.role === 'notice'
  ));
}

function toolStatusLabel(status: string) {
  if (status === 'completed') return '完成';
  if (status === 'failed') return '失败';
  if (status === 'in_progress') return '执行中';
  return status || '已记录';
}

function thinkingStatusLabel(status: string) {
  if (status === 'completed') return '已完成';
  if (status === 'failed') return '已中断';
  if (status === 'in_progress') return '思考中';
  return status || '已记录';
}

function activityLabelFor(messages: AgentMessage[], running: boolean) {
  if (!running) return '';
  const liveTool = [...messages].reverse().find((message): message is AgentToolMessage => (
    message.role === 'tool' && message.status === 'in_progress'
  ));
  if (liveTool) return `正在调用 ${liveTool.tool}`;
  const latest = messages[messages.length - 1];
  if (latest?.role === 'thinking') {
    return latest.status === 'in_progress' ? '正在思考…' : '思考完成，继续处理…';
  }
  if (latest?.role === 'command') return '正在执行命令…';
  if (latest?.role === 'assistant') return '正在整理结果…';
  if (latest?.role === 'tool') return `${latest.tool} 已完成，继续处理…`;
  return 'Agent 正在思考…';
}

function formatTime(ts: number) {
  return new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit' }).format(new Date(ts * 1000));
}

export function AgentPanel({ projectName, stage }: { projectName?: string; stage?: string } = {}) {
  const open = useAgentStore((state) => state.open);
  const setOpen = useAgentStore((state) => state.setOpen);
  const source = useStudioSource();
  const client = useQueryClient();
  const navigate = useWorkspaceNavigate();
  const location = useLocation();
  const preview = usePreviewMode();
  const context = useMemo(() => contextFromLocation(location, preview), [location, preview]);
  const agentPage = isAgentPagePath(location.pathname);
  const routeSessionId = agentSessionIdFromPath(location.pathname, preview);
  const effectiveProject = projectName ?? context.project;
  const effectiveStage = stage ?? context.stage ?? 'library';

  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [panelError, setPanelError] = useState<AgentPanelError | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [dismissedSummary, setDismissedSummary] = useState<string | null>(null);
  const [closing, setClosing] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const leaveTimer = useRef<number | null>(null);
  const closeTimer = useRef<number | null>(null);
  const wasOpen = useRef(open);

  const effectiveSessionId = agentPage ? routeSessionId : activeSessionId;
  const statusQuery = useAgentStatus(agentPage || open || hovered || focused);
  const sessionQuery = useAgentSession(effectiveSessionId);
  const session = sessionQuery.data ?? null;
  const running = session?.status === 'running' || sending;
  const expanded = agentPage || open || hovered || focused || running || closing;

  useAgentStream(expanded ? effectiveSessionId : null, (message) => {
    setPanelError({ message });
  });

  const runtimeModel = session?.runtime_model || statusQuery.data?.model || null;
  const modelLabel = runtimeModel?.model_name
    || (runtimeModel ? `${runtimeModel.provider_id}/${runtimeModel.model_id}` : 'Pi 默认模型');
  const available = statusQuery.data?.available ?? true;
  const historyOnly = Boolean(agentPage && session && !session.context_available);
  const sessionLoading = Boolean(agentPage && routeSessionId && sessionQuery.isLoading);
  const sessionMissing = Boolean(
    agentPage && routeSessionId && !sessionQuery.isLoading && !session,
  );
  const inputUnavailable = !available || historyOnly || sessionLoading || sessionMissing;
  const mcpQuery = input.trimStart().startsWith('/?')
    ? input.trimStart().slice(2).trim()
    : null;
  const mcpHelpOpen = mcpQuery !== null;
  const mcpQueryResult = useAgentMcp(expanded && mcpHelpOpen);
  const mcpTools = useMemo(() => {
    const tools = mcpQueryResult.data?.tools ?? [];
    const needle = (mcpQuery || '').toLowerCase();
    return needle
      ? tools.filter((tool) => `${tool.name} ${tool.description}`.toLowerCase().includes(needle))
      : tools;
  }, [mcpQuery, mcpQueryResult.data]);
  const mcpGroups = useMemo(() => MCP_GROUPS.map(([id, label]) => ({
    id,
    label,
    tools: mcpTools.filter((tool) => tool.group === id),
  })).filter((group) => group.tools.length > 0), [mcpTools]);

  const turn = useMemo(() => turnMessages(session), [session]);
  const summary = lastAssistant(turn);
  const summaryError = lastError(turn);
  const activity = activityMessages(turn);
  const summaryId = summary?.id ?? summaryError?.id ?? '';
  const showSummary = !agentPage && !mcpHelpOpen && !running && !closing && Boolean(summary || summaryError)
    && dismissedSummary !== summaryId;
  const activityLabel = activityLabelFor(turn, running);

  const clearLeaveTimer = () => {
    if (leaveTimer.current !== null) {
      window.clearTimeout(leaveTimer.current);
      leaveTimer.current = null;
    }
  };

  const clearCloseTimer = () => {
    if (closeTimer.current !== null) {
      window.clearTimeout(closeTimer.current);
      closeTimer.current = null;
    }
  };

  const beginClosing = () => {
    clearCloseTimer();
    setClosing(true);
    closeTimer.current = window.setTimeout(() => {
      setClosing(false);
      closeTimer.current = null;
    }, 460);
  };

  const collapse = () => {
    if (agentPage || running || closing) return;
    clearLeaveTimer();
    setHovered(false);
    setFocused(false);
    setOpen(false);
    setMenuOpen(false);
    setDetailsOpen(false);
    beginClosing();
  };

  const scheduleCollapse = () => {
    clearLeaveTimer();
    if (agentPage || running) {
      setHovered(false);
      return;
    }
    leaveTimer.current = window.setTimeout(() => {
      setHovered(false);
      setMenuOpen(false);
      if (!focused) collapse();
    }, 220);
  };

  useEffect(() => () => {
    clearLeaveTimer();
    clearCloseTimer();
  }, []);

  useEffect(() => {
    if (agentPage) {
      wasOpen.current = open;
      return;
    }
    if (wasOpen.current && !open) {
      setHovered(false);
      setFocused(false);
      setMenuOpen(false);
      setDetailsOpen(false);
      if (!running) beginClosing();
    }
    wasOpen.current = open;
  }, [agentPage, open, running]);

  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => inputRef.current?.focus(), 70);
    return () => window.clearTimeout(timer);
  }, [open]);

  useEffect(() => {
    if (!agentPage) return;
    clearCloseTimer();
    setClosing(false);
    setActiveSessionId(routeSessionId);
    setInput('');
    setPanelError(null);
    setMenuOpen(false);
    setDetailsOpen(false);
    setDismissedSummary(null);
  }, [agentPage, routeSessionId]);

  useEffect(() => {
    const focus = () => inputRef.current?.focus();
    window.addEventListener(FOCUS_AGENT_INPUT_EVENT, focus);
    return () => window.removeEventListener(FOCUS_AGENT_INPUT_EVENT, focus);
  }, []);

  useEffect(() => {
    if (!expanded) return;
    const onPointerDown = (event: PointerEvent) => {
      if (rootRef.current?.contains(event.target as Node)) return;
      if (agentPage) {
        setMenuOpen(false);
        setDetailsOpen(false);
        return;
      }
      if (running) return;
      collapse();
    };
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [agentPage, expanded, running, setOpen]);

  useEffect(() => {
    if (!expanded || agentPage || !hovered || focused || running) return;
    const onPointerMove = (event: PointerEvent) => {
      const rect = rootRef.current?.getBoundingClientRect();
      if (!rect) return;
      const outside = event.clientX < rect.left || event.clientX > rect.right
        || event.clientY < rect.top || event.clientY > rect.bottom;
      if (!outside) return;
      collapse();
    };
    document.addEventListener('pointermove', onPointerMove);
    return () => document.removeEventListener('pointermove', onPointerMove);
  }, [agentPage, expanded, focused, hovered, running, setOpen]);

  useEffect(() => {
    if (!expanded) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      if (menuOpen) {
        setMenuOpen(false);
        return;
      }
      if (agentPage) {
        setDetailsOpen(false);
        return;
      }
      if (running) return;
      setDetailsOpen(false);
      collapse();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [agentPage, expanded, menuOpen, running]);

  useEffect(() => {
    if (!sessionQuery.isError || !effectiveSessionId) return;
    setPanelError(panelErrorFrom(sessionQuery.error, '读取快速对话失败'));
    if (!agentPage) setActiveSessionId(null);
  }, [agentPage, effectiveSessionId, sessionQuery.error, sessionQuery.isError]);

  const openDock = () => {
    clearLeaveTimer();
    clearCloseTimer();
    setClosing(false);
    setOpen(true);
    setHovered(true);
    window.setTimeout(() => inputRef.current?.focus(), 40);
  };

  const newConversation = () => {
    if (running) return;
    clearCloseTimer();
    setClosing(false);
    setActiveSessionId(null);
    setInput('');
    setPanelError(null);
    setDismissedSummary(null);
    setDetailsOpen(false);
    setMenuOpen(false);
    setOpen(true);
    setHovered(true);
    if (agentPage) navigate('/agent');
    window.setTimeout(() => inputRef.current?.focus(), 40);
  };

  const send = async (textOverride?: string) => {
    const message = (textOverride ?? input).trim();
    if (!message || sending || running || inputUnavailable || mcpHelpOpen) return;
    setSending(true);
    setPanelError(null);
    setDismissedSummary(null);
    setDetailsOpen(false);
    setMenuOpen(false);
    clearCloseTimer();
    setClosing(false);
    setOpen(true);
    try {
      let targetId = effectiveSessionId;
      if (!targetId) {
        const created = await source.createAgentSession(context);
        targetId = created.id;
        setActiveSessionId(targetId);
        client.setQueryData(queryKeys.agentSession(targetId), created);
        await client.invalidateQueries({ queryKey: queryKeys.agentSessions });
        if (agentPage) navigate(`/agent/${encodeURIComponent(targetId)}`);
      }
      const runningSession = await source.sendAgentMessage(targetId, message, context);
      client.setQueryData(queryKeys.agentSession(targetId), runningSession);
      setInput('');
    } catch (error) {
      setPanelError(panelErrorFrom(error, 'Agent 消息发送失败'));
    } finally {
      setSending(false);
    }
  };

  const stop = async () => {
    if (!effectiveSessionId || stopping) return;
    setStopping(true);
    try {
      const stopped = await source.cancelAgentTurn(effectiveSessionId);
      client.setQueryData(queryKeys.agentSession(effectiveSessionId), stopped);
    } catch (error) {
      setPanelError(panelErrorFrom(error, '无法停止 Agent'));
    } finally {
      setStopping(false);
    }
  };

  const openSettings = () => {
    setMenuOpen(false);
    setOpen(false);
    openWorkspaceSettings('agent');
  };

  const openFullConversation = () => {
    setMenuOpen(false);
    setOpen(false);
    setHovered(false);
    setFocused(false);
    navigate(effectiveSessionId ? `/agent/${encodeURIComponent(effectiveSessionId)}` : '/agent');
  };

  const composerPlaceholder = historyOnly
    ? '这条对话只能查看历史；请新建对话'
    : sessionMissing
      ? '无法读取当前对话'
      : sessionLoading
        ? '正在读取对话…'
        : available
          ? '描述您想让 agent 完成的任何更改…'
          : 'Agent 当前不可用';

  return (
    <div
      ref={rootRef}
      className={styles.layer}
      onMouseEnter={() => {
        clearLeaveTimer();
        if (closing) {
          clearCloseTimer();
          setClosing(false);
        }
        setHovered(true);
      }}
      onMouseLeave={scheduleCollapse}
      onFocusCapture={() => { clearLeaveTimer(); setFocused(true); }}
      onBlurCapture={(event) => {
        if (event.currentTarget.contains(event.relatedTarget as Node | null)) return;
        setFocused(false);
        if (agentPage) return;
        if (!hovered && !running) collapse();
      }}
    >
      {expanded && showSummary && (
        <section className={styles.reveal} aria-label="Agent 输出" aria-live="polite">
          <div className={styles.revealHead}>
            <span className={styles.summaryMark}><Icon name="sparkles" size={14} /></span>
            <div className={styles.summaryHeading}>
              <span>AGENT SUMMARY</span>
              <strong>{summaryError ? '任务未完成' : 'Agent 总结'}</strong>
            </div>
            <span className={styles.summaryTime}>{formatTime(summary?.ts ?? summaryError?.ts ?? 0)}</span>
            <button
              type="button"
              className={styles.ghostButton}
              onClick={() => setDismissedSummary(summaryId)}
              aria-label="收起 Agent 输出"
            >
              <Icon name="close" size={14} />
            </button>
          </div>
          <div className={styles.revealBody}>
            {summaryError ? (
              <SummaryError message={summaryError} onOpenSettings={openSettings} />
            ) : summary ? (
              <MarkdownText text={summary.text} />
            ) : null}
          </div>
          {(activity.length > 0 || summaryError) && (
            <div className={styles.revealFooter}>
              <button
                type="button"
                className={styles.detailsTrigger}
                onClick={() => setDetailsOpen((value) => !value)}
                aria-expanded={detailsOpen}
              >
                <Icon name="list" size={12} />
                执行过程 · {activity.length} 步
                <Icon name="chevron-down" size={12} className={detailsOpen ? styles.chevronUp : ''} />
              </button>
              <span>快速对话</span>
            </div>
          )}
          {detailsOpen && <ActivityDetails messages={activity} />}
        </section>
      )}

      {expanded && mcpHelpOpen && (
        <section className={styles.mcpHelp} aria-label="MCP 能力" aria-live="polite">
          <div className={styles.mcpHead}>
            <span className={styles.summaryMark}><Icon name="server" size={14} /></span>
            <div className={styles.mcpHeading}>
              <span>MCP CAPABILITIES</span>
              <strong>当前 MCP 能力</strong>
            </div>
            <Badge tone="accent">{mcpTools.length}</Badge>
            <button
              type="button"
              className={styles.ghostButton}
              onClick={() => setInput('')}
              aria-label="关闭 MCP 能力"
            >
              <Icon name="close" size={14} />
            </button>
          </div>
          <div className={styles.mcpBody}>
            {mcpQueryResult.isLoading ? (
              <p className={styles.mcpHint}>正在读取 MCP 工具列表…</p>
            ) : mcpQueryResult.isError ? (
              <p className={styles.mcpHint}>
                无法读取 MCP 能力：{mcpQueryResult.error instanceof Error ? mcpQueryResult.error.message : '请稍后重试'}
              </p>
            ) : (
              <>
                {mcpQueryResult.data?.studio_available === false && (
                  <p className={styles.mcpHint}>
                    Studio 未运行：当前只暴露 ldp_* 工具；启动 Studio 后可加载 studio_* 工具。
                  </p>
                )}
                {mcpGroups.map((group) => (
                  <section className={styles.mcpGroup} key={group.id}>
                    <span className={styles.mcpGroupLabel}>{group.label}</span>
                    {group.tools.map((tool: AgentMcpTool) => (
                      <div className={styles.mcpTool} key={tool.name} title={tool.description}>
                        <code>{tool.name}</code>
                        <p>{tool.description}</p>
                      </div>
                    ))}
                  </section>
                ))}
                {mcpTools.length === 0 && (
                  <p className={styles.mcpHint}>没有匹配的 MCP 工具。</p>
                )}
              </>
            )}
          </div>
          <div className={styles.mcpFoot}>
            <span>输入 /? 查看 · 继续输入筛选 · Enter 不发送</span>
            <span>{mcpQuery ? `筛选：${mcpQuery}` : `${mcpTools.length} 个工具`}</span>
          </div>
        </section>
      )}

      <div
        data-testid="agent-dock"
        data-state={expanded && !closing ? 'open' : closing ? 'closing' : 'closed'}
        className={`${styles.dock} ${expanded && !closing ? styles.dockOpen : ''} ${closing ? styles.dockClosing : ''} ${running ? styles.dockBusy : ''} ${menuOpen && !closing ? styles.dockMenuOpen : ''}`}
      >
        <button
          type="button"
          className={styles.launch}
          onClick={openDock}
          aria-label="打开 Agent 助手"
          aria-expanded={expanded && !closing}
          aria-hidden={expanded && !closing ? true : undefined}
          tabIndex={expanded && !closing ? -1 : 0}
          title="Agent 快速对话"
        >
          <Icon name="sparkles" size={17} />
          {Boolean(summary || summaryError) && dismissedSummary !== summaryId && (
            <span className={styles.launchDot} aria-hidden="true" />
          )}
        </button>
        {expanded && (
          <section
            className={`${styles.composer} ${closing ? styles.composerClosing : ''}`}
            role="region"
            aria-label={agentPage ? 'Agent 持久对话' : 'Agent 快速对话'}
          >
            <div className={styles.composerRow}>
              <button
                type="button"
                className={styles.toolButton}
                onClick={newConversation}
                disabled={running}
                aria-label={agentPage ? '开始新的 Agent 对话' : '开始新的快速对话'}
                title="新对话"
              >
                <Icon name="plus" size={17} />
              </button>
              <button
                type="button"
                className={styles.toolButton}
                onClick={openSettings}
                aria-label="打开 Agent 模型与运行时设置"
                title="Agent 模型与运行时"
              >
                <Icon name="sliders" size={16} />
              </button>

              <div className={styles.field}>
                {running ? (
                  <div className={styles.activityLine} role="status" aria-live="polite">
                    <span className={styles.pulse} aria-hidden="true" />
                    <span className={styles.activityText}>{activityLabel}</span>
                    {activity.length > 0 && <span className={styles.activityCount}>{activity.length} 步</span>}
                    {activity.length > 0 && !agentPage && (
                      <button
                        type="button"
                        className={styles.activityToggle}
                        onClick={() => setDetailsOpen((value) => !value)}
                        aria-label={detailsOpen ? '收起执行详情' : '展开执行详情'}
                        aria-expanded={detailsOpen}
                      >
                        <Icon name="chevron-down" size={14} className={detailsOpen ? styles.chevronUp : ''} />
                      </button>
                    )}
                  </div>
                ) : (
                  <textarea
                    ref={inputRef}
                    value={input}
                    onChange={(event) => setInput(event.target.value)}
                    onKeyDown={(event) => {
                      if (mcpHelpOpen) {
                        if (event.key === 'Enter') {
                          event.preventDefault();
                          return;
                        }
                        if (event.key === 'Escape') {
                          event.preventDefault();
                          setInput('');
                          return;
                        }
                      }
                      if (event.nativeEvent.isComposing) return;
                      if (event.key === 'Enter'
                          && (event.ctrlKey || event.metaKey)
                          && !event.altKey) {
                        event.preventDefault();
                        void send();
                      }
                    }}
                    rows={1}
                    maxLength={4000}
                    placeholder={composerPlaceholder}
                    disabled={inputUnavailable}
                    aria-label="Agent 指令"
                  />
                )}
              </div>

              <button
                type="button"
                className={styles.toolButton}
                onClick={() => setMenuOpen((value) => !value)}
                aria-label="更多 Agent 选项"
                aria-expanded={menuOpen}
              >
                <Icon name="more" size={17} />
              </button>
              {running ? (
                <button
                  type="button"
                  className={`${styles.sendButton} ${styles.stopButton}`}
                  onClick={() => void stop()}
                  disabled={stopping}
                  aria-label="停止 Agent"
                >
                  <Icon name="stop" size={15} />
                </button>
              ) : (
                <button
                  type="button"
                  className={styles.sendButton}
                  onClick={() => void send()}
                  disabled={!input.trim() || inputUnavailable || mcpHelpOpen}
                  aria-label="发送 Agent 请求"
                >
                  <Icon name="arrow-up" size={17} />
                </button>
              )}
            </div>

            {menuOpen && (
              <div className={styles.menu} role="dialog" aria-label="Agent 会话选项">
                <div className={styles.menuIntro}>
                  <strong>{agentPage ? '持久对话' : '快速对话'}</strong>
                  <span>{effectiveProject || '工作区'}{effectiveStage ? ` / ${effectiveStage}` : ''} · {agentPage ? '消息会写入当前会话' : '记录会保存在 Agent 页面'}</span>
                </div>
                <div className={styles.modelField}>
                  <span>模型</span>
                  <code>{modelLabel} · Pi 全局默认</code>
                </div>
                <div className={styles.menuActions}>
                  <button type="button" onClick={newConversation} disabled={running}>
                    <Icon name="plus" size={13} /> 新对话
                  </button>
                  <button type="button" onClick={openSettings}>
                    <Icon name="settings" size={13} /> 模型与运行时
                  </button>
                  {!agentPage && (
                    <button type="button" onClick={openFullConversation}>
                      <Icon name="sparkles" size={13} /> 打开完整对话
                    </button>
                  )}
                </div>
              </div>
            )}

            {running && detailsOpen && !agentPage && <ActivityDetails messages={activity} />}

            {panelError && (
              <div className={styles.inlineError} role="alert">
                <Icon name="warning" size={13} />
                <span>{panelError.message}</span>
                {panelError.code === 'model_unavailable' && (
                  <button type="button" onClick={openSettings}>查看运行时</button>
                )}
              </div>
            )}

            <div className={styles.composerMeta}>
              <span className={styles.tempBadge}><span /> {agentPage ? '持久对话' : '快速对话'}</span>
              <span>{!available
                ? 'Pi Agent 不可用'
                : statusQuery.data?.shell_available
                  ? 'Pi Agent 可执行沙箱命令 · Ctrl/⌘+Enter 发送'
                  : 'Pi Agent · MCP 工具可用 · Ctrl/⌘+Enter 发送'}</span>
            </div>
          </section>
        )}
      </div>
    </div>
  );
}

function MarkdownText({ text }: { text: string }) {
  return (
    <div className={styles.markdown}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        skipHtml
        components={{ a: ({ ...props }) => <a {...props} target="_blank" rel="noreferrer" /> }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}

function SummaryError({
  message,
  onOpenSettings,
}: {
  message: AgentErrorMessage;
  onOpenSettings: () => void;
}) {
  return (
    <div className={styles.summaryError}>
      <Icon name="warning" size={15} />
      <div>
        <p>{message.text}</p>
        {message.code === 'model_unavailable' && (
          <div className={styles.suggestions}>
            {message.suggestions?.slice(0, 3).map((model) => <code key={model}>{model}</code>)}
            <button type="button" onClick={onOpenSettings}>查看运行时</button>
          </div>
        )}
      </div>
    </div>
  );
}

function ActivityDetails({ messages }: { messages: Array<
  AgentThinkingMessage | AgentToolMessage | AgentCommandMessage | AgentNoticeMessage
> }) {
  return (
    <div className={styles.details} aria-label="执行过程">
      {messages.length === 0 && <span className={styles.detailsEmpty}>这一轮还没有工具调用或思考内容。</span>}
      {messages.map((message) => {
        if (message.role === 'thinking') {
          return (
            <details className={`${styles.tool} ${styles.thinking}`} key={message.id}>
              <summary>
                <span className={`${styles.statusDot} ${styles[message.status] || ''}`} />
                <code>思考过程</code>
                <span>{thinkingStatusLabel(message.status)} · {message.text.length} 字</span>
                <Icon name="chevron-down" size={12} />
              </summary>
              <div className={styles.toolBody}>
                <pre className={styles.thinkingText}>{message.text}</pre>
              </div>
            </details>
          );
        }
        if (message.role === 'tool') {
          return (
            <details className={styles.tool} key={message.id}>
              <summary>
                <span className={`${styles.statusDot} ${styles[message.status] || ''}`} />
                <code>{message.tool}</code>
                <span>{toolStatusLabel(message.status)}</span>
                <Icon name="chevron-down" size={12} />
              </summary>
              <div className={styles.toolBody}>
                <span>server</span><pre>{message.server}</pre>
                <span>arguments</span><pre>{JSON.stringify(message.arguments, null, 2)}</pre>
                {message.result_preview && <><span>result</span><pre>{message.result_preview}</pre></>}
                {message.error && <><span>error</span><pre className={styles.toolError}>{message.error}</pre></>}
              </div>
            </details>
          );
        }
        if (message.role === 'command') {
          return (
            <details className={styles.tool} key={message.id}>
              <summary>
                <span className={`${styles.statusDot} ${styles[message.status] || ''}`} />
                <code>$ {message.command}</code>
                <span>{message.status}{message.exit_code !== undefined ? ` · exit ${message.exit_code}` : ''}</span>
                <Icon name="chevron-down" size={12} />
              </summary>
              <div className={styles.toolBody}>
                <span>command</span><pre>{message.command}</pre>
                <span>status</span><pre>{message.status}</pre>
              </div>
            </details>
          );
        }
        return (
          <div className={styles.notice} key={message.id}>
            <Icon name="server" size={12} /> {message.text}
          </div>
        );
      })}
    </div>
  );
}

export function AgentMessageView({ message, onOpenSettings, showAvatar = true }: {
  message: AgentMessage;
  onOpenSettings: () => void;
  showAvatar?: boolean;
}) {
  if (message.role === 'user') {
    return <div className={styles.userMessage}><div>{message.text}</div><small>{formatTime(message.ts)}</small></div>;
  }
  if (message.role === 'assistant') {
    return (
      <div className={`${styles.assistantMessage} ${showAvatar ? '' : styles.assistantMessageNoAvatar}`}>
        {showAvatar && (
          <span className={styles.messageMark} data-testid="agent-avatar"><Icon name="sparkles" size={13} /></span>
        )}
        <div>
          <MarkdownText text={message.text} />
          <small>{formatTime(message.ts)}</small>
        </div>
      </div>
    );
  }
  if (message.role === 'thinking') {
    return (
      <details className={styles.toolMessage}>
        <summary>
          <span className={`${styles.toolDot} ${styles[message.status] || ''}`} />
          <code>思考过程</code>
          <span>{thinkingStatusLabel(message.status)} · {message.text.length} 字</span>
          <Icon name="chevron-down" size={12} />
        </summary>
        <div className={styles.toolBody}>
          <pre className={styles.thinkingText}>{message.text}</pre>
        </div>
      </details>
    );
  }
  if (message.role === 'tool') {
    return (
      <details className={styles.toolMessage}>
        <summary>
          <span className={`${styles.toolDot} ${styles[message.status] || ''}`} />
          <code>{message.tool}</code>
          <span>{toolStatusLabel(message.status)}</span>
          <Icon name="chevron-down" size={12} />
        </summary>
        <div className={styles.toolBody}>
          <span>server</span><pre>{message.server}</pre>
          <span>arguments</span><pre>{JSON.stringify(message.arguments, null, 2)}</pre>
          {message.result_preview && <><span>result</span><pre>{message.result_preview}</pre></>}
          {message.error && <><span>error</span><pre className={styles.toolError}>{message.error}</pre></>}
        </div>
      </details>
    );
  }
  if (message.role === 'command') {
    return <div className={styles.commandMessage}><code>$ {message.command}</code><span>{message.status}{message.exit_code !== undefined ? ` · exit ${message.exit_code}` : ''}</span></div>;
  }
  if (message.role === 'notice') {
    return <div className={styles.noticeMessage}><Icon name="server" size={13} /> {message.text}</div>;
  }
  return (
    <div className={styles.errorMessage}>
      <Icon name="warning" size={13} />
      <div>
        <span>{message.text}</span>
        {message.code === 'model_unavailable' && (
          <div className={styles.errorActions}>
            {message.suggestions?.slice(0, 3).map((model) => <code key={model}>{model}</code>)}
            <button type="button" onClick={onOpenSettings}>查看运行时</button>
          </div>
        )}
      </div>
    </div>
  );
}

export function AgentCommandGroup({ messages }: { messages: AgentCommandMessage[] }) {
  const running = messages.some((message) => message.status === 'in_progress');
  const failed = messages.some((message) => (
    message.status === 'failed' || (message.exit_code !== undefined && message.exit_code !== 0)
  ));
  const label = running ? '执行中' : failed ? '有失败' : '已完成';
  return (
    <details className={`${styles.toolMessage} ${styles.commandGroup}`}>
      <summary>
        <span className={`${styles.toolDot} ${styles[running ? 'in_progress' : failed ? 'failed' : 'completed']}`} />
        <code>命令执行</code>
        <span>{messages.length} 步 · {label}</span>
        <Icon name="chevron-down" size={12} />
      </summary>
      <div className={styles.commandGroupBody}>
        {messages.map((message) => (
          <div className={styles.commandRow} key={message.id} title={message.command}>
            <code>$ {message.command}</code>
            <span>{message.status}{message.exit_code !== undefined ? ` · exit ${message.exit_code}` : ''}</span>
          </div>
        ))}
      </div>
    </details>
  );
}
