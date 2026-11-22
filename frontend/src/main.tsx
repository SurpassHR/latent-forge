import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@fontsource-variable/inter';
import '@fontsource-variable/jetbrains-mono';
import './styles/global.css';
import { App } from './app/App';
import { useStudioStore } from './store/studio';

const initialTheme = useStudioStore.getState().theme;
document.documentElement.dataset.theme = initialTheme;
document.documentElement.style.colorScheme = initialTheme;
document.querySelector('meta[name="theme-color"]')
  ?.setAttribute('content', initialTheme === 'light' ? '#f2f2ee' : '#0c0d0f');

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
