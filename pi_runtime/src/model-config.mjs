import { readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join, resolve } from 'node:path';

import { getAgentDir, ModelRuntime, VERSION as CODING_AGENT_VERSION } from '@earendil-works/pi-coding-agent';
import { clampThinkingLevel } from '@earendil-works/pi-ai';

import { compactError } from './util.mjs';

export const PI_CORE_VERSION = '1.7.0';
export const CODING_AGENT_RUNTIME_VERSION = CODING_AGENT_VERSION;

export function resolveAgentDir(env = process.env) {
  const explicit = String(env.PI_CODING_AGENT_DIR || '').trim();
  if (explicit) return resolve(explicit.replace(/^~(?=$|\/)/, homedir()));
  return getAgentDir();
}

function readJson(path, fallback = {}) {
  try {
    const value = JSON.parse(readFileSync(path, 'utf8'));
    return value && typeof value === 'object' ? value : fallback;
  } catch {
    return fallback;
  }
}

export async function createModelRuntime({ agentDir } = {}) {
  const dir = agentDir ? resolve(agentDir) : resolveAgentDir();
  const runtime = await ModelRuntime.create({
    authPath: join(dir, 'auth.json'),
    modelsPath: join(dir, 'models.json'),
    modelsStorePath: join(dir, 'models-store.json'),
    allowModelNetwork: false,
    refreshOnCreate: false,
  });
  return { runtime, agentDir: dir, settingsPath: join(dir, 'settings.json') };
}

export async function resolveDefaultModel({ agentDir } = {}) {
  const { runtime, agentDir: directory, settingsPath } = await createModelRuntime({ agentDir });
  const settings = readJson(settingsPath);
  const wantedProvider = String(settings.defaultProvider || '').trim();
  const wantedModel = String(settings.defaultModel || '').trim();
  const warnings = [];
  const runtimeError = runtime.getError();
  if (runtimeError) warnings.push(String(runtimeError));

  let model;
  let providerId = wantedProvider;
  let modelId = wantedModel;
  let selectionSource = 'settings';

  if (wantedProvider && wantedModel) {
    model = runtime.getModel(wantedProvider, wantedModel);
    if (!model) {
      throw new Error(
        `Pi 默认模型 ${wantedProvider}/${wantedModel} 不在模型目录中；`
        + '请运行 pi --list-models 检查，或修改 ~/.pi/agent/settings.json',
      );
    }
    let available = [];
    try {
      available = await runtime.getAvailable(wantedProvider);
    } catch (error) {
      throw new Error(
        `无法检查 Pi 默认模型的凭据：${compactError(error)}；`
        + '请运行 pi auth check 或 pi auth login',
      );
    }
    if (!available.some((item) => item.provider === wantedProvider && item.id === wantedModel)) {
      throw new Error(
        `Pi 默认模型 ${wantedProvider}/${wantedModel} 没有可用凭据；`
        + '请在终端运行 pi auth check 或 pi auth login',
      );
    }
  } else {
    selectionSource = 'first-available';
    let available = [];
    try { available = await runtime.getAvailable(); } catch (error) { warnings.push(compactError(error)); }
    if (!available.length) {
      throw new Error('Pi 没有可用模型；请先运行 pi auth login，或配置 ~/.pi/agent/models.json');
    }
    model = available[0];
    providerId = model.provider;
    modelId = model.id;
    if (wantedProvider || wantedModel) {
      warnings.push('Pi settings.json 只配置了 Provider 或 Model 其中一项，已改用第一个可用模型');
    }
  }

  let thinkingLevel = 'medium';
  try { thinkingLevel = clampThinkingLevel(model, 'medium'); } catch { /* model without thinking support */ }

  return {
    runtime,
    agentDir: directory,
    settingsPath,
    model,
    providerId: String(providerId || model.provider),
    modelId: String(modelId || model.id),
    modelName: String(model.name || model.id),
    thinkingLevel,
    selectionSource,
    warnings,
  };
}

export async function resolveModelSelection({ agentDir, providerId, modelId } = {}) {
  const provider = String(providerId || '').trim();
  const wanted = String(modelId || '').trim();
  if (!provider || !wanted) return null;
  const { runtime, agentDir: directory, settingsPath } = await createModelRuntime({ agentDir });
  const model = runtime.getModel(provider, wanted);
  if (!model) {
    throw new Error(`保存的会话模型 ${provider}/${wanted} 不在当前 Pi 模型目录中`);
  }
  const available = await runtime.getAvailable(provider);
  if (!available.some((item) => item.provider === provider && item.id === wanted)) {
    throw new Error(`保存的会话模型 ${provider}/${wanted} 没有可用凭据`);
  }
  let thinkingLevel = 'medium';
  try { thinkingLevel = clampThinkingLevel(model, 'medium'); } catch { /* no thinking support */ }
  return {
    runtime,
    agentDir: directory,
    settingsPath,
    model,
    providerId: provider,
    modelId: wanted,
    modelName: String(model.name || wanted),
    thinkingLevel,
    selectionSource: 'session',
    warnings: [],
  };
}

export async function listAvailableModels({ agentDir } = {}) {
  const { runtime, agentDir: directory } = await createModelRuntime({ agentDir });
  const warnings = [];
  const runtimeError = runtime.getError();
  if (runtimeError) warnings.push(String(runtimeError));
  let available = [];
  try {
    available = await runtime.getAvailable();
  } catch (error) {
    throw new Error(`无法读取 Pi 模型列表：${compactError(error)}`);
  }
  const models = available.map((model) => ({
    provider_id: String(model.provider),
    model_id: String(model.id),
    model_name: String(model.name || model.id),
    reasoning: Boolean(model.reasoning),
    input: Array.isArray(model.input) ? model.input.map(String) : [],
    context_window: Number(model.contextWindow || 0),
    max_tokens: Number(model.maxTokens || 0),
  })).sort((left, right) => (
    left.provider_id.localeCompare(right.provider_id)
    || left.model_id.localeCompare(right.model_id)
  ));
  return { runtime, agentDir: directory, models, warnings };
}

export function modelSummary(resolved) {
  return {
    provider_id: resolved.providerId,
    model_id: resolved.modelId,
    model_name: resolved.modelName,
    selection_source: resolved.selectionSource,
  };
}

