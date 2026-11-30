import { describe, expect, it } from 'vitest';
import type { AgentModelSettings, AgentProvider } from '../api/types';
import { PROVIDER_MISSING_HINT, providerAvailability } from './runtimeLabels';

const PROVIDER: AgentProvider = {
  id: 'custom',
  name: 'Custom Responses',
  base_url: 'http://127.0.0.1:1234/v1',
  wire_api: 'responses',
  source: 'studio',
  editable: true,
  has_token: false,
  auth_kind: 'studio',
  manual_models: [],
  allow_unverified: false,
  is_codex_default: false,
  compatible: true,
};

function settings(patch: Partial<AgentModelSettings> = {}): AgentModelSettings {
  return {
    providers: [PROVIDER],
    provider: PROVIDER,
    models: [],
    models_status: 'ok',
    models_detail: '',
    models_cached: false,
    selection: { provider_id: 'custom', model_id: 'glm-4.6' },
    validation: { status: 'valid', detail: '模型在 Provider 的可用列表中', checked_at: 0, suggestions: [] },
    codex_home: '~/.codex',
    ...patch,
  };
}

describe('providerAvailability', () => {
  it('reports the request failure before anything else', () => {
    expect(providerAvailability(settings({ provider: null }), '服务端不可用')).toEqual({
      tone: 'danger', label: '不可达', detail: '服务端不可用',
    });
  });

  it('waits while the settings are still loading', () => {
    expect(providerAvailability(undefined).label).toBe('读取中');
  });

  it('asks for a provider when none is configured', () => {
    expect(providerAvailability(settings({ provider: null }))).toEqual({
      tone: 'default', label: '未配置', detail: PROVIDER_MISSING_HINT,
    });
  });

  it('rejects providers that cannot speak responses', () => {
    expect(providerAvailability(settings({ provider: { ...PROVIDER, compatible: false } }))).toEqual({
      tone: 'danger',
      label: '协议不兼容',
      detail: 'Custom Responses 的 wire_api 不是 responses，Codex 用不了它。',
    });
  });

  it('surfaces an unreachable provider with the server detail', () => {
    expect(providerAvailability(settings({
      models_status: 'error',
      models_detail: '无法读取模型列表：连接超时',
      validation: { status: 'unknown', detail: '', checked_at: 0, suggestions: [] },
    }))).toEqual({ tone: 'danger', label: '不可达', detail: '无法读取模型列表：连接超时' });
  });

  it('flags a selected model the provider does not list', () => {
    expect(providerAvailability(settings({
      validation: { status: 'invalid', detail: 'Provider 的模型列表中没有 glm-4.6', checked_at: 0, suggestions: [] },
    }))).toEqual({ tone: 'danger', label: '模型不可用', detail: 'Provider 的模型列表中没有 glm-4.6' });
  });

  it('still allows the cached listing but says so', () => {
    expect(providerAvailability(settings({
      models_status: 'stale',
      models_detail: '连接被拒绝',
    }))).toEqual({ tone: 'warn', label: '缓存可用', detail: '连接被拒绝' });
  });

  it('marks a verified model as available', () => {
    expect(providerAvailability(settings())).toEqual({
      tone: 'accent', label: '可用', detail: '模型在 Provider 的可用列表中',
    });
  });

  it('falls back to unverified when the listing says nothing', () => {
    expect(providerAvailability(settings({
      validation: { status: 'unknown', detail: '', checked_at: 0, suggestions: [] },
    }))).toEqual({ tone: 'warn', label: '未验证', detail: '无法读取模型列表，发送前无法预检。' });
  });
});
