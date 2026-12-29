import fs from 'fs';
import os from 'os';
import path from 'path';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { VitePWA } from 'vite-plugin-pwa';

// VITE_SUPABASE_ANON_KEY is intentionally NOT required here: a missing key
// disables the savings leaderboard at runtime (see src/lib/supabase.ts) rather
// than failing the build, so the package/app stays publishable without it.
// ultron gui sets the proxy target without exposing an absolute API URL to the
// browser, so requests stay on Vite's origin even on a custom frontend port.
//
// Without that env (a bare `npm run dev`, or a launcher that only spawns Vite)
// Ultron publishes the port it actually bound in ports.json next to its state,
// because 8000 and 5173 are only the first choice: a machine with something else
// on either port moves Ultron, and a proxy pinned to 8000 then answers every
// request with a connection refused that looks exactly like a broken server.
const ultronHome = (): string =>
  process.env.OPENJARVIS_HOME
  || (process.env.XDG_DATA_HOME ? path.join(process.env.XDG_DATA_HOME, 'openjarvis') : path.join(os.homedir(), '.openjarvis'));

const publishedPort = (name: 'api' | 'hud'): number | null => {
  try {
    const ports = JSON.parse(fs.readFileSync(path.join(ultronHome(), 'ports.json'), 'utf8'));
    const port = ports?.[name];
    return typeof port === 'number' && port > 0 && port < 65536 ? port : null;
  } catch {
    // No Ultron state yet (first run, or a plain frontend-only checkout): default.
    return null;
  }
};

const apiPort = publishedPort('api');
const hudPort = publishedPort('hud');
const apiTarget = process.env.OPENJARVIS_VITE_PROXY_TARGET
  || process.env.VITE_API_URL
  || `http://127.0.0.1:${apiPort ?? 8000}`;
const omniTarget = (process.env.OMNIROUTE_URL || 'http://127.0.0.1:20128')
  .replace(/\/v1\/?$/, '')
  .replace(/\/+$/, '');
const omniKey = (process.env.OMNIROUTE_API_KEY || '').trim();

export default defineConfig({
  define: {
    'import.meta.env.VITE_ULTRON_CLOUD_MODEL': JSON.stringify(
      process.env.ULTRON_CLOUD_MODEL || process.env.OMNIROUTE_MODEL || 'ultron-free',
    ),
  },
  resolve: {
    alias: {
      '@': path.resolve(import.meta.dirname, './src'),
    },
  },
  plugins: [
    react(),
    tailwindcss(),
    VitePWA({
      registerType: 'autoUpdate',
      manifest: {
        id: '/ultron',
        name: 'Ultron',
        short_name: 'Ultron',
        description: 'Your PC’s AI assistant, securely in your pocket',
        theme_color: '#070b11',
        background_color: '#070b11',
        display: 'standalone',
        display_override: ['standalone', 'minimal-ui'],
        start_url: '/ultron',
        scope: '/',
        icons: [
          { src: 'pwa-192x192.png', sizes: '192x192', type: 'image/png' },
          { src: 'pwa-512x512.png', sizes: '512x512', type: 'image/png' },
        ],
      },
      workbox: {
        // Web Push / notificationclick handlers live in the public folder so
        // they survive service-worker regenerations on every build.
        importScripts: ['sw-push.js'],
        globPatterns: ['**/*.{js,css,html,ico,png,svg,woff2}'],
        // Desktop-only lazy chunks are large (~1.4 MB raw). Keep them out of
        // the install-time precache so a phone does not download them; they
        // are cached on demand by the runtime route below.
        globIgnores: [
          'assets/App-*.js',
          'assets/App-*.css',
          // The desktop's pages, loaded one by one. A new one belongs in this list.
          'assets/{Chat,Dashboard,Settings,GetStarted,Agents,DataSources,Logs}Page-*.{js,css}',
          'assets/markdown-*.js',
          // Not core-*.js or dist-js-*.js: the phone page needs them to start offline.
          'assets/jsQR-*.js', // only for scanning, which needs the PC anyway
        ],
        navigateFallbackDenylist: [/^\/v1\//, /^\/health/, /^\/dashboard/, /^\/api\//],
        runtimeCaching: [
          {
            urlPattern: /\/assets\/.*\.(?:js|css)$/i,
            handler: 'CacheFirst',
            options: {
              cacheName: 'ultron-assets',
              expiration: { maxEntries: 80, maxAgeSeconds: 60 * 60 * 24 * 30 },
            },
          },
        ],
      },
    }),
  ],
  build: {
    outDir: '../src/ultron/server/static',
    emptyOutDir: true,
    // Preserve the Vite 6 browser baseline for existing desktop webviews.
    target: ['es2020', 'edge88', 'firefox78', 'chrome87', 'safari14'],
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            { name: 'react', test: /node_modules[\\/](react|react-dom)[\\/]/ },
            {
              name: 'markdown',
              test: /node_modules[\\/](react-markdown|rehype-highlight|remark-gfm)[\\/]/,
            },
            // react-router uses use-sync-external-store (also a recharts dependency).
            // Keep it with the router so the phone never pulls in the charts chunk.
            {
              name: 'router',
              test: /node_modules[\\/](react-router|use-sync-external-store)[\\/]/,
            },
          ],
        },
      },
    },
  },
  server: {
    // The same port `ultron gui` published, so the URL the app opens is the one Vite
    // serves. A hard 5173 here would silently serve a second, stale HUD when the
    // published one is elsewhere.
    port: hudPort ?? 5173,
    proxy: {
      // ws: true is required for the /v1/agents/events WebSocket. Without it
      // Vite proxies the HTTP request but not the upgrade, so the socket never
      // opens — no error, no close event, just silence — and every live agent
      // view sits empty in dev while working in a production build.
      '/v1': {
        target: apiTarget,
        changeOrigin: true,
        ws: true,
      },
      '/health': apiTarget,
      '/api': apiTarget,
      // Voice mode talks to the local OmniRoute gateway directly: ~0.3s to
      // first token vs ~4.6s through the agent server's tool-laden prompt.
      '/omni': {
        target: omniTarget,
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/omni/, ''),
        ...(omniKey ? { headers: { Authorization: `Bearer ${omniKey}` } } : {}),
      },
    },
  },
});
