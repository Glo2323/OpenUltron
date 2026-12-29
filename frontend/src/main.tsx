// Must stay the first import: fills in crypto.randomUUID before any module uses it.
import './lib/polyfills';
import { StrictMode, Suspense, lazy } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router';
import { ErrorBoundary } from './components/ErrorBoundary';
import { initApiBase } from './lib/api';
import { onPhone, onWebPhone } from './lib/phone';
import { hydrateVault } from './lib/vault';
import { initAnalytics } from './lib/analytics';
import { installConsoleCapture } from './lib/errorReport';
import './index.css';

// Phones only need the voice HUD; desktops load the full app (dashboard, charts,
// settings). Splitting them keeps the mobile startup payload much smaller.
const App = lazy(() => import('./App'));
const UltronPage = lazy(() =>
  import('./pages/UltronPage').then((m) => ({ default: m.UltronPage })),
);
installConsoleCapture();

function applyTheme() {
  try {
    const raw = localStorage.getItem('openjarvis-settings');
    const settings = raw ? JSON.parse(raw) : {};
    const theme = settings.theme || 'system';
    if (theme === 'dark') {
      document.documentElement.classList.add('dark');
      document.documentElement.classList.remove('light');
    } else if (theme === 'light') {
      document.documentElement.classList.add('light');
      document.documentElement.classList.remove('dark');
    }
  } catch { /* use system default */ }
}

applyTheme();

// Fetch the API base URL from the Tauri backend before rendering.
// This ensures ULTRON_PORT is defined in one place (the Rust backend).
// In non-Tauri environments this is a no-op. The phone web app's keys are unlocked first
// too: the first screen depends on whether this phone is paired.
Promise.all([initApiBase(), onWebPhone() ? hydrateVault(true) : undefined]).finally(() => {
  // Kick off analytics init in the background — it's never awaited so
  // a slow/failed identity fetch never delays UI render.
  void initAnalytics();

  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <ErrorBoundary>
        <BrowserRouter>
          <Suspense
            fallback={
              <div
                role="status"
                style={{
                  minHeight: '100vh',
                  display: 'grid',
                  placeItems: 'center',
                  background: '#070b11',
                  color: '#ff2a1f',
                  fontFamily: '"Cascadia Mono", Consolas, monospace',
                  letterSpacing: '.2em',
                }}
              >
                LOADING ULTRON…
              </div>
            }
          >
            {/* Phones are the Ultron HUD only: no desktop setup, dashboard or updater. */}
            {onPhone() ? <UltronPage /> : <App />}
          </Suspense>
        </BrowserRouter>
      </ErrorBoundary>
    </StrictMode>,
  );
});
