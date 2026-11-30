import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Badge, Button, Field, Input, useToast } from '@xmsthc/studio-ui';
import { useCaptionBackend } from '../../api/hooks';
import { useStudioSource } from '../../app/DataSourceContext';
import { useWorkspaceNavigate } from '../../app/useWorkspaceNavigate';
import { queryKeys } from '../../app/query';
import type { CaptionBackendInput, CaptionLocalConfig, CaptionOpenAIConfig } from '../../api/types';
import styles from './BackendSettings.module.css';

const EMPTY_LOCAL: CaptionLocalConfig = {
  models_dir: '', model_file: '', mmproj_file: '', port: 8765, llama_server: '',
};
const EMPTY_OPENAI: CaptionOpenAIConfig = {
  base_url: '', model: '', has_api_key: false, max_tokens: 512, timeout: 180,
  temperature: 0.6, top_p: 0.9,
};

export function CaptionBackendPanel() {
  const source = useStudioSource();
  const client = useQueryClient();
  const navigate = useWorkspaceNavigate();
  const { pushToast } = useToast();
  const query = useCaptionBackend();
  const data = query.data;
  const [backend, setBackend] = useState<'local' | 'openai'>('local');
  const [local, setLocal] = useState<CaptionLocalConfig>(EMPTY_LOCAL);
  const [openai, setOpenai] = useState<CaptionOpenAIConfig>(EMPTY_OPENAI);
  const [apiKey, setApiKey] = useState('');
  const [busy, setBusy] = useState('');
  const [detail, setDetail] = useState('');
  const hydrated = useRef(false);

  useEffect(() => {
    if (!data || hydrated.current) return;
    hydrated.current = true;
    setBackend(data.backend);
    setLocal((current) => ({ ...current, ...data.local }));
    setOpenai((current) => ({ ...current, ...data.openai }));
  }, [data]);

  const payload = (): CaptionBackendInput => ({
    backend,
    local,
    openai: { ...openai, ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}) },
  });

  const save = async (thenTest = false) => {
    setBusy(thenTest ? 'test' : 'save');
    setDetail('');
    try {
      const state = await source.saveCaptionBackend(payload());
      client.setQueryData(queryKeys.captionBackend, state);
      setBackend(state.backend);
      setLocal(state.local);
      setOpenai(state.openai);
      setApiKey('');
      if (thenTest) {
        const result = await source.testCaptionBackend();
        setDetail(`${result.reachable ? '可达' : '不可达'} · ${result.url} · ${result.detail}`);
        pushToast({
          message: result.reachable ? '打标后端可达' : `打标后端不可达：${result.detail}`,
          tone: result.reachable ? 'success' : 'danger',
        });
      } else {
        pushToast({ message: '打标后端配置已保存', tone: 'success' });
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : '保存打标后端失败';
      setDetail(message);
      pushToast({ message, tone: 'danger' });
    } finally {
      setBusy('');
    }
  };

  const clearKey = async () => {
    setBusy('save');
    try {
      const state = await source.saveCaptionBackend({ ...payload(), openai: { ...openai, api_key: '' } });
      client.setQueryData(queryKeys.captionBackend, state);
      setOpenai(state.openai);
      pushToast({ message: '已清除打标 API Key', tone: 'success' });
    } catch (error) {
      pushToast({ message: error instanceof Error ? error.message : '清除 API Key 失败', tone: 'danger' });
    } finally {
      setBusy('');
    }
  };

  return (
    <div className={styles.body}>
      <header className={styles.hero}>
        <span>CAPTION / VLM</span>
        <h3>打标后端</h3>
        <p>默认使用内置 JoyCaption；也可以切换到任意 OpenAI 兼容的视觉 LLM。本地服务启停在后端控制页。</p>
      </header>

      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <div><span className={styles.kicker}>01 · BACKEND</span><strong>选择打标方式</strong></div>
          <Badge tone={data?.status.reachable ? 'accent' : 'warn'} dot>
            {data?.status.reachable ? '可达' : '未连接'}
          </Badge>
        </div>
        <div className={styles.modeRow}>
          <button type="button" className={`${styles.modeButton} ${backend === 'local' ? styles.modeActive : ''}`} onClick={() => setBackend('local')}>内置 JoyCaption</button>
          <button type="button" className={`${styles.modeButton} ${backend === 'openai' ? styles.modeActive : ''}`} onClick={() => setBackend('openai')}>OpenAI 兼容 LLM</button>
        </div>
        <div className={styles.statusLine}>
          <span>{data?.status.detail || '正在读取打标后端…'}</span>
          <code>{data?.status.url || ''}</code>
        </div>
      </section>

      {backend === 'local' ? (
        <section className={styles.section}>
          <div className={styles.sectionHead}>
            <div><span className={styles.kicker}>02 · JOYCAPTION</span><strong>本地 llama.cpp</strong></div>
          </div>
          <div className={styles.fields}>
            <Field label="模型目录" hint="留空使用 ./models 或同级 lora-dataset-pipeline/models">
              <Input value={local.models_dir} onChange={(event) => setLocal({ ...local, models_dir: event.target.value })} placeholder="自动查找" />
            </Field>
            <Field label="llama-server 路径" hint="留空从 PATH 查找">
              <Input value={local.llama_server} onChange={(event) => setLocal({ ...local, llama_server: event.target.value })} placeholder="/opt/homebrew/bin/llama-server" />
            </Field>
          </div>
          <div className={styles.fields3}>
            <Field label="模型文件" hint="留空自动选 Q4_K">
              <Input value={local.model_file} onChange={(event) => setLocal({ ...local, model_file: event.target.value })} placeholder="joycaption-q4.gguf" />
            </Field>
            <Field label="mmproj 文件" hint="留空自动查找">
              <Input value={local.mmproj_file} onChange={(event) => setLocal({ ...local, mmproj_file: event.target.value })} placeholder="mmproj.gguf" />
            </Field>
            <Field label="端口">
              <Input type="number" min={1024} max={65535} value={local.port} onChange={(event) => setLocal({ ...local, port: Math.max(1024, Number(event.target.value) || 8765) })} />
            </Field>
          </div>
          <p className={styles.hint}>内置服务会按需启动，并在同一进程内复用；在后端控制页可以手动启动/停止。</p>
        </section>
      ) : (
        <section className={styles.section}>
          <div className={styles.sectionHead}>
            <div><span className={styles.kicker}>02 · OPENAI COMPATIBLE</span><strong>视觉 LLM endpoint</strong></div>
          </div>
          <div className={styles.fields}>
            <Field label="Base URL" hint="例如 https://api.openai.com/v1 或 http://127.0.0.1:1234/v1">
              <Input value={openai.base_url} onChange={(event) => setOpenai({ ...openai, base_url: event.target.value })} placeholder="https://…/v1" />
            </Field>
            <Field label="模型" hint="可手填；检测连接后会用 /models 校验">
              <Input value={openai.model} onChange={(event) => setOpenai({ ...openai, model: event.target.value })} placeholder="gpt-4o-mini / qwen-vl …" />
            </Field>
          </div>
          <div className={styles.fields}>
            <Field label="API Key" hint={openai.has_api_key ? '已保存；留空保持不变' : '只保存在本机 data/caption.json' }>
              <Input type="password" value={apiKey} onChange={(event) => setApiKey(event.target.value)} placeholder={openai.has_api_key ? '已保存' : 'sk-…'} />
            </Field>
            <Field label="max tokens">
              <Input type="number" min={16} max={8192} value={openai.max_tokens} onChange={(event) => setOpenai({ ...openai, max_tokens: Math.max(16, Number(event.target.value) || 512) })} />
            </Field>
          </div>
          <div className={styles.fields3}>
            <Field label="timeout（秒）">
              <Input type="number" min={10} max={1800} value={openai.timeout} onChange={(event) => setOpenai({ ...openai, timeout: Math.max(10, Number(event.target.value) || 180) })} />
            </Field>
            <Field label="temperature">
              <Input type="number" step="0.1" min={0} max={2} value={openai.temperature} onChange={(event) => setOpenai({ ...openai, temperature: Math.max(0, Math.min(2, Number(event.target.value) || 0)) })} />
            </Field>
            <Field label="top_p">
              <Input type="number" step="0.05" min={0} max={1} value={openai.top_p} onChange={(event) => setOpenai({ ...openai, top_p: Math.max(0, Math.min(1, Number(event.target.value) || 0)) })} />
            </Field>
          </div>
          {openai.has_api_key && <Button size="sm" variant="quiet" onClick={() => void clearKey()} disabled={Boolean(busy)}>清除已保存的 API Key</Button>}
          <p className={styles.hint}>请求会发送到 <code>/v1/chat/completions</code>，图片以 image_url 传入；API Key 不会返回浏览器。</p>
        </section>
      )}

      <div className={styles.actions}>
        <Button variant="primary" icon="check" onClick={() => void save()} disabled={Boolean(busy)}>{busy === 'save' ? '保存中…' : '保存配置'}</Button>
        <Button icon="server" onClick={() => void save(true)} disabled={Boolean(busy)}>{busy === 'test' ? '检测中…' : '保存并检测'}</Button>
        <Button icon="play" onClick={() => navigate('/runtimes')}>去后端控制</Button>
      </div>
      {detail && <p className={styles.hint}>{detail}</p>}
    </div>
  );
}
