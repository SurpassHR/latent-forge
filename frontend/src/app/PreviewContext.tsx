import { createContext, useContext } from 'react';

const PreviewContext = createContext(false);

export const PreviewProvider = PreviewContext.Provider;

export function usePreviewMode(): boolean {
  return useContext(PreviewContext);
}
