const SHOWN = 'ultron.bill';
/** The tip pop-up shows itself once a day at most, and only after Ultron has given a few answers. */
export const tipDue = (chat: { role: string }[], nowMs = Date.now()): boolean =>
  chat.filter((c) => c.role === 'ultron').length >= 3 && new Date(Number(localStorage.getItem(SHOWN) ?? 0)).toDateString() !== new Date(nowMs).toDateString();
export const tipShown = (nowMs = Date.now()): void => localStorage.setItem(SHOWN, String(nowMs));
