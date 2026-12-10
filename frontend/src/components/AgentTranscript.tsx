import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Icon } from '@xmsthc/studio-ui';
import type { AgentCommandMessage, AgentMessage } from '../api/types';
import styles from './AgentPanel.module.css';

/** Shared transcript primitives used by both the Agent page and the lazy dock. */
export function toolStatusLabel(status: string) {
  if (status === 'completed') return '完成';
  if (status === 'failed') return '失败';
  if (status === 'in_progress') return '执行中';
  return status || '已记录';
}

export function thinkingStatusLabel(status: string) {
  if (status === 'completed') return '已完成';
  if (status === 'failed') return '已中断';
  if (status === 'in_progress') return '思考中';
  return status || '已记录';
}

export function formatTime(ts: number) {
  return new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit' }).format(new Date(ts * 1000));
}

export function MarkdownText({ text }: { text: string }) {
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

