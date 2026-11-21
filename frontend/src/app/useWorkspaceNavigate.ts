import { useCallback } from 'react';
import { useNavigate, type NavigateOptions, type To } from 'react-router-dom';
import { usePreviewMode } from './PreviewContext';

export function useWorkspaceNavigate() {
  const navigate = useNavigate();
  const preview = usePreviewMode();
  return useCallback((to: To | number, options?: NavigateOptions) => {
    if (preview && typeof to === 'string' && to.startsWith('/')) {
      navigate(`/preview${to}`, options);
      return;
    }
    navigate(to as To, options);
  }, [navigate, preview]);
}
