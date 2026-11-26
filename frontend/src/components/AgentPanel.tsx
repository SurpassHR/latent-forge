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
  AgentMessage,
  AgentModelSelection,
  AgentNoticeMessage,
  AgentSession,
  AgentToolMessage,
} from '../api/types';
import { useAgentSession, useAgentSettings, useAgentStatus, useAgentStream } from '../api/hooks';
import { StudioApiError } from '../api/client';
import { useStudioSource } from '../app/DataSourceContext';
import { queryKeys } from '../app/query';
import { usePreviewMode } from '../app/PreviewContext';
import { useWorkspaceNavigate } from '../app/useWorkspaceNavigate';
import { useAgentStore } from '../store/agent';
import { Icon, Select } from '@xmsthc/studio-ui';
import styles from './AgentPanel.module.css';

interface AgentPanelError {
  message: string;
  code?: string;
  suggestions?: string[];
}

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
  AgentToolMessage | AgentCommandMessage | AgentNoticeMessage
> {
  return messages.filter((message): message is AgentToolMessage | AgentCommandMessage | AgentNoticeMessage => (
    message.role === 'tool' || message.role === 'command' || message.role === 'notice'
  ));
}

function toolStatusLabel(status: string) {
  if (status === 'completed') return '完成';
  if (status === 'failed') return '失败';
  if (status === 'in_progress') return '执行中';
  return status || '已记录';
}

function activityLabelFor(messages: AgentMessage[], running: boolean) {
  if (!running) return '';
  const liveTool = [...messages].reverse().find((message): message is AgentToolMessage => (
    message.role === 'tool' && message.status === 'in_progress'
  ));
  if (liveTool) return `正在调用 ${liveTool.tool}`;
  const latest = messages[messages.length - 1];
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
  const location = useLocation();
  const navigate = useWorkspaceNavigate();
  const preview = usePreviewMode();
  const context = useMemo(() => contextFromLocation(location, preview), [location, preview]);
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

  const statusQuery = useAgentStatus(open || hovered || focused);
  const settingsQuery = useAgentSettings('', open || hovered || focused);
  const sessionQuery = useAgentSession(activeSessionId);
  const session = sessionQuery.data ?? null;
  const running = session?.status === 'running' || sending;
  const expanded = open || hovered || focused || running || closing;

  useAgentStream(expanded ? activeSessionId : null, (message) => {
    setPanelError({ message });
  });

  const effectiveProvider = session?.model_selection?.provider_id
    || settingsQuery.data?.selection.provider_id || '';
  const effectiveModel = session?.model_selection?.model_id
    || settingsQuery.data?.selection.model_id || '';
  const providerQuery = useAgentSettings(effectiveProvider, expanded && Boolean(effectiveProvider));
  const availableModels = providerQuery.data?.models ?? settingsQuery.data?.models ?? [];
  const available = statusQuery.data?.available ?? true;

  const turn = useMemo(() => turnMessages(session), [session]);
  const summary = lastAssistant(turn);
  const summaryError = lastError(turn);
  const activity = activityMessages(turn);
  const summaryId = summary?.id ?? summaryError?.id ?? '';
  const showSummary = !running && !closing && Boolean(summary || summaryError)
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
    if (running || closing) return;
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
    if (running) {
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
    if (wasOpen.current && !open) {
      setHovered(false);
      setFocused(false);
      setMenuOpen(false);
      setDetailsOpen(false);
      if (!running) beginClosing();
    }
    wasOpen.current = open;
  }, [open, running]);

  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => inputRef.current?.focus(), 70);
    return () => window.clearTimeout(timer);
  }, [open]);

  useEffect(() => {
    if (!expanded) return;
    const onPointerDown = (event: PointerEvent) => {
      if (rootRef.current?.contains(event.target as Node)) return;
      if (running) return;
      collapse();
    };
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [expanded, running, setOpen]);

  useEffect(() => {
    if (!expanded || !hovered || focused || running) return;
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
  }, [expanded, focused, hovered, running, setOpen]);

  useEffect(() => {
    if (!expanded) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      if (menuOpen) {
        setMenuOpen(false);
        return;
      }
      if (running) return;
      setDetailsOpen(false);
      collapse();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [expanded, menuOpen, running]);

  useEffect(() => {
    if (!sessionQuery.isError || !activeSessionId) return;
    setPanelError(panelErrorFrom(sessionQuery.error, '读取临时会话失败'));
    setActiveSessionId(null);
  }, [activeSessionId, sessionQuery.error, sessionQuery.isError]);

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
    window.setTimeout(() => inputRef.current?.focus(), 40);
  };

  const send = async (textOverride?: string) => {
    const message = (textOverride ?? input).trim();
    if (!message || sending || running || available === false) return;
    setSending(true);
    setPanelError(null);
    setDismissedSummary(null);
    setDetailsOpen(false);
    setMenuOpen(false);
    clearCloseTimer();
    setClosing(false);
    setOpen(true);
    try {
      let targetId = activeSessionId;
      if (!targetId) {
        const created = await source.createAgentSession(context);
        targetId = created.id;
        setActiveSessionId(targetId);
        client.setQueryData(queryKeys.agentSession(targetId), created);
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
    if (!activeSessionId || stopping) return;
    setStopping(true);
    try {
      const stopped = await source.cancelAgentTurn(activeSessionId);
      client.setQueryData(queryKeys.agentSession(activeSessionId), stopped);
    } catch (error) {
      setPanelError(panelErrorFrom(error, '无法停止 Agent'));
    } finally {
      setStopping(false);
    }
  };

  const switchModel = async (selection: AgentModelSelection) => {
    if (!selection.provider_id || !selection.model_id) return;
    setPanelError(null);
    try {
      if (session && session.status !== 'running') {
        const updated = await source.setAgentSessionModel(session.id, selection);
        client.setQueryData(queryKeys.agentSession(session.id), updated);
      } else {
        await source.saveAgentSettings(selection);
        await client.invalidateQueries({ queryKey: ['agent-settings'] });
        await client.invalidateQueries({ queryKey: queryKeys.agentStatus });
      }
      setMenuOpen(false);
    } catch (error) {
      setPanelError(panelErrorFrom(error, '切换模型失败'));
    }
  };

  const openSettings = () => {
    setMenuOpen(false);
    setOpen(false);
    navigate('/settings');
  };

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
              <span>临时会话</span>
            </div>
          )}
          {detailsOpen && <ActivityDetails messages={activity} />}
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
          title="Agent 临时对话"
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
            aria-label="Agent 临时会话"
          >
            <div className={styles.composerRow}>
              <button
                type="button"
                className={styles.toolButton}
                onClick={newConversation}
                disabled={running}
                aria-label="开始新的临时对话"
                title="新对话"
              >
                <Icon name="plus" size={17} />
              </button>
              <button
                type="button"
                className={styles.toolButton}
                onClick={openSettings}
                aria-label="打开模型设置"
                title="模型设置"
              >
                <Icon name="sliders" size={16} />
              </button>

              <div className={styles.field}>
                {running ? (
                  <div className={styles.activityLine} role="status" aria-live="polite">
                    <span className={styles.pulse} aria-hidden="true" />
                    <span className={styles.activityText}>{activityLabel}</span>
                    {activity.length > 0 && <span className={styles.activityCount}>{activity.length} 步</span>}
                    {activity.length > 0 && (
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
                      if (event.key === 'Enter' && !event.shiftKey) {
                        event.preventDefault();
                        void send();
                      }
                    }}
                    rows={1}
                    maxLength={4000}
                    placeholder={available ? '描述您想让 agent 完成的任何更改…' : 'Agent 当前不可用'}
                    disabled={!available}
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
                  disabled={!input.trim() || !available}
                  aria-label="发送 Agent 请求"
                >
                  <Icon name="arrow-up" size={17} />
                </button>
              )}
            </div>

            {menuOpen && (
              <div className={styles.menu} role="dialog" aria-label="Agent 会话选项">
                <div className={styles.menuIntro}>
                  <strong>临时会话</strong>
                  <span>{effectiveProject || '工作区'}{effectiveStage ? ` / ${effectiveStage}` : ''} · 关闭页面后不会恢复历史</span>
                </div>
                <label className={styles.modelField}>
                  <span>模型</span>
                  <Select
                    value={effectiveModel}
                    onChange={(event) => void switchModel({
                      provider_id: effectiveProvider,
                      model_id: event.target.value,
                    })}
                    aria-label="临时会话模型"
                    disabled={running}
                  >
                    {!availableModels.some((model) => model.id === effectiveModel) && effectiveModel && (
                      <option value={effectiveModel}>{effectiveModel} · 不可用</option>
                    )}
                    {availableModels.map((model) => (
                      <option key={model.id} value={model.id}>{model.display_name || model.id}</option>
                    ))}
                  </Select>
                </label>
                <div className={styles.menuActions}>
                  <button type="button" onClick={newConversation} disabled={running}>
                    <Icon name="plus" size={13} /> 新对话
                  </button>
                  <button type="button" onClick={openSettings}>
                    <Icon name="settings" size={13} /> 模型设置
                  </button>
                </div>
              </div>
            )}

            {running && detailsOpen && <ActivityDetails messages={activity} />}

            {panelError && (
              <div className={styles.inlineError} role="alert">
                <Icon name="warning" size={13} />
                <span>{panelError.message}</span>
                {panelError.code === 'model_unavailable' && (
                  <button type="button" onClick={openSettings}>切换模型</button>
                )}
              </div>
            )}

            <div className={styles.composerMeta}>
              <span className={styles.tempBadge}><span /> 临时会话</span>
              <span>{available ? 'Agent 可执行本机命令 · Enter 发送' : 'Codex CLI 不可用'}</span>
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
            <button type="button" onClick={onOpenSettings}>切换模型</button>
          </div>
        )}
      </div>
    </div>
  );
}

function ActivityDetails({ messages }: { messages: Array<
  AgentToolMessage | AgentCommandMessage | AgentNoticeMessage
> }) {
  return (
    <div className={styles.details} aria-label="执行过程">
      {messages.length === 0 && <span className={styles.detailsEmpty}>这一轮还没有工具调用。</span>}
      {messages.map((message) => {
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

export function AgentMessageView({ message, onOpenSettings }: { message: AgentMessage; onOpenSettings: () => void }) {
  if (message.role === 'user') {
    return <div className={styles.userMessage}><div>{message.text}</div><small>{formatTime(message.ts)}</small></div>;
  }
  if (message.role === 'assistant') {
    return (
      <div className={styles.assistantMessage}>
        <span className={styles.messageMark}><Icon name="sparkles" size={13} /></span>
        <div>
          <MarkdownText text={message.text} />
          <small>{formatTime(message.ts)}</small>
        </div>
      </div>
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
            <button type="button" onClick={onOpenSettings}>切换模型</button>
          </div>
        )}
      </div>
    </div>
  );
}
