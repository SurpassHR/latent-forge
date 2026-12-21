import { useEffect, useState } from 'react';
import { apiClient } from '../../services/apiClient';
import type { ColabAcceleratorOption, ModalGpuOption } from '../../types/flow';
import { FALLBACK_COLAB_CATALOG, FALLBACK_GPU_CATALOG } from './serverConfigDefaults';

export function useServerGpuCatalog() {
  const [gpuCatalog, setGpuCatalog] = useState<ModalGpuOption[]>(FALLBACK_GPU_CATALOG);
  const [colabCatalog, setColabCatalog] = useState<ColabAcceleratorOption[]>(FALLBACK_COLAB_CATALOG);

  useEffect(() => {
    apiClient
      .getGpuCatalog()
      .then((list) => {
        if (Array.isArray(list) && list.length > 0) setGpuCatalog(list);
      })
      .catch(() => {});
    apiClient
      .getColabCatalog()
      .then((list) => {
        if (Array.isArray(list) && list.length > 0) setColabCatalog(list);
      })
      .catch(() => {});
  }, []);

  return { gpuCatalog, colabCatalog };
}
