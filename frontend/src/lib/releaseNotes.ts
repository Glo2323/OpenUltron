/**
 * What changed in each version of the phone app, newest first. It ships inside the app, so
 * "What's new" works without internet. A test fails when the app's version has no notes here.
 */
export type Notes = { version: string; items: [title: string, text: string][] };

export const NOTES: Notes[] = [
  {
    version: '1.0.12',
    items: [
      ['Saved chats', 'Open the chat at the top right to start a new one, switch, rename or delete. Each chat remembers only itself.'],
      ['Better alarms', '“Wake me at 5.30 pm” works, and the time stays right when the clocks change.'],
    ],
  },
  {
    version: '1.0.11',
    items: [
      ['Speak Italian', 'Choose Italiano in Settings, Voice and language, and Ultron listens and answers in Italian. Say “yes” and “no” in English for now.'],
      ['A new icon', 'Look for the red orb on your home screen.'],
    ],
  },
  {
    version: '1.0.10',
    items: [
      ['AI keys on older phones', 'Adding an AI key now also works on phones with an older Android System WebView.'],
    ],
  },
  {
    version: '1.0.9',
    items: [
      ['Morning brief', 'Say “morning brief for” and your city once. Ultron tells you the day, the weather and the news, without an AI key.'],
      ['In a routine', 'Say “when I wake up, volume 40 and morning brief”. After that, “good morning” does both.'],
    ],
  },
  {
    version: '1.0.8',
    items: [
      ['Speak Spanish', 'Choose Español in Settings, Voice and language, and Ultron listens and answers in Spanish. Say “yes” and “no” in English for now.'],
      ['Opening and holiday hours', 'Ask when a shop or place is open. Ultron looks it up on the web.'],
      ['Gemma download', 'When the download is waiting for Wi-Fi, Ultron says so.'],
      ['Pilot', 'Ultron notices by itself that you switched Pilot on in Android.'],
      ['Clearer errors', 'When an AI provider doesn’t answer, Ultron says why.'],
    ],
  },
  {
    version: '1.0.7',
    items: [
      ['Routines', 'One phrase does several things. Say “When I say movie time, volume 40 and open Netflix”. Then just say “Movie time”.'],
      ['Teach Ultron a task', 'Say “Let me teach you to …” and do it once in any app. Ultron repeats it when you ask, without an AI. It asks before it sends, buys or deletes, and never learns passwords.'],
      ['Pilot with only a Google key', 'When Google’s first AI is overloaded, Pilot asks a second one.'],
      ['Clearer errors', 'Pilot says which error stopped it.'],
      ['Fixed', 'Ultron no longer reads its own rules out loud.'],
    ],
  },
  {
    version: '1.0.6',
    items: [
      ['Updates from inside the app', 'Ultron tells you when a new version is out and installs it when you say so. Look yourself in Settings, About and help.'],
      ['New Settings', 'Every topic has its own page. Your AI keys are under AI and keys.'],
      ['The voice you choose', 'Male or female now also applies when Ultron speaks with your phone’s own voices.'],
      ['Your language', 'Ultron answers in the language you speak, English or Hindi.'],
      ['Your own look', 'The neural orb is the default. Choose another in Settings, Look and theme, or say “humanoid mode” and “orb mode”.'],
      ['A quicker Pilot', 'It opens the app you name at once and no longer waits for a busy AI at every step. It also swipes through video feeds and does every part of a longer request.'],
      ['Fixed', 'The humanoid no longer stays black on phones short of memory, and the chat never claims it took a picture or sent a message.'],
    ],
  },
  {
    version: '1.0.4',
    items: [
      ['Pilot works inside apps', 'It taps, scrolls and writes, and asks before it posts, sends, buys or deletes.'],
      ['Answers without your PC', 'Weather, news and web search.'],
      ['Memory', 'Say “Remember that I park on level 3”. Later ask “Where did I park?”'],
      ['Timers, alarms and reminders', 'They also work when your clock app only takes alarms.'],
    ],
  },
  {
    version: '1.0.3',
    items: [['Instant commands', 'Alarms, timers, music, volume, flashlight, calls and opening apps, without an AI key.']],
  },
  {
    version: '1.0.2',
    items: [
      ['Pilot', 'Tap the crosshair and say what to do. Ultron taps and types for you.'],
      ['Safer keys', 'Your AI keys are encrypted on the phone.'],
    ],
  },
  {
    version: '1.0.1',
    items: [['Ultron on your phone', 'Talk, type or show it something with the camera. On its own, or linked to your PC.']],
  },
];

const SEEN = 'ultron.notes.seen';

/** The notes to show once after an update. A first install has nothing to compare, so it gets none. */
export function unseenNotes(version: string): Notes | null {
  const mine = version.split('-')[0];
  if (!mine || localStorage.getItem(SEEN) === mine) return null;
  const usedBefore = localStorage.getItem(SEEN) || localStorage.getItem('ultron.setup') || localStorage.getItem('ultron.settings');
  const notes = NOTES.find((n) => n.version === mine);
  if (usedBefore && notes) return notes;
  notesSeen(mine);
  return null;
}
export const notesSeen = (version: string) => localStorage.setItem(SEEN, version.split('-')[0]);
