# Phone web app

Your PC serves a web app that turns a phone into a remote control for Ultron. Use it on
an iPhone, or on an Android phone without the [Android app](https://github.com/codeWithNitish01/OpenUltron/blob/main/android/README.md).
The PC does the work: its models, tools, files and history stay there. When the PC is off
or out of reach, the web app can't answer.

## Set it up

You need [Tailscale](https://tailscale.com/download) on the PC and on the phone, signed in
to the same account. It gives the PC a private `https://<pc>.<tailnet>.ts.net` address that
only your own devices can open.

1. On the PC, open Ultron, then **Settings**, **Phone**, and press **Pair my phone**.
2. Open **iPhone, or no app: use the web app** and scan the code with the phone's camera.
   You can also open the link under it on the phone.
3. Add the page to the Home Screen. On an iPhone use Safari's **Share** menu.
4. An iPhone keeps the Home Screen app's storage apart from Safari's, so the app asks for
   the pairing key once more. Paste it and press **Save and connect**.

If you run Ultron from source, build the web app once: `npm run build` in `frontend`.

## Use it

- **Talk:** tap the core and speak. The recording goes to your PC, which writes it down, so
  the PC needs the `desktop` or `speech` extra.
- **Type** in the box below.
- **Show it something:** tap the camera, point it, and ask. One picture goes with each question.

Pilot on the phone, taught tasks, quick commands, the humanoid and answers without the PC
need the Android app.

You can lock the phone while Ultron works. The PC goes on, and the app shows how it ended
when you come back.

## Notifications (optional)

Ultron can notify the phone when it has finished what you asked there, needs your approval,
couldn't finish, or has a reminder or the morning brief.

1. On the PC, install the extra packages. `uv sync` removes extras you leave out, so name
   them all:

    ```
    uv sync --extra desktop --extra voice --extra ultron-desktop --extra browser --extra phone-push
    ```

2. Restart Ultron.
3. On an iPhone (iOS 16.4 or newer), open the app from the Home Screen: Safari itself has no
   notifications for web pages.
4. In the app, open **Settings**, **Notifications**, switch them on, and allow them.

- Nothing is sent while the app is on the phone's screen. If the app was open a moment ago
  and doesn't answer, the notification comes about six seconds later.
- A notification says only that there is something. Turn on **Show the text** to see the
  start of the answer. It can then be read on the lock screen of every phone you paired.
- Apple, Google or Mozilla delivers them, encrypted, without an account. The PC's signing key
  is in `~/.openjarvis/push_vapid.pem`.

## What the phone can reach

| | |
|---|---|
| Without the key | The app's own files: the page, scripts, icons, manifest and service worker |
| With the key | `/v1/ultron/*`, `/v1/speech/*` and `/v1/chat/completions` |
| Never | The rest of the desktop API, and pairing another phone |

- The key is made on the PC and kept in `~/.openjarvis/phone.key`. The phone sends it with
  each request. In the setup link it follows the `#`, a part that browsers never send.
- The web app keeps the key in the browser's storage. It also copies the AI keys your PC
  uses, encrypted on the phone, so it can answer while the PC is off. **Forget this PC and
  its AI keys** under **Settings**, **Your PC** removes them.
- Anyone who has the key and is on your tailnet can ask Ultron to act on the PC. The usual
  approvals still apply. If a phone is lost, press **Unpair all phones** on the PC.

## If something doesn't work

| What you see | What to do |
|---|---|
| The page doesn't open | Switch Tailscale on, on both devices. In a terminal on the PC, `tailscale serve status` should list Ultron's port. |
| "Not linked" | Paste the key again under **Settings**, **Your PC**. Unpairing makes a new key. |
| "Your PC isn't answering" | Check that the PC is awake and Ultron is running. |
| No microphone or camera | Allow it for the page in the browser's settings. |
| No notification | Press **Send a test** under **Settings**, **Notifications**. If it says "Sent", check the phone's own notification settings and focus mode. |
| An old version stays | Close the app and open it twice: the first start fetches the new one. |
