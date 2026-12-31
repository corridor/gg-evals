import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import './fonts';
import { App } from './App';
import './corridor-tokens.css';
import './styles/theme.css';
// The colour that is yours. Each file in styles/schemes is one; this line picks it.
import './styles/schemes/corridor.css';
import './styles/controls.css';
import './styles/shell.css';
import './styles/scores.css';
import './styles/run.css';
import './styles/first.css';
import './styles/evals.css';
import './styles/pages.css';
import './styles/results.css';
import './styles/share.css';
import './styles/agents.css';
import './styles/add-help.css';
import './styles/other-model.css';
import './styles/connect.css';
import { startTheme } from './theme';

startTheme();

const root = document.getElementById('root');
if (root) {
  createRoot(root).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}
