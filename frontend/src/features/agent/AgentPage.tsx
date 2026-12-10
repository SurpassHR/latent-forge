import { useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import {
  Badge, Button, ConfirmDialog, EmptyState, Icon, Input, Modal, Page, useToast,
} from '@xmsthc/studio-ui';
import type { AgentCommandMessage, AgentMessage, AgentSessionSummary } from '../../api/types';
import {
  useAgentSession, useAgentSessions, useDatasets, useServerStatus,
} from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { FOCUS_AGENT_INPUT_EVENT, workspaceStagePath } from '../../app/workspaceRoutes';
import { queryKeys } from '../../app/query';
import { openWorkspaceSettings } from '../../app/workspaceSettings';
import { nextProjectStage } from '../../lib/project';
import { markdownPreview } from '../../lib/markdownPreview';
import { AppShell } from '../../components/AppShell';
import { AgentCommandGroup, AgentMessageView } from '../../components/AgentTranscript';
import styles from './AgentPage.module.css';

function formatWhen(ts: number): string {
  const date = new Date(ts * 1000);
  const now = new Date();
  return date.toDateString() === now.toDateString()
    ? new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit' }).format(date)
    : new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit' }).format(date);
}

function statusTone(status: AgentSessionSummary['status']) {
  return status === 'running' ? 'accent' : status === 'error' ? 'danger' : 'default';
}

type TranscriptItem =
  | { kind: 'message'; message: AgentMessage }
  | { kind: 'commands'; id: string; messages: AgentCommandMessage[] };

/** Collapse only runs of two or more commands; a lone command stays inline. */
export function groupAgentTranscript(messages: AgentMessage[]): TranscriptItem[] {
  const items: TranscriptItem[] = [];
  let commands: AgentCommandMessage[] = [];
  const flush = () => {
    if (commands.length === 1) {
      items.push({ kind: 'message', message: commands[0] });
    } else if (commands.length > 1) {
      items.push({ kind: 'commands', id: `commands_${commands[0].id}`, messages: commands });
    }
    commands = [];
  };
  for (const message of messages) {
    if (message.role === 'command') {
      commands.push(message);
      continue;
    }
    flush();
    items.push({ kind: 'message', message });
  }
  flush();
  return items;
}

function activityKey(item: TranscriptItem): string | null {
  if (item.kind === 'commands') return item.id;
  return item.message.role === 'assistant' || item.message.role === 'thinking'
    || item.message.role === 'tool' || item.message.role === 'command'
    ? item.message.id
    : null;
}

export function firstActivityKeys(items: TranscriptItem[]): Set<string> {
  const ids = new Set<string>();
  let seenAssistant = false;
  for (const item of items) {
    if (item.kind === 'message' && item.message.role === 'user') {
      seenAssistant = false;
      continue;
    }
    const key = activityKey(item);
    if (key) {
      if (!seenAssistant) ids.add(key);
      seenAssistant = true;
    }
  }
  return ids;
}

export function AgentPage() {
  const { sessionId = '' } = useParams();
  const location = useLocation();
  const navigate = useWorkspaceNavigate();
  const source = useStudioSource();
  const client = useQueryClient();
  const { pushToast } = useToast();
  const sessionsQuery = useAgentSessions(100);
  const serverQuery = useServerStatus();
  const datasetsQuery = useDatasets();
  const sessionQuery = useAgentSession(sessionId || null);
  const session = sessionQuery.data ?? null;
  const transcriptItems = useMemo(
    () => groupAgentTranscript(session?.messages ?? []),
    [session?.messages],
  );
  const firstActivities = useMemo(() => firstActivityKeys(transcriptItems), [transcriptItems]);
  const [query, setQuery] = useState('');
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState('');
  const [renameOpen, setRenameOpen] = useState(false);
  const [renameValue, setRenameValue] = useState('');
  const [deleteOpen, setDeleteOpen] = useState(false);
  const transcriptRef = useRef<HTMLDivElement>(null);
  const autoOpenedRef = useRef(false);

  const sessions = sessionsQuery.data ?? [];
  const visibleSessions = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return sessions;
    return sessions.filter((item) => `${item.title} ${item.preview}`.toLowerCase().includes(needle));
  }, [query, sessions]);
  const runningCount = sessions.filter((item) => item.status === 'running').length;

  useEffect(() => {
    if (sessionId) return;
    const fresh = Boolean((location.state as { newAgentConversation?: boolean } | null)
      ?.newAgentConversation);
    if (fresh) {
      autoOpenedRef.current = true;
      navigate('/agent', { replace: true, state: null });
      return;
    }
    if (autoOpenedRef.current) return;
    if (sessionsQuery.isLoading || sessionsQuery.isError || sessions.length === 0) return;
    autoOpenedRef.current = true;
    navigate(`/agent/${encodeURIComponent(sessions[0].id)}`, { replace: true });
  }, [location.state, navigate, sessionId, sessions, sessionsQuery.isError,
      sessionsQuery.isLoading]);

  const lastMessage = session?.messages[session.messages.length - 1];
  const lastMessageLength = lastMessage && 'text' in lastMessage
    ? lastMessage.text.length
    : 0;
  useEffect(() => {
    const node = transcriptRef.current;
    if (!node) return;
    node.scrollTop = node.scrollHeight;
  }, [session?.messages.length, session?.status, lastMessageLength]);

  const selectSession = (id: string) => {
    setError('');
    navigate(`/agent/${encodeURIComponent(id)}`);
  };

  const newConversation = () => {
    setError('');
    autoOpenedRef.current = true;
    navigate('/agent', { state: { newAgentConversation: true } });
    window.setTimeout(() => {
      window.dispatchEvent(new CustomEvent(FOCUS_AGENT_INPUT_EVENT));
    }, 0);
  };

  const stop = async () => {
    if (!session || stopping) return;
    setStopping(true);
    try {
      const stopped = await source.cancelAgentTurn(session.id);
      client.setQueryData(queryKeys.agentSession(session.id), stopped);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '停止失败');
    } finally {
      setStopping(false);
    }
  };

  const saveRename = async () => {
    const title = renameValue.trim();
    if (!session || !title) return;
    try {
      const updated = await source.renameAgentSession(session.id, title);
      client.setQueryData(queryKeys.agentSession(session.id), updated);
      await client.invalidateQueries({ queryKey: queryKeys.agentSessions });
      setRenameOpen(false);
      pushToast({ message: '对话已重命名', tone: 'success' });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '重命名失败');
    }
  };

  const removeSession = async () => {
    if (!session) return;
    try {
      await source.deleteAgentSession(session.id);
      client.removeQueries({ queryKey: queryKeys.agentSession(session.id) });
      await client.invalidateQueries({ queryKey: queryKeys.agentSessions });
      setDeleteOpen(false);
      navigate('/agent');
      pushToast({ message: '对话已删除', tone: 'success' });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '删除失败');
    }
  };

  const oldSession = Boolean(session && !session.context_available);
  const running = session?.status === 'running';

  return (
    <AppShell
      activeStage="agent"
      serverOnline={Boolean(serverQuery.data?.running)}
      statusText="Agent 持久对话"
      navState={{ agent: { badge: runningCount || undefined, status: runningCount ? 'active' : sessions.length ? 'idle' : 'idle' } }}
      onNavigate={(stage) => navigate(workspaceStagePath(stage))}
      onOpenProject={(project) => {
        const detail = datasetsQuery.data?.find((item) => item.name === project);
        navigate(`/project/${encodeURIComponent(project)}/${detail ? nextProjectStage(detail) : 'curate'}`);
      }}
      datasets={datasetsQuery.data ?? []}
    >
      <Page className={styles.page}>
        <aside className={styles.rail} aria-label="Agent 对话列表">
          <div className={styles.railHead}>
            <div>
              <span className={styles.kicker}>AGENT / THREADS</span>
              <h1>Agent 对话</h1>
            </div>
            <Button size="sm" variant="primary" icon="plus" disabled={running} onClick={() => void newConversation()}>新对话</Button>
          </div>
          <Input
            className={styles.search}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索对话…"
            aria-label="搜索 Agent 对话"
          />
          <div className={styles.sessionList}>
            {sessionsQuery.isLoading && <div className={styles.muted}>正在读取对话…</div>}
            {sessionsQuery.isError && (
              <div className={styles.railEmpty} role="alert">
                无法读取对话列表：{sessionsQuery.error instanceof Error ? sessionsQuery.error.message : '请稍后重试'}
              </div>
            )}
            {!sessionsQuery.isLoading && !sessionsQuery.isError && visibleSessions.length === 0 && (
              <div className={styles.railEmpty}>还没有持久对话。<br />点「新对话」或在下方输入开始。</div>
            )}
            {visibleSessions.map((item) => (
              <button
                type="button"
                key={item.id}
                className={`${styles.sessionItem} ${item.id === sessionId ? styles.sessionActive : ''}`}
                onClick={() => selectSession(item.id)}
              >
                <div className={styles.sessionTop}>
                  <strong>{item.title || '新对话'}</strong>
                  <span>{formatWhen(item.updated)}</span>
                </div>
                <p>{markdownPreview(item.preview) || '尚无消息'}</p>
                <div className={styles.sessionMeta}>
                  <span>{item.message_count} 条消息</span>
                  <Badge tone={statusTone(item.status)}>{item.status === 'running' ? '运行中' : item.status === 'error' ? '出错' : '已保存'}</Badge>
                  {!item.context_available && <Badge tone="warn">仅历史</Badge>}
                </div>
              </button>
            ))}
          </div>
        </aside>

        <section className={styles.main} aria-label="Agent 对话内容">
          {!sessionId ? (
            <div className={styles.welcome}>
              <span className={styles.welcomeMark}><Icon name="sparkles" size={28} /></span>
              <h2>把临时任务变成持久对话</h2>
              <p>每次对话都会保留在本机。直接在下方悬浮输入框输入，发送后会自动创建新对话。</p>
            </div>
          ) : sessionQuery.isLoading ? (
            <div className={styles.centerState}>正在读取对话…</div>
          ) : sessionQuery.isError || !session ? (
            <EmptyState
              icon="warning"
              title="无法读取这条对话"
              action={<Button onClick={() => navigate('/agent')}>返回对话列表</Button>}
            >
              {sessionQuery.error instanceof Error ? sessionQuery.error.message : '对话不存在或已删除。'}
            </EmptyState>
          ) : (
            <>
              <header className={styles.threadHead}>
                <div className={styles.threadTitle}>
                  <span className={styles.kicker}>PERSISTENT SESSION</span>
                  <h2>{session.title || '新对话'}</h2>
                  <div className={styles.threadMeta}>
                    <Badge tone={session.status === 'running' ? 'accent' : session.status === 'error' ? 'danger' : 'default'} dot>
                      {session.status === 'running' ? '执行中' : session.status === 'error' ? '上次出错' : '已保存'}
                    </Badge>
                    <span>{session.runtime_model?.model_name || 'Pi 默认模型'}</span>
                    {oldSession && <Badge tone="warn">仅历史记录</Badge>}
                  </div>
                </div>
                <div className={styles.threadActions}>
                  <Button size="sm" icon="sliders" onClick={() => { setRenameValue(session.title); setRenameOpen(true); }}>重命名</Button>
                  <Button size="sm" variant="danger" icon="trash" onClick={() => setDeleteOpen(true)} disabled={running}>删除</Button>
                  {running && <Button size="sm" variant="danger" icon="stop" onClick={() => void stop()} loading={stopping}>停止</Button>}
                </div>
              </header>

              {oldSession && (
                <div className={styles.oldBanner} role="status">
                  <Icon name="warning" size={14} />
                  这条对话没有 Pi 运行时快照，只能查看历史；新建对话才能继续持久上下文。
                </div>
              )}
              {error && <div className={styles.inlineError} role="alert"><Icon name="warning" size={13} />{error}</div>}

              <div className={styles.transcript} ref={transcriptRef}>
                {session.messages.length === 0 ? (
                  <div className={styles.transcriptEmpty}>在下方悬浮输入框发送第一条消息。</div>
                ) : transcriptItems.map((item) => {
                  const key = item.kind === 'commands' ? item.id : item.message.id;
                  const content = item.kind === 'commands' ? (
                    <AgentCommandGroup key={key} messages={item.messages} />
                  ) : (
                    <AgentMessageView
                      key={key}
                      message={item.message}
                      showAvatar={false}
                      onOpenSettings={() => openWorkspaceSettings('agent')}
                    />
                  );
                  return firstActivities.has(key) ? (
                    <div className={styles.turnActivity} key={key}>
                      <span className={styles.turnAvatar} data-testid="agent-turn-avatar">
                        <Icon name="sparkles" size={13} />
                      </span>
                      {content}
                    </div>
                  ) : content;
                })}
              </div>

            </>
          )}
        </section>
      </Page>

      <Modal
        open={renameOpen}
        title="重命名对话"
        onClose={() => setRenameOpen(false)}
        footer={<><Button onClick={() => setRenameOpen(false)}>取消</Button><Button variant="primary" onClick={() => void saveRename()} disabled={!renameValue.trim()}>保存</Button></>}
      >
        <Input
          value={renameValue}
          onChange={(event) => setRenameValue(event.target.value)}
          maxLength={120}
          autoFocus
          aria-label="对话标题"
        />
      </Modal>
      <ConfirmDialog
        open={deleteOpen}
        title={`删除对话「${session?.title || ''}」？`}
        message="会同时删除本机对话记录和 Pi 运行时上下文，无法恢复。运行中的对话不能删除。"
        confirmLabel="删除对话"
        dangerous
        onClose={() => setDeleteOpen(false)}
        onConfirm={() => void removeSession()}
      />
    </AppShell>
  );
}
