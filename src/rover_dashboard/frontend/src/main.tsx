import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App';
import { link } from './link/connection';
import { watchPhotos } from './photos';
import './theme.css';

link.start();
watchPhotos();
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
