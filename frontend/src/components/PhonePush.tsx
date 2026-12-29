import { useEffect, useState } from 'react';
import { disablePush, enablePush, isSubscribed, pushInfo, pushSupported, showText, testPush, type PushInfo } from '../lib/push';

/** Web app, Settings: notifications on this phone, and what they may show. */
export function PhonePush() {
  const [on, setOn] = useState(false);
  const [info, setInfo] = useState<PushInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const supported = pushSupported();
  useEffect(() => {
    if (!supported) return;
    void isSubscribed().then(setOn, () => undefined);
    void pushInfo().then(setInfo, () => undefined);
  }, [supported]);

  const run = async (work: () => Promise<PushInfo | void>, says = '') => {
    setBusy(true);
    setNote('');
    try {
      const now = await work();
      if (now) setInfo(now);
      if (says) setNote(says);
    } catch (e) {
      setNote((e as Error).message);
    }
    setOn(await isSubscribed().catch(() => false));
    setBusy(false);
  };
  const test = async () => {
    const r = await testPush();
    if (!r.sent) throw new Error(r.error || (r.failed ? 'The push service refused it. Switch notifications off and on again.' : 'Your PC doesn’t know this phone any more. Switch notifications off and on again.'));
  };

  if (!supported) return <p className="jv-hint">This browser can’t show notifications. On an iPhone, add Ultron to the Home Screen first and open it from there.</p>;
  return (
    <>
      <p className="jv-hint">Ultron can tell you when it has finished what you asked here, needs your approval, or has a reminder. Never while this app is on screen.</p>
      <div className="ps-card">
        <label className="ps-row">
          <span><b>Notifications</b><small>{on ? 'On for this phone' : 'Off'}</small></span>
          <input type="checkbox" role="switch" checked={on} disabled={busy} onChange={(e) => void run(e.target.checked ? enablePush : disablePush)} />
        </label>
        {on && (
          <label className="ps-row">
            <span><b>Show the text</b><small>The start of the answer appears on your lock screen, on every phone you paired. Off, it only says that there is one</small></span>
            <input type="checkbox" role="switch" checked={!!info?.show_text} disabled={busy} onChange={(e) => void run(() => showText(e.target.checked))} />
          </label>
        )}
      </div>
      {on && <button className="jv-reset" disabled={busy} onClick={() => void run(test, 'Sent. It should arrive in a few seconds.')}>Send a test</button>}
      {note && <p className="jv-hint" role="status">{note}</p>}
    </>
  );
}
