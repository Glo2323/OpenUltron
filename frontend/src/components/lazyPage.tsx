import { useEffect, useState, type ComponentType } from 'react';
import { useLocation } from 'react-router';

const RELOADED = 'ultron-reloaded';

/** After an update, an open window asks for a page file that is gone: load the new version.
 *  Only if the server answers, or the whole window would be lost. And once per 10 s, so a file
 *  that stays missing doesn't reload forever. */
export async function reloadIfUpdated(stillHere: () => boolean): Promise<void> {
  if (Date.now() - Number(sessionStorage.getItem(RELOADED)) < 10_000) return;
  const up = await fetch('/index.html', { cache: 'no-store' }).then((r) => r.ok, () => false);
  if (!up || !stillHere()) return;
  sessionStorage.setItem(RELOADED, String(Date.now()));
  window.location.reload();
}

/** A page that is loaded when it is opened, and tried again each time it is opened. */
export function lazyPage(load: () => Promise<ComponentType>): ComponentType {
  let Page: ComponentType | null = null;
  return function LazyPage() {
    const [state, setState] = useState<'loading' | 'ready' | 'failed'>('loading');
    const { key } = useLocation(); // changes when the page's link is clicked again
    useEffect(() => {
      if (Page) return;
      let here = true;
      load().then(
        (page) => {
          Page = page;
          if (here) setState('ready');
        },
        (err) => {
          console.error('Page failed to load:', err);
          if (!here) return;
          setState('failed');
          void reloadIfUpdated(() => here);
        },
      );
      return () => {
        here = false;
      };
    }, [key]);
    if (Page) return <Page />;
    if (state !== 'failed') return null;
    return (
      <p role="alert" className="m-auto p-8 text-sm text-center" style={{ color: 'var(--color-text-secondary)' }}>
        This page couldn’t be loaded. Check that Ultron is running, then open it again.
      </p>
    );
  };
}
