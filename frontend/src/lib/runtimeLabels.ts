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
