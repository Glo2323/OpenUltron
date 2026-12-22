import { useState } from 'react';
import { addedShortcuts, markShortcut, NEW_SHORTCUT, SHORTCUTS, shortcutUrl, type Shortcut } from '../lib/webCommands';

/** iPhone: the one-action shortcuts that let Ultron set timers, change the volume and so on. */
export function ShortcutSettings() {
  const [added, setAdded] = useState(addedShortcuts);
  return (
    <fieldset>
      <legend>iPhone shortcuts</legend>
      <p className="jv-hint">
        An iPhone lets a web app set timers, change the volume or skip a song only through Apple’s Shortcuts app. Make the ones you want once, and tick them here. Each has
        one or two actions.
      </p>
      <details>
        <summary>Add shortcuts ({added.length} of {Object.keys(SHORTCUTS).length})</summary>
        <p className="jv-hint">
          In Shortcuts, tap +, add the action below, and give the shortcut exactly this name. “Shortcut Input” is what Ultron sends it.
        </p>
        <a className="jv-reset jv-go" href={NEW_SHORTCUT}>New shortcut</a>
        {(Object.keys(SHORTCUTS) as Shortcut[]).map((s) => (
          <div key={s}>
            <label className="jv-check">
              <input type="checkbox" checked={added.includes(s)} onChange={(e) => setAdded(markShortcut(s, e.target.checked))} />
              <span><b>{SHORTCUTS[s].name}</b><br />{SHORTCUTS[s].steps}</span>
            </label>
            {added.includes(s) && <a className="jv-hint" href={shortcutUrl(s, { timer: '60', alarm: '7:00', volume: '30' }[s as string] ?? '')}>Try it</a>}
          </div>
        ))}
      </details>
    </fieldset>
  );
}
