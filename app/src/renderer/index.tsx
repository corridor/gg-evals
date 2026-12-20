import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@fontsource/dm-sans/400.css';
import '@fontsource/dm-sans/500.css';
import '@fontsource/dm-sans/600.css';
import '@fontsource/instrument-serif/400.css';
import { App } from './App';
import './corridor-tokens.css';
import './styles.css';

// The tokens' dark theme is under [data-theme="dark"]; follow the system's setting.
const dark = window.matchMedia('(prefers-color-scheme: dark)');
const followSystem = () => {
  document.documentElement.dataset.theme = dark.matches ? 'dark' : 'light';
};
followSystem();
dark.addEventListener('change', followSystem);

const root = document.getElementById('root');
if (root) {
  createRoot(root).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}
