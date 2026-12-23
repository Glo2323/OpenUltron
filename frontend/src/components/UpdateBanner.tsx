import { useState } from 'react';
import { X } from 'lucide-react';

export interface UpdateInfo {
  version: string;
  url: string;
}

const HIDDEN = 'ultron.update.hidden';

/** A newer Ultron release, found by the desktop app. Installing it happens in the
 *  tray menu. Dismissing hides this version only; the next one shows again. */
export function UpdateBanner({ update }: { update: UpdateInfo | null }) {
  const [hidden, setHidden] = useState(() => localStorage.getItem(HIDDEN) ?? '');
  if (!update || update.version === hidden) return null;
  return (
    <div
      role="status"
      style={{
        position: 'relative', zIndex: 1, alignSelf: 'center', display: 'flex', alignItems: 'center', gap: 12,
        maxWidth: 'calc(100% - 24px)', marginTop: 10, padding: '7px 14px', fontSize: 13,
        border: '1px solid var(--acc)', borderRadius: 999,
        background: 'color-mix(in srgb,var(--acc) 16%,rgba(0,0,0,.5))',
      }}
    >
      <span>Ultron v{update.version} is out. Right-click the tray icon to update.</span>
      <a href={update.url} target="_blank" rel="noreferrer" style={{ color: 'inherit', textDecoration: 'underline' }}>
        What&apos;s new
      </a>
      <button
        type="button"
        aria-label="Dismiss"
        onClick={() => {
          localStorage.setItem(HIDDEN, update.version);
          setHidden(update.version);
        }}
        style={{ display: 'grid', padding: 2, border: 'none', background: 'none', color: 'inherit', cursor: 'pointer' }}
      >
        <X size={14} />
      </button>
    </div>
  );
}
