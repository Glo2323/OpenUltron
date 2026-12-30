# Android setup guide

Everything you need to run Ultron on your phone. You don't need a PC, and there is a free way to do all of it.

![Ultron on Android: the humanoid, the camera reading a menu, the orb, the AI keys page and linking a PC](https://raw.githubusercontent.com/codeWithNitish01/OpenUltron/main/assets/android-screens.webp)

**Set up:** [1. Install](#1-install-the-app) · [2. Choose an AI](#2-choose-how-ultron-thinks) · [3. First words](#3-say-something) · [4. Pilot](#4-switch-on-pilot) · [5. Link your PC](#5-link-your-pc)

**Phone settings:** [Samsung, Xiaomi, OnePlus and others](#settings-for-your-phone-brand) · [Permissions](#permissions-ultron-asks-for)

**Use it:** [Commands](#what-you-can-say) · [Camera](#use-the-camera) · [Routines](#make-a-routine) · [Teach a task](#teach-ultron-a-task) · [Voice and look](#change-the-voice-and-look)

**Help:** [Privacy](#what-leaves-your-phone) · [Update](#update-or-remove-ultron) · [Fix a problem](#fix-a-problem)

Setting up a computer instead? See the [PC setup guide](voice-assistant.md).

## What you need

- A phone with Android 7 or newer, or Android 11 or newer for Pilot.
- About 5 minutes for the app and a free AI key.
- Internet, unless you choose the AI that runs on the phone.

Ultron for Android is a test version and isn't in the Play Store yet.

## 1. Install the app

1. On your phone, open the [releases page](https://github.com/codeWithNitish01/OpenUltron/releases) and find the newest **Android** release.
2. Under **Assets**, tap the file that ends in `arm64.apk`. It's about 38 MB.
3. Open the downloaded file. Android asks whether your browser may install apps: allow it, go back and tap **Install**.
4. Open **Ultron**.

Download Ultron only from that page.

**Samsung blocks the install?** Newer Galaxy phones have a protection called Auto Blocker. Open **Settings > Security and privacy > Auto Blocker**, switch it off, install Ultron, then switch it on again.

### Permissions Ultron asks for

| Permission | What it's for | When |
|---|---|---|
| Install unknown apps (for your browser) | Installing the file you downloaded | Once, in step 1 |
| Microphone | Talking to Ultron | The first time you tap the orb |
| Camera | Asking about what you see, and scanning your PC's code | The first time you open the camera |
| Accessibility: **Ultron Pilot** | Reading the screen and tapping in other apps | Only if you want Pilot |

To change them later, open your phone's **Settings > Apps > Ultron > Permissions**.

## 2. Choose how Ultron thinks

On the first start, Ultron asks "How should I think?". Pick one. You can add the others later in **Settings > AI and keys**.

| Choice | Good for | What you need |
|---|---|---|
| **AI key** | Most people | A free account at OpenRouter, NVIDIA or Google |
| **On this phone** | Privacy, and no internet | A 2.5 GB download on Wi-Fi. Best with 6 GB of memory or more |
| **Link my PC** | You already use Ultron on your PC | Both devices in Tailscale: see [step 5](#5-link-your-pc) |

### Get a free AI key

1. Tap **AI key**, then the name of a free service.
2. Tap **Open** and sign in on the page that opens.
3. Create a key, give it any name and copy it.
4. Go back to Ultron and tap **Paste my key**. Ultron tries the key before it saves it.

| Service | Its button for a new key | Good to know |
|---|---|---|
| OpenRouter | **Create Key** | No card needed |
| NVIDIA | **Generate API Key** | May ask for your phone number |
| Google | **Create API key** | No card needed, good with photos. On the free plan, Google may use what you send to improve its products |

Add a second free key if you can: Ultron uses it when the first AI is busy.

Claude and OpenAI work too, but they cost money. Ultron uses them only after you switch them on and accept the cost warning.

**Making a video?** Hide your keys and the PC linking code. Anyone who sees a key can use it.

### Use the AI on your phone

1. Tap **On this phone**, then **Download (2.5 GB, on Wi‑Fi)**. You can leave Ultron while it downloads.
2. When it's ready, Ultron uses Google Gemma when there is no internet or no key. To use it every time, tick **Always use Gemma first**.

It's private, but slower and less smart than an AI key, and it uses more battery.

## 3. Say something

Tap the orb, allow the microphone and say:

- "Set a timer for 10 minutes."
- "Turn on the flashlight."
- "Will it rain tomorrow?"

You can also type at the bottom. Tap the orb again to interrupt an answer.

To start with your voice instead of a tap, switch on **Settings > Voice and language > Say "Ultron" to start**. It works while Ultron is open.

## 4. Switch on Pilot

Pilot taps, types and scrolls in other apps for you. It's optional, and it needs Android 11 or newer.

Android protects this setting, so on most phones you allow it in three parts. You only do this once.

**Part 1: try the switch**

1. In Ultron, tap the crosshair, then **Open Android settings**.
2. Tap **Installed apps** or **Downloaded apps**, then **Ultron Pilot**.
3. Turn the switch on and tap **Allow**.

If it's on now, go straight to part 3. If Android says "Restricted setting", or the switch is grey, tap **OK** and do part 2. Try the switch first: Android shows the option in part 2 only after that.

**Part 2: allow restricted settings**

1. Open your phone's **Settings > Apps > Ultron**. Or hold your finger on the Ultron icon and tap **App info**.
2. Tap the three dots at the top right, then **Allow restricted settings**. No three dots? Scroll to the bottom of the page and look there.
3. Confirm with your PIN or fingerprint.
4. Do part 1 again. The switch works now.

**Part 3: start it**

1. Go back to Ultron and tap **Start Pilot**. If you don't see it, tap the crosshair first.
2. Say "Open Clock and set an alarm for 7."

### Settings for your phone brand

The menus have different names on each brand, and they can change with an update. Can't find one? Type "accessibility" in the search box at the top of your phone's Settings.

| Phone | Where to switch on Ultron Pilot | Where to allow restricted settings |
|---|---|---|
| **Samsung** | Settings > Accessibility > Installed apps | Settings > Apps > Ultron. Newer phones: at the bottom of the page. Older ones: three dots |
| **Google Pixel, Motorola** | Settings > Accessibility > Downloaded apps | Settings > Apps > See all apps > Ultron > three dots |
| **Xiaomi, Redmi, POCO** | Settings > Additional settings > Accessibility > Downloaded apps | Settings > Apps > Manage apps > Ultron > three dots |
| **OnePlus** | Settings > Accessibility > Installed services or Downloaded apps | Settings > Apps > App info > Ultron > three dots |
| **Oppo, Realme** | Settings > Accessibility > Installed apps or Downloaded apps | Settings > Apps > App management > Ultron > three dots, or at the bottom |
| **Vivo, iQOO** | Settings > Shortcuts & accessibility > Accessibility | Settings > Apps > Ultron > three dots |
| **Honor** | Settings > Accessibility features > Accessibility > Downloaded services | Settings > Apps > Ultron > three dots |

Some OnePlus phones with OxygenOS 15 don't show "Allow restricted settings" at all. Pilot may not work there. Everything else in Ultron does.

**Xiaomi says "An overlapping app is blocking access"?** Switch from gestures to buttons for a moment, under **Settings > Display > Full screen display**. Turn the Pilot switch on, then change it back.

**The switch turns itself off again?** Your phone may be closing Ultron to save battery. Change this setting for Ultron:

| Phone | Battery setting |
|---|---|
| **Samsung** | Settings > Apps > Ultron > Battery > **Unrestricted** |
| **Xiaomi, Redmi, POCO** | Settings > Apps > Manage apps > Ultron > Battery saver > **No restrictions**. In the Security app, also switch on **Autostart** for Ultron |
| **Oppo, Realme** | Settings > Battery > App battery management > Ultron > **Allow background activity** |
| **Vivo, iQOO** | Hold the Ultron icon > App info > Battery usage > **Unrestricted** |
| **Other phones** | Settings > Apps > Ultron > Battery > **Unrestricted** or **Don't optimize** |

### Good to know about Pilot

- Pilot asks before it sends, buys, deletes or installs something.
- It never types passwords and stays out of banking and payment apps.
- **STOP** ends it at once. It also switches itself off after 5 quiet minutes and when the phone locks.
- It can tap the wrong thing, so watch it work.

## 5. Link your PC

This is optional. When your phone is linked, it uses your PC's AI, tools and voice, with one shared chat. When the PC is off, the phone carries on by itself.

1. Set up Ultron on the PC first: [PC setup guide](voice-assistant.md).
2. Install [Tailscale](https://tailscale.com/download) on the PC and the phone, and sign in with the same account on both. Only your own devices can then reach your PC.
3. In Ultron on the PC, open **Settings > Phone** and press **Pair my phone**. A QR code appears, and Ultron connects Tailscale to its own port by itself. If it shows a link to Tailscale's page, open it, allow it and press **Pair my phone** again.
4. On the phone, open **Settings > Your PC > Linked to my PC**, tap **Scan the QR code** and say yes.

If Ultron on the PC shows a command that starts with `tailscale serve`, run it once in a terminal, exactly as shown.

The phone also gets your PC's AI keys, so keep the code to yourself. If you lose the phone, press **Unpair all phones** on the PC and replace your AI keys.

## What you can say

These work at once, even without an AI key:

| You want to | Say |
|---|---|
| Open an app | "Open WhatsApp" |
| Set an alarm or a timer | "Set an alarm for 7:30 am" |
| Get a reminder | "Remind me to call Mom at 5 pm" |
| Control music and sound | "Pause", "Next song", "Volume 40" |
| Use the phone | "Turn on the flashlight", "What's my battery?" |
| Hear your notifications | "Read my notifications", "Any messages from Ravi?" |
| Answer a message | "Reply to Ravi that I'm on my way". Ultron asks before it sends |
| Call someone | "Call" and the number. You press the call button yourself |

With an AI, you can also ask:

| You want to | Say |
|---|---|
| Look something up | "Weather in Pune", "What's in the news?", "Who won the match?" |
| Start your day | "Morning brief for Pune", then just "Morning brief" |
| Remember something | "Remember that I park on level 3" |
| Get it back, or delete it | "Where did I park?", "Forget where I park" |

When your PC is linked, it gets the commands. Add "on my phone" to do them on the phone.

## Hear your messages, and answer them

1. Say "Read my notifications". The first time, Ultron opens Android's own page: switch **Ultron** on there, go back and ask again.
2. Ultron reads the newest five. Say "Any messages from Ravi?" or "Read my WhatsApp messages" to hear only those.
3. Say "Reply to Ravi that I'm on my way". Ultron repeats the message and the name. Say "Yes" or tap **Send it**, and only then it is sent.

You can answer a message as long as it is still in your notifications. Login codes, and anything from bank and password apps, are never read aloud. Android 15 and newer hide some messages from Ultron, and who sent them: then it tells you which app to open.

If Android says "Restricted setting": open Android's **Settings > Apps > Ultron**, tap the three dots at the top right, then **Allow restricted settings**.

## Use the camera

Tap the camera button at the bottom left, point the phone at something and ask about it. You can also tap a suggestion such as **Translate** or **What is this?**.

Not every AI can see pictures. If yours can't, add a free Google key.

## Make a routine

One phrase can do several things:

1. Say "When I say movie time, volume 40, turn off the flashlight and open Netflix."
2. Later, just say "Movie time."

A routine can open one app, as its last step. Ask "What are my routines?" to hear them, or say "Delete the movie time routine."

## Teach Ultron a task

Show Ultron something once, and it repeats it without asking an AI. This uses Pilot, so do [step 4](#4-switch-on-pilot) first.

1. Say "Let me teach you to turn on dark theme."
2. Open the app and wait for "Go ahead".
3. Do the task once, slowly. The bar shows every step it noticed.
4. Press **Done**.
5. From now on, say "Turn on dark theme."

If Ultron misses a touch, press **Tap** on the bar and touch the button again. Use **Back** and **Enter** on the bar too. Say "What have I taught you?" to list your tasks.

Ultron never learns passwords, codes or card numbers.

## Change the voice and look

- **Voice, speed and language:** Settings > Voice and language. You can speak English, Hindi, Brazilian Portuguese, Spanish or Italian. In Spanish and Italian, "yes", "no", "remember", "forget" and "remind me" still have to be in English. Linked to your PC? Set the voice engine to **Phone voice**, because the PC's voices read them with an English accent.
- **Several chats:** open the chat (top right) to start a new one, switch, rename or delete. Each chat remembers only itself. The main chat is shared with your PC when you link it; every other chat is saved only on the phone. Your questions still go to the AI you use, or to your PC when it's linked. You can also say "New chat".
- **Short or detailed answers, and what Ultron calls you:** Settings > Conversation.
- **Orb or humanoid, and the colour:** Settings > Look and theme. You can also say "Humanoid mode" or "Orb mode".

## What leaves your phone

- What you ask goes only to the AI you chose. With Gemma it stays on the phone.
- Web searches go to DuckDuckGo or Wikipedia, news to Google News, and your city to Open-Meteo.
- Pilot sends the words on your screen to your AI. Card numbers and one-time codes are hidden first.
- Your notifications are read by the phone itself, only when you ask. No AI sees them and nothing is stored.
- Speech is turned into text by your phone's own speech service.
- Your keys are stored encrypted on the phone and go only to their own AI service.

## Update or remove Ultron

**Update:** open **Settings > About and help** in Ultron and tap **Check for updates**. Your settings and keys stay.

**Remove:** uninstall it like any other app. Its keys, chats, routines and tasks on the phone are deleted too.

## Fix a problem

| Problem | Try this |
|---|---|
| Samsung blocks the install | Switch off Auto Blocker for a moment: see [step 1](#1-install-the-app). |
| Android says the developer isn't verified | Google is starting this check country by country. Android has its own way to allow such apps, in Developer options, with a one-day wait: see [Google's page](https://developer.android.com/developer-verification). |
| "App not installed" | Check that you have the `arm64` file and enough free space. Some old phones can't run it. |
| Ultron doesn't hear you | Phone Settings > Apps > Ultron > Permissions: allow the microphone. |
| Your key isn't accepted | Create a new key and copy all of it. |
| The AI is busy, or you reached its limit | Wait a moment, or add a second free key. |
| Gemma's download stays at 0% | It needs Wi‑Fi that your phone counts as unmetered. In the phone's Wi‑Fi settings, tap your network and set it to **Unmetered** (also called "Not metered"). A hotspot from another phone usually counts as metered. |
| Gemma is slow or closes | Your phone may have too little memory. Use a free AI key instead. |
| Pilot's switch is grey, or "Restricted setting" | Do part 2 of [step 4](#4-switch-on-pilot). |
| Pilot is on, but Android says it's malfunctioning, or Ultron still asks you to allow it | Switch **Ultron Pilot** off and on again in the Accessibility settings. |
| You can't find Ultron Pilot in the settings | See [your phone brand](#settings-for-your-phone-brand). |
| Pilot switched itself off | It does that after 5 quiet minutes and when the phone locks. Tap the crosshair again. If the Android switch is off too, see the battery settings for [your phone brand](#settings-for-your-phone-brand). |
| "Your PC isn't answering" | Check that the PC is on, Ultron is running, and Tailscale is connected on both. Then update Ultron on the PC and press **Pair my phone** again. |
| Something else | In Ultron: **Settings > About and help > Report a problem**. It opens a public GitHub page, so leave your keys out. |

For technical details, see the [Android page for developers](https://github.com/codeWithNitish01/OpenUltron/blob/main/android/README.md).
