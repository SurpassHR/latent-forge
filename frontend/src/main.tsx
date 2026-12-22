import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import './styles/flow.css';
import './styles/mask-desk.css';
import App from './App';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>
);
