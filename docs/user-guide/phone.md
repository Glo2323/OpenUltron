# Phone app

Ultron can run on your phone as an installable web app (PWA) that talks to the
Ultron server on your PC. The PC keeps doing the work -- your models, tools,
files, memory and history stay there -- and the phone becomes a private remote
control for it.

This page covers the phone web app, pairing, voice and camera use, and Web Push
notifications. The separate native Android shell (`android/`) is documented in
[`android/README.md`](https://github.com/codeWithNitish01/OpenUltron/blob/main/android/README.md).

---

## Overview

### What it does

- Opens the Ultron HUD on a phone with the same look and voice controls as the
  desktop HUD, sized for a small screen.
- Shares one chat history between the PC and the phone.
- Lets you talk to Ultron by voice or send typed messages.
- Can use the phone camera for vision questions ("what is this?").
- Sends a browser notification when a request you started from the phone
  finishes while the app is closed or in the background.
- Pushes reminders and the morning brief to the phone.

### What it does not do

- It does not run a model on the phone. The PC's Ultron server answers.
- It does not expose the rest of the desktop API. A paired phone can call only
  the Ultron assistant, speech and plain chat routes.
- It does not open Ultron to the public internet. The connection is over your
  private Tailscale network.

### How the pieces fit together

```
Phone (PWA)  --HTTPS via Tailscale-->  PC: uvicorn Ultron server
   |                                     |
   |  X-Ultron-Phone: <pairing key>       |-- phone_link guard middleware
   |                                     |-- Ultron brain / speech / chat
   +-- browser push service <-------------+-- push_notify (Web Push, VAPID)
```

- The PC serves the phone app's static shell so the phone can load it before it
  has a pairing key.
- Every API request from the phone must carry the pairing key in the
  `X-Ultron-Phone` header.
- Web Push uses the browser's free push service. Ultron authenticates with a
  VAPID key generated on your PC; no account or paid gateway is involved.

---

## Installation

### Requirements

| Requirement | Needed? | Notes |
|---|---|---|
| Windows 10/11 PC running the Ultron server | Required | macOS/Linux work for the server too; the phone part is platform-independent |
| [Tailscale](https://tailscale.com/download) on the PC | Required | Provides the private HTTPS address; signed in |
| Tailscale on the phone | Required | Same Tailscale account as the PC |
| A phone with a modern browser | Required | Android Chrome/Edge, or iPhone Safari (iOS 16.4+ for Web Push) |
| A microphone | Optional | For voice input |
| A camera | Optional | For vision questions |
| `pywebpush`, `py-vapid`, `cryptography` | Required for notifications | Installed with Ultron's Python dependencies |

### 1. Install and start Ultron on the PC

Follow [Installation](install.md). Then start the server (or the desktop app) on
the PC as usual.

### 2. Install Tailscale

1. Install Tailscale on the PC and sign in.
2. Install the Tailscale app on the phone and sign in with the **same account**.
3. Keep Tailscale connected on both devices while using the phone app.

### 3. Build the phone web app

The phone app is the same frontend build the PC serves. If you use a released
desktop build this is already done. From source:

```powershell
cd frontend
npm install
npm run build
```

### 4. Expose the Ultron server to your tailnet

In a terminal on the PC, run the command shown by the pairing screen. It looks
like this (use the port your Ultron server listens on):

```powershell
tailscale serve --bg 8000
```

`tailscale serve` keeps the traffic inside your tailnet and serves it over
HTTPS at `https://<your-pc>.<your-tailnet>.ts.net`. It does not publish Ultron
to the public internet. You only need to run this once; `--bg` keeps it running.

### 5. Pair the phone

1. On the PC, open Ultron **Settings > Phone** and press **Pair my phone**.
2. Copy the setup link (or the manual pairing key).
3. Open the link on the phone. It looks like
   `https://<pc>.<tailnet>.ts.net/ultron#pair=<key>` -- the key is in the URL
   fragment, so it is never sent to the server in a request log.
4. Use the phone browser menu to **Add to Home Screen**. On iPhone this is
   required before notifications can work.
5. If the home-screen app asks for the key separately (iOS keeps its own
   storage for installed apps), paste the manual pairing key from the PC.
6. In the phone app open **Settings > Phone** and press **Save and connect**.
   It should say `linked`.

### 6. Verify the installation

- The phone shows the Ultron HUD and can answer "hello".
- **Settings > Phone** on the phone says `linked`.
- On the PC, `GET /v1/ultron/phone` returns `{"paired": true}`.
- To test notifications: on the phone, **Settings > Phone notifications**,
  press **Notify me when Ultron is done**, allow notifications, then press
  **Send test notification**. You should get a notification within a few
  seconds.

### Optional configuration

- **Notifications**: on by default once subscribed; turn them off with
  **Turn off notifications**.
- **Vision**: grant the camera permission when the browser asks.
- **Voice input**: grant the microphone permission when the browser asks.
- **Environment overrides**: `OPENJARVIS_HOME` moves Ultron's data directory
  (pairing key, VAPID key, database); `ULTRON_VAPID_PRIVATE_KEY_PATH` points at an
  existing VAPID private key.

---

## Usage

### Opening the app

Open the installed home-screen app, or `https://<pc>.<tailnet>.ts.net/ultron`
in the phone browser. Tailscale must be connected on the phone.

### Talking to Ultron

- **Type** a message and send it, or
- **Press the mic** and speak. On a phone browser Ultron uses the browser's
  speech recognition; in the native Android shell it uses the phone's own
  recognizer.
- Ultron answers with the PC's model and speaks the reply with the browser's
  speech synthesis (or the phone's voice in the native shell).

### Vision

Ask about what the camera sees ("what is this?", "read this label"). The phone
asks for camera access the first time and sends one frame to the PC with the
question.

### Notifications

- A notification is sent when a request **from the phone** finishes while the
  app is not in the foreground.
- A reply that needs your approval arrives as **"Ultron needs your approval"**.
- Reminders and the morning brief are pushed too.
- Tapping a notification opens `/ultron`.

### Settings

| Setting | What it does |
|---|---|
| Pairing key | The key from the PC; required to reach the PC |
| PC address | Tailscale address (native shell only; the web app knows its own origin) |
| Save and connect | Saves the key and tests the connection |
| Forget this phone's key | Removes the key from this phone |
| Notify me when Ultron is done | Subscribes this phone to Web Push |
| Send test notification | Sends a test push and reports how many devices got it |
| Turn off notifications | Unsubscribes this phone from Web Push |

On the PC, **Settings > Phone** shows the pairing key and the exact
`tailscale serve` command, and can unpair every phone at once.

### Common workflows

**Ask from the sofa:** pair once, keep Tailscale on, then talk to Ultron from
the phone. The PC does the work and the shared history shows the exchange on
both devices.

**Get notified about a long request:** start a request from the phone, lock the
phone, and wait for the notification. The PC keeps working.

**Use the camera:** ask "what am I looking at?", allow the camera, and point it
at the object.

### Error messages

| Message | Meaning |
|---|---|
| `Phone not paired` | The request had no valid `X-Ultron-Phone` key. Pair again from the PC. |
| `This route is not available to a paired phone` | The phone tried a desktop-only API route. |
| `Origin not allowed` | A foreign web page tried to call Ultron; only the desktop origins and the paired phone are allowed. |
| `Host not allowed` | The request was addressed to another host without a pairing key. |
| `Service worker did not become ready` | The PWA shell could not install. Reload, check Tailscale, and check the server log. |
| `Notification permission was not granted` | The browser denied notifications. Allow them in the browser/site settings. |
| `Could not get the notification key from the PC` | The phone is not connected to the PC. Check the pairing and Tailscale. |
| `The PC did not accept the notification subscription` | The subscription was rejected; retry, or check the server log. |

---

## Security

### Authentication

- **Pairing key**: a random URL-safe secret made on the PC
  (`~/.openjarvis/phone.key`) and compared in constant time. Every phone API
  request must send it in `X-Ultron-Phone`.
- **Tailscale**: device identity and transport encryption between phone and PC.
  Only devices in your tailnet can reach the server at all.
- **Desktop API key** (if configured): the phone uses its pairing key instead of
  the PC's local API key, and only for phone-scoped routes.
- **Owner lock**: separate from phone pairing; it restricts who can change or
  restart Ultron.

### What a paired phone can reach

Only:

- `/v1/ultron/*` -- the Ultron assistant, history, status and phone routes,
- `/v1/speech/*` -- speech-to-text and text-to-speech,
- `/v1/chat/completions` -- plain chat.

Everything else (models, agents, settings, channels, tools) stays PC-only even
with a valid key.

### What is exposed without a key

Only static PWA shell files needed to render the pairing screen: `/`,
`/index.html`, `/ultron`, the manifest, service worker files, icons and built
assets. No API route is public.

### What is protected and where

- The pairing key is stored on the phone (browser storage; the native shell uses
  the Android Keystore vault) and on the PC in `~/.openjarvis/phone.key`.
- Push subscriptions are stored in `ultron.db`; the VAPID private key stays on
  the PC at `~/.openjarvis/push_vapid.pem` (chmod 600 where supported).
- The setup link's key is in the URL fragment, which browsers do not send to
  the server.
- Chat history is stored on the PC.

### Limitations

- Anyone who has the pairing key and tailnet access can act through the phone
  routes. Keep the link and key private.
- A paired phone can ask Ultron to act on the PC with the tools enabled on that
  route; the usual Ultron safety and approval rules still apply.
- If a phone is lost, unpair on the PC (which revokes every phone) and rotate
  any AI keys that were copied to the phone.
- Web Push is delivered by the browser vendor's push service; it sees the
  encrypted payload metadata (timing, size), not the content.

### Disconnecting

- **This phone only:** Settings > Phone > **Turn off notifications** for push,
  and **Forget this phone's key** for API access.
- **Every phone:** on the PC, Settings > Phone > **Unpair all phones**
  (deletes `phone.key`).

---

## Troubleshooting

### The phone cannot load the app

- Check Tailscale is connected on both devices and signed in to the same
  account.
- Check `tailscale serve --bg <port>` is running on the PC.
- Open `https://<pc>.<tailnet>.ts.net/ultron` directly and check the certificate
  shows a valid Tailscale HTTPS page.
- Make sure the PC's Ultron server is running.

### The app loads but says "not linked"

- In Settings > Phone, re-enter the pairing key and press **Save and connect**.
- On the PC, confirm the key still matches (pairing again shows the same key;
  unpairing makes a new one).
- If you just updated the server, reload the app once.

### Pairing link does not fill in the key

- Open the link on the phone, not the PC.
- On iOS, installed home-screen apps have separate storage: paste the manual
  key instead.
- Make sure the link still has the `#pair=...` fragment; copying it from a
  chat that strips fragments loses it.

### No notifications

1. Check the phone granted notification permission (browser site settings).
2. On iPhone, make sure the app was added to the Home Screen first.
3. Press **Send test notification** and read the result:
   - "No phone is subscribed yet" -- press **Notify me when Ultron is done**.
   - "The push service rejected..." -- check the server log for the push
     error; re-subscribe.
   - "Test notification sent to N devices" but nothing appears -- check the
     phone's system notification settings and Do Not Disturb.
4. In **Settings > Phone notifications**, if the PC reports 0 devices, turn
   notifications off and on again.
5. Check that `pywebpush` is installed on the PC (`pip show pywebpush`).

### Voice does not work

- Grant microphone permission to the site.
- On iPhone, Safari needs a user gesture and a secure HTTPS page; Tailscale
  provides HTTPS.
- In the native shell, make sure the Android app's voice plugin is available.

### Camera does not work

- Grant camera permission.
- Some browsers refuse camera access outside HTTPS; use the Tailscale HTTPS
  address.

### "Service worker did not become ready"

- Reload the app; if it persists, clear the site data and pair again.
- Check the server can serve `/sw.js` and `/sw-push.js` (they are public shell
  files).

### Notifications stopped after a server update

- The service worker is regenerated on every frontend build. Reload the app
  once so it picks up the new worker, then re-test.

---

## Testing and limitations

Automated coverage in this repository:

- `tests/test_phone_link.py` -- PWA shell access, pairing, route scoping,
  origin checks, desktop API key interaction.
- `tests/server/test_push_notify.py` -- subscriptions, VAPID public key,
  sending, pruning, test pushes.
- `tests/server/test_ultron_reply_events.py` -- phone reply notifications and
  visibility reporting.
- `frontend/src/lib/phone.test.ts` -- phone detection, pairing links and
  same-origin calls in the browser web app.

Run them with:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_phone_link.py tests/server/test_push_notify.py tests/server/test_ultron_reply_events.py -q
cd frontend
npm test
```

These tests use FastAPI's test client and a mocked browser; they do not
exercise a real phone, real Tailscale, or a real push service. Physical-device
testing (iOS/Android notification delivery, camera and microphone permissions)
is not part of the automated suite and should be checked manually with the
steps above.

Known limitations:

- The PC must be running and reachable over Tailscale.
- iPhone Web Push requires iOS 16.4+ and a home-screen install.
- Push delivery depends on the browser vendor's push service.
- The web app is a remote control, not an offline assistant; offline use is
  limited to the native Android shell's standalone mode.
