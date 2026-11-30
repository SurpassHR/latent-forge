import type { AgentModelSettings } from '../api/types';
export const FIZGIG_PROCESS_LABEL: Record<string, string> = {
  stopped: '已停止',
  starting: '启动中',
  ready: '已就绪',
  stopping: '停止中',
  error: '启动失败',
};

export function fizgigProcessLabel(phase?: string): string {
  return (phase && FIZGIG_PROCESS_LABEL[phase]) || phase || '未配置';
}

export const MODAL_PHASE_LABEL: Record<string, string> = {
  unconfigured: '未配置',
  stopped: '已停止',
  preparing: '准备令牌',
  deploying: '部署中',
  starting_fizgig: 'Fizgig 启动中',
  ready: '已就绪',
  stopping: '停止中',
  error: '启动失败',
};

export function modalPhaseLabel(phase?: string): string {
  return (phase && MODAL_PHASE_LABEL[phase]) || phase || '读取中';
}

export type ProviderTone = 'default' | 'accent' | 'warn' | 'danger';

export interface ProviderAvailability {
  tone: ProviderTone;
  label: string;
  detail: string;
}

export const PROVIDER_MISSING_HINT =
  '还没有可用的 Provider；在「Provider & Models」里选一个 Provider 和模型。';

/**
 * Whether the Provider behind the Agent and the「AI 生成」sample prompts can be used right now.
 * `error` is the request failure itself (server down, 403 on a non-local client).
 */
export function providerAvailability(
  settings: AgentModelSettings | null | undefined,
  error?: string,
): ProviderAvailability {
  if (error) return { tone: 'danger', label: '不可达', detail: error };
  if (!settings) return { tone: 'default', label: '读取中', detail: '正在读取 Provider 设置…' };
  const provider = settings.provider;
  if (!provider) return { tone: 'default', label: '未配置', detail: PROVIDER_MISSING_HINT };
  if (!provider.compatible) {
    return {
      tone: 'danger',
      label: '协议不兼容',
      detail: `${provider.name} 的 wire_api 不是 responses，Codex 用不了它。`,
    };
  }
  if (settings.models_status === 'error') {
    return {
      tone: 'danger',
      label: '不可达',
      detail: settings.models_detail || `${provider.name} 没有返回模型列表。`,
    };
  }
  if (settings.validation.status === 'invalid') {
    return { tone: 'danger', label: '模型不可用', detail: settings.validation.detail };
  }
  if (settings.models_status === 'stale') {
    return {
      tone: 'warn',
      label: '缓存可用',
      detail: settings.models_detail || '连接失败，模型列表取自缓存。',
    };
  }
  if (settings.validation.status === 'valid') {
    return { tone: 'accent', label: '可用', detail: settings.validation.detail };
  }
  return {
    tone: 'warn',
    label: '未验证',
    detail: settings.validation.detail || '无法读取模型列表，发送前无法预检。',
  };
}
