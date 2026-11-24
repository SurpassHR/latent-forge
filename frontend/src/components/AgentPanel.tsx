import { useEffect, useMemo, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { AgentContext, AgentMessage, AgentModelSelection } from '../api/types';
import { useAgentSession, useAgentSessions, useAgentSettings, useAgentStatus, useAgentStream } from '../api/hooks';
import { StudioApiError } from '../api/client';
import { useStudioSource } from '../app/DataSourceContext';
import { queryKeys } from '../app/query';
import { usePreviewMode } from '../app/PreviewContext';
import { useWorkspaceNavigate } from '../app/useWorkspaceNavigate';
import { useAgentStore } from '../store/agent';
import { Badge, Button, Icon, IconButton, Loading, Select, Textarea } from '@xmsthc/studio-ui';
import styles from './AgentPanel.module.css';

const ACTIVE_SESSION_KEY = 'lora-studio-agent-session';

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

function loadActiveSession(): string | null {
  try {
    return localStorage.getItem(ACTIVE_SESSION_KEY);
  } catch {
    return null;
  }
}

function rememberActiveSession(sessionId: string | null) {
  try {
    if (sessionId) localStorage.setItem(ACTIVE_SESSION_KEY, sessionId);
    else localStorage.removeItem(ACTIVE_SESSION_KEY);
  } catch {
    // view-only preference; failure is harmless
  }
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

export function AgentPanel({ projectName, stage }: { projectName?: string; stage: string }) {
  const open = useAgentStore((state) => state.open);
  const setOpen = useAgentStore((state) => state.setOpen);
  const historyOpen = useAgentStore((state) => state.historyOpen);
  const setHistoryOpen = useAgentStore((state) => state.setHistoryOpen);
  const source = useStudioSource();
  const client = useQueryClient();
  const location = useLocation();
  const navigate = useWorkspaceNavigate();
  const preview = usePreviewMode();
  const context = useMemo(() => contextFromLocation(location, preview), [location, preview]);
  const statusQuery = useAgentStatus(open);
  const settingsQuery = useAgentSettings('', open);
  const sessionsQuery = useAgentSessions(open);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(loadActiveSession);
  const sessionQuery = useAgentSession(open ? activeSessionId : null);
  const session = sessionQuery.data ?? null;
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [panelError, setPanelError] = useState<AgentPanelError | null>(null);
  const [creating, setCreating] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const selectLatestOnce = useRef(false);

  useAgentStream(open ? activeSessionId : null, (message) => setPanelError({ message }));

  const effectiveProvider = session?.model_selection?.provider_id
    || settingsQuery.data?.selection.provider_id || '';
  const effectiveModel = session?.model_selection?.model_id
    || settingsQuery.data?.selection.model_id || '';
  const providerQuery = useAgentSettings(effectiveProvider, open && Boolean(effectiveProvider));
  const availableModels = providerQuery.data?.models ?? settingsQuery.data?.models ?? [];
  const effectiveModelEntry = availableModels.find((model) => model.id === effectiveModel);
  const modelHealth = effectiveModelEntry?.available
    ? 'valid'
    : (availableModels.length ? 'invalid' : 'unknown');

  useEffect(() => {
    if (!open) return;
    setPanelError(null);
    window.setTimeout(() => inputRef.current?.focus(), 80);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const keydown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [open, setOpen]);

  useEffect(() => {
    if (!open || activeSessionId || selectLatestOnce.current) return;
    const latest = sessionsQuery.data?.[0];
    if (latest) {
      selectLatestOnce.current = true;
      setActiveSessionId(latest.id);
      rememberActiveSession(latest.id);
    }
  }, [activeSessionId, open, sessionsQuery.data]);

  useEffect(() => {
    if (!sessionQuery.isError || !activeSessionId) return;
    setActiveSessionId(null);
    rememberActiveSession(null);
    selectLatestOnce.current = false;
  }, [activeSessionId, sessionQuery.isError]);

  useEffect(() => {
    const element = scrollRef.current;
    if (!element) return;
    if (typeof element.scrollTo === 'function') {
      element.scrollTo({ top: element.scrollHeight, behavior: 'smooth' });
    } else {
      element.scrollTop = element.scrollHeight;
    }
  }, [session?.messages.length, session?.status]);

  const createSession = async () => {
    setCreating(true);
    setPanelError(null);
    try {
      const created = await source.createAgentSession(context);
      setActiveSessionId(created.id);
      rememberActiveSession(created.id);
      selectLatestOnce.current = true;
      client.setQueryData(queryKeys.agentSession(created.id), created);
      await client.invalidateQueries({ queryKey: queryKeys.agentSessions });
      setInput('');
      window.setTimeout(() => inputRef.current?.focus(), 40);
    } catch (error) {
      setPanelError(panelErrorFrom(error, '无法创建 Agent 会话'));
    } finally {
      setCreating(false);
    }
  };

  const send = async (textOverride?: string) => {
    const message = (textOverride ?? input).trim();
    if (!message || sending || session?.status === 'running' || statusQuery.data?.available === false) return;
    setSending(true);
    setPanelError(null);
    try {
      let target = session;
      let targetId = activeSessionId;
      if (!target || !targetId) {
        target = await source.createAgentSession(context);
        targetId = target.id;
        setActiveSessionId(targetId);
        rememberActiveSession(targetId);
        client.setQueryData(queryKeys.agentSession(targetId), target);
      }
      const running = await source.sendAgentMessage(targetId, message, context);
      client.setQueryData(queryKeys.agentSession(targetId), running);
      await client.invalidateQueries({ queryKey: queryKeys.agentSessions });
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
      await client.invalidateQueries({ queryKey: queryKeys.agentSessions });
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
      if (session) {
        const updated = await source.setAgentSessionModel(session.id, selection);
        client.setQueryData(queryKeys.agentSession(session.id), updated);
        await client.invalidateQueries({ queryKey: queryKeys.agentSessions });
      } else {
        await source.saveAgentSettings(selection);
        await client.invalidateQueries({ queryKey: ['agent-settings'] });
        await client.invalidateQueries({ queryKey: queryKeys.agentStatus });
      }
    } catch (error) {
      setPanelError(panelErrorFrom(error, '切换模型失败'));
    }
  };

  if (!open) return null;

  const running = session?.status === 'running' || sending;
  const available = statusQuery.data?.available ?? true;
  const suggestions = projectName
    ? stage === 'train'
      ? ['检查 Fizgig 连接和当前训练', '把这个项目上传到 Fizgig 并训练 12 epochs', '列出 Fizgig 最近的 LoRA 输出']
      : ['检查这个项目下一步该做什么', '补齐当前项目未打标的图片', '生成训练包并报告自检结果']
    : stage === 'collect'
      ? ['帮我采集 30 张动漫角色图并停在审核', '先检查数据源和打标服务状态', '列出我最近的数据集']
      : stage === 'workflows'
        ? ['检查所有工作流并说明卡在哪一步', '列出等待人工审核的工作流', '用已有数据集跑一个测试后确认的工作流']
        : ['列出本地数据集并说明缺什么', '检查打标服务和 ComfyUI 状态', '帮我规划一个新数据集'];

  return (
    <div className={styles.layer}>
      <button type="button" className={styles.scrim} onClick={() => setOpen(false)} aria-label="关闭 Agent 任务面板" />
      <aside className={styles.panel} role="dialog" aria-label="Agent 任务助手">
        <div className={styles.header}>
          <div className={styles.identity}>
            <span className={styles.agentMark}><Icon name="sparkles" size={16} /></span>
            <div>
              <span className={styles.eyebrow}>AGENT TASKS</span>
              <h2>任务助手</h2>
            </div>
          </div>
          <div className={styles.headerActions}>
            <Badge tone={running ? 'accent' : available && modelHealth !== 'invalid' ? 'default' : 'danger'} dot>
              {running ? '工作中' : !available ? '不可用' : modelHealth === 'invalid' ? '模型不可用' : '就绪'}
            </Badge>
            {running && (
              <IconButton
                icon="stop"
                label={stopping ? '正在停止任务' : '停止当前任务'}
                onClick={stop}
                disabled={stopping}
              />
            )}
            <IconButton icon="list" label="历史会话" active={historyOpen} onClick={() => setHistoryOpen(!historyOpen)} />
            <IconButton icon="settings" label="模型设置" onClick={() => { setOpen(false); navigate('/settings'); }} />
            <IconButton icon="plus" label="新对话" onClick={createSession} disabled={creating} />
            <IconButton icon="close" label="收起任务助手" onClick={() => setOpen(false)} />
          </div>
        </div>

        <div className={styles.contextBar}>
          <span className={styles.contextDot} />
          <span>{preview ? '设计预览 · ' : ''}{projectName || '工作区'}{stage ? ` / ${stage}` : ''}</span>
          <label className={styles.modelPicker}>
            <span data-state={modelHealth} />
            <Select
              value={effectiveModel}
              onChange={(event) => void switchModel({ provider_id: effectiveProvider, model_id: event.target.value })}
              aria-label="当前对话模型"
            >
              {!availableModels.some((model) => model.id === effectiveModel) && effectiveModel && (
                <option value={effectiveModel}>{effectiveModel} · 不可用</option>
              )}
              {availableModels.map((model) => <option key={model.id} value={model.id}>{model.display_name || model.id}</option>)}
            </Select>
          </label>
          <span className={styles.contextRoute}>{context.route}</span>
        </div>

        {historyOpen && (
          <div className={styles.history}>
            <div className={styles.historyHead}><span>最近会话</span><button type="button" onClick={() => setHistoryOpen(false)}>收起</button></div>
            {sessionsQuery.data?.length ? sessionsQuery.data.map((item) => (
              <button
                type="button"
                key={item.id}
                className={`${styles.historyItem} ${item.id === activeSessionId ? styles.historyActive : ''}`}
                onClick={() => {
                  setActiveSessionId(item.id);
                  rememberActiveSession(item.id);
                  setHistoryOpen(false);
                }}
              >
                <span>{item.title}</span>
                <small>{item.preview}</small>
              </button>
            )) : <p className={styles.historyEmpty}>还没有历史会话。</p>}
          </div>
        )}

        <div className={styles.messages} ref={scrollRef} role="log" aria-live="polite" aria-relevant="additions">
          {!session && !sessionQuery.isLoading && (
            <div className={styles.welcome}>
              <span className={styles.welcomeMark}><Icon name="sparkles" size={22} /></span>
              <h3>把数据集任务交给 agent</h3>
              <p>可以直接说“采集 30 张……”“检查这个项目缺什么”或“生成训练包”。Agent 会调用项目内置的 MCP 工具，并把每一步工具执行过程显示在这里。</p>
              <div className={styles.welcomeNotes}>
                <span><Icon name="check" size={12} /> 对话和结果会保存在本地</span>
                <span><Icon name="check" size={12} /> 不会修改仓库代码</span>
                <span><Icon name="check" size={12} /> 视觉判断会查看 contact sheet，不只看标签</span>
                <span><Icon name="server" size={12} /> 消息会发送给本机 Codex 配置的模型服务</span>
                <span><Icon name="warning" size={12} /> 删除、覆盖等危险动作会先询问</span>
              </div>
            </div>
          )}

          {sessionQuery.isLoading && <Loading label="正在读取会话…" />}
          {session?.messages.map((message) => (
            <AgentMessageView
              key={message.id}
              message={message}
              onOpenSettings={() => { setOpen(false); navigate('/settings'); }}
            />
          ))}
          {running && (
            <div className={styles.runningLine}>
              <span className={styles.pulse} />
              <span>Agent 正在执行任务…</span>
            </div>
          )}
        </div>

        {!available && (
          <div className={styles.unavailable}>
            <Icon name="warning" size={16} />
            <div>
              <strong>找不到 Codex CLI</strong>
              <span>{statusQuery.data?.error || '安装 Codex CLI，或设置 LDS_CODEX_CLI 指向可执行文件。'}</span>
            </div>
          </div>
        )}
        {panelError && (
          <div className={styles.errorLine}>
            <Icon name="warning" size={13} />
            <div>
              <span>{panelError.message}</span>
              {panelError.code === 'model_unavailable' && <button type="button" onClick={() => { setOpen(false); navigate('/settings'); }}>切换模型</button>}
            </div>
          </div>
        )}

        {(!session || session.messages.length === 0) && (
          <div className={styles.suggestions}>
            {suggestions.map((suggestion) => (
              <button type="button" key={suggestion} onClick={() => void send(suggestion)} disabled={!available || running}>{suggestion}</button>
            ))}
          </div>
        )}

        <div className={styles.composer}>
          <Textarea
            ref={inputRef}
            value={input}
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault();
                void send();
              }
            }}
            rows={3}
            maxLength={4000}
            placeholder={available ? '描述你想让 agent 完成的数据集任务…' : 'Agent 当前不可用'}
            disabled={!available}
          />
          <div className={styles.composerFooter}>
            <span>Enter 发送 · Shift+Enter 换行</span>
            {running ? (
              <Button size="sm" variant="danger" icon="close" onClick={stop} disabled={stopping}>
                {stopping ? '停止中…' : '停止'}
              </Button>
            ) : (
              <Button size="sm" variant="accent" icon="arrow-right" onClick={() => void send()} disabled={!input.trim() || !available}>发送</Button>
            )}
          </div>
        </div>
      </aside>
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
          <div className={styles.markdown}>
            <ReactMarkdown
              remarkPlugins={[remarkGfm]}
              skipHtml
              components={{
                a: ({ ...props }) => <a {...props} target="_blank" rel="noreferrer" />,
              }}
            >
              {message.text}
            </ReactMarkdown>
          </div>
          <small>{formatTime(message.ts)}</small>
        </div>
      </div>
    );
  }
  if (message.role === 'tool') {
    return (
      <details className={styles.toolMessage} open={message.status === 'in_progress'}>
        <summary>
          <span className={`${styles.toolDot} ${styles[message.status] || ''}`} />
          <code>{message.tool}</code>
          <span>{message.status === 'completed' ? '完成' : message.status === 'failed' ? '失败' : '执行中'}</span>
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

function formatTime(ts: number) {
  return new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit' }).format(new Date(ts * 1000));
}
