import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import './styles.css';
import './reference-flow.css';
import './workbench-theme.css';
import './history.css';
import './chat-shell.css';

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>);
