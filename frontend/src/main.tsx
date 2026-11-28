import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@fontsource-variable/inter';
import '@fontsource-variable/jetbrains-mono';
import { StudioProvider } from '@xmsthc/studio-ui';
import '@xmsthc/studio-ui/styles.css';
import './styles/global.css';
import { App } from './app/App';
import { appLabels } from './app/uiLabels';
import { migrateLegacyUiState } from './app/legacyUiMigration';
import { useStudioStore } from './store/studio';

const initialUi = migrateLegacyUiState();
if (initialUi.cropAspect !== undefined) useStudioStore.setState({ cropAspect: initialUi.cropAspect });
document.documentElement.dataset.studioTheme = initialUi.theme;
document.documentElement.dataset.studioDensity = initialUi.density;
document.documentElement.style.colorScheme = initialUi.theme;
document.querySelector('meta[name="theme-color"]')
  ?.setAttribute('content', initialUi.theme === 'light' ? '#f2f2ee' : '#0c0d0f');

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <StudioProvider
      labels={appLabels}
      storageKey="lora-studio-ui"
      defaultTheme={initialUi.theme}
      defaultDensity={initialUi.density}
    >
      <App />
    </StudioProvider>
  </StrictMode>,
);
