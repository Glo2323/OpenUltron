# iPhone and Android: what each app does

Ultron on iPhone is the installable web app: your PC serves it over Tailscale and you
add it to the Home Screen. Ultron on Android is a native app (`android/`). Both show the
same HUD (`frontend/src/pages/UltronPage.tsx`) and use the same brain on your PC.

## What was different before this work (2026-12-22, commit `cccaee8`)

| Android feature | On iPhone before | Cause |
|---|---|---|
| Phone HUD, looks, colours, settings | Partly: some symbols and Hindi text were garbled | File saved with the wrong encoding in the merge |
| My PC and Activity tabs | Always empty | Stats were never fetched on a phone |
| Humanoid look | Never appeared | The PC's security headers refused the frame |
| Pilot | "Needs Android 11"; the earlier PC Pilot and Stop buttons were gone | New phone layout replaced the old one |
| Link by QR code | Scanner failed | Decoder was Android code |
| Answers without the PC (your own AI keys) | Failed | The PC's security headers blocked every AI service |
| Copy or paste a key, open the key page | Failed | Android code |
| Keys encrypted on the phone | Plain text in the browser's storage | Android Keystore only |
| Instant commands | Sent to the AI, which can't do them | Android code |
| Weather, news and web search without the PC | Failed | Security headers; Android code |
| Voice without the PC | Failed on the Home Screen | iOS has no speech recognition there; the fallback needs the PC |
| Memory without the PC, camera, both cameras, languages | Worked, or falls back as on Android | |
| Gemma on the phone | Offered, but failed | Android code |
| Chat made without the PC joins the shared history | Only if an address was saved | |

## What each app does now

| Feature | Android | iPhone web app |
|---|---|---|
| Phone HUD, orb and humanoid looks, themes, languages, settings | Yes | Yes |
| Chat, shared history, memory | Yes | Yes |
| Voice in and out | Phone's recogniser and voice | Recorder, then your PC or Google writes it down; iPhone or PC voice |
| Answers without the PC | OpenRouter, NVIDIA, Google, Claude, OpenAI, another address, Gemma | OpenRouter, Google, Claude, OpenAI |
| Keys on the phone | Android Keystore | Encrypted in the browser with a key that can't be exported |
| Camera questions | Back, front or both | Back or front; both only where the iPhone allows it |
| Link to the PC | QR code or typed | QR code, private link or typed |
| My PC, Activity, approvals, Stop | Yes | Yes |
| Pilot | Uses your phone's apps | Uses your PC. Apple allows no app to use other apps |
| Notifications when done, reminders from the PC | Yes | Yes, once the app is on the Home Screen (iOS 16.4 or later) |
| Work goes on when the phone is locked | The PC finishes it | The PC finishes it and the app catches up |
| Weather, news, web search without the PC | Yes | Weather yes; news and search come from Wikipedia |
| Timers and alarms | Clock app | Your PC's reminders when linked, a shortcut, or in the app while it is open |
| Volume, media keys, flashlight, battery | Yes | Through shortcuts you add; flashlight also with the camera where Safari allows it |
| Open an app, call, text, directions | Yes | Yes, with one tap |

## iPhone shortcuts

Settings, **iPhone shortcuts** lists nine small shortcuts and the steps to make each in
Apple's Shortcuts app. Tick the ones you made. Ultron can start a shortcut but can't see
whether it worked, so it never says that it did.

## What a web app can't do on an iPhone

- Use or read other apps, open Settings pages, or listen while it is closed.
- Open another app without a tap from you.
- Run Gemma on the phone. NVIDIA and custom AI addresses work only through the PC,
  because NVIDIA doesn't accept calls from web pages.
- Keep an in-app timer running while it is closed.

Encryption protects the stored keys, not a phone that is unlocked in someone else's hands.
As on Android, linking a phone copies the PC's free AI keys to it. **Unpair all phones** on
the PC locks phones out of the PC; also delete a key at its service if you lose the phone.

## When the connection breaks

Each prompt from the phone has its own id. The PC finishes it even if the app is
suspended, and the app then asks how it ended: `running`, `done`, `failed`, `stopped`
or `unknown` (for example after the PC restarted). Ultron says "done" only for `done`.
**Stop** ends it before its next step; a step that already started still finishes.
