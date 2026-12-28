/**
 * Wake *ctx*, or make a new one. An iPhone can leave an audio context asleep after a lock or a
 * call, with a resume() that never answers; waiting for it would leave the microphone button dead.
 */
export async function awake(ctx: AudioContext): Promise<AudioContext> {
  const wake = (c: AudioContext) => Promise.race([c.resume().catch(() => undefined), new Promise((r) => setTimeout(r, 1000))]);
  await wake(ctx);
  if (ctx.state === 'running') return ctx;
  const fresh = new AudioContext();
  await wake(fresh);
  void ctx.close().catch(() => undefined);
  return fresh;
}

/**
 * Call *quit* once *fine* has been false for *seconds* while the page is on screen. A locked phone
 * stands still without anything being wrong, so that time doesn't count. Returns a way to stop.
 */
export function giveUp(fine: () => boolean, quit: () => void, seconds: number): () => void {
  let bad = 0;
  const id = setInterval(() => {
    bad = document.hidden || fine() ? 0 : bad + 1;
    if (bad < seconds) return;
    clearInterval(id);
    quit();
  }, 1000);
  return () => clearInterval(id);
}

const refused = new WeakSet<AudioContext>();

/**
 * Play *src* to its end. A sleeping audio context never reports that end, which left the app
 * "speaking" for good: try to wake it, then go on without sound.
 */
export function playOut(ctx: AudioContext, src: AudioBufferSourceNode): Promise<void> {
  const running = () => {
    if (ctx.state === 'running') refused.delete(ctx);
    else void ctx.resume().catch(() => undefined);
    return ctx.state === 'running';
  };
  if (!running() && refused.has(ctx) && !document.hidden) return Promise.resolve(); // don't wait again for every sentence
  return new Promise((resolve) => {
    const stop = giveUp(running, () => {
      refused.add(ctx);
      src.onended = null;
      src.stop();
      resolve();
    }, 3);
    src.onended = () => (stop(), resolve());
    src.start();
  });
}
