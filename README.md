# Phone Window

**Use your iPhone in a window on Windows, or let Claude use it for you.**

[简体中文](README.zh-CN.md)

![Three phone windows: entering the passcode, normal use, privacy glass](docs/window.jpg)

<sub>The windows are the real interface; what is on the phone is drawn for this picture. Left to right: passcode, normal use, privacy glass.</sub>

Apple's iPhone Mirroring only runs on a Mac. This is a small version for Windows: the phone's screen in a rounded window, controlled with your mouse and keyboard.

It comes with a skill for [Claude Code](https://claude.com/claude-code). Once that is installed you can just say:

> "Open the weather app on my phone. Will it rain tonight?"

Claude looks at the phone's screen, taps its way through and tells you the answer, while you watch it in the window.

> [!NOTE]
> A personal project, written largely with the help of AI (Claude) and tested only with an iPhone 15 Pro Max (iOS 27.3) and one Windows 11 computer.

## Before you start

- [ ] An iPhone with **iOS 27 or later** and a 1290 × 2796 screen (other sizes are not adapted yet)
- [ ] Windows 11 with [Python 3.12](https://www.python.org/downloads/) 64-bit
- [ ] "Apple Devices" from the Microsoft Store (it brings the driver for the phone)
- [ ] A cable, for the first time

## Set up

**Step 1: Download.** Click the green **Code → Download ZIP** at the top of this page and unpack it to a place where it can stay. Open the folder, right-click an empty spot and choose "Open in Terminal".

**Step 2: Install.** Paste this line, press Enter and wait for `Done.`

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1 -Skill
```

It installs what is needed inside this folder, adds "Phone Window" to the Start menu and gives the skill to Claude Code. Without Claude, leave out `-Skill`.

**Step 3: Switch on Developer Mode.** Connect the phone with the cable, unlock it and tap "Trust". On the phone open *Settings > Privacy & Security > Developer Mode* and follow the restart. If the switch is not there, run this first:

```powershell
.\.venv\Scripts\pymobiledevice3.exe amfi reveal-developer-mode
```

**Step 4: Load Apple's developer image.** With the phone unlocked:

```powershell
.\.venv\Scripts\pymobiledevice3.exe mounter auto-mount
```

**Step 5 (optional): Go without the cable.** Run this once with the cable in. After that the phone is found whenever both are on the same Wi-Fi.

```powershell
.\.venv\Scripts\pymobiledevice3.exe lockdown remotepairing --pair
```

**Done.** Open "Phone Window" from the Start menu.

> [!TIP]
> After a restart of the phone, only step 4 is needed again.

## Everyday use

| To | Do this |
|---|---|
| Unlock | Move the mouse over the window and click the passcode or type it. It is used once and not saved |
| Tap, drag | Use the mouse |
| Scroll, turn pages | Mouse wheel, or two fingers on the touchpad |
| Home screen | Right-click, or `Ctrl` + `1` |
| App switcher | `Ctrl` + `2` |
| Search | `Ctrl` + `3` |
| Back | `Ctrl` + `4` |
| Type | Click a text field and use the computer's keyboard. With a pinyin keyboard, `1` `2` `3` pick a suggestion |
| Cover the picture | `Ctrl` + `P`: the phone keeps running behind frosted glass |
| Change the size | Drag a corner of the frame, or `Ctrl` + `+` `-`. `Ctrl` + `0` is real size |
| Lock, volume, silent | Move the mouse to the sides of the window, the buttons appear |
| Pin or move the window | Move the mouse to the top, the frame appears. The pin keeps the window on top; drag the frame to move it |
| Put it away | The red button puts it in the taskbar and disconnects the phone. Close it there once more to quit |

The texts in the window are Chinese for now.

## Let Claude use the phone

If you installed with `-Skill`, it is ready. To add it later:

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1 -NoPackages -Skill
```

Open Phone Window, unlock the phone, start a **new** Claude Code session and ask as you would ask a person:

| You say | Claude |
|---|---|
| "Open Settings on my phone and tell me which iOS version it has" | finds Settings, goes through the pages, tells you |
| "Open Notes on my phone and write a shopping list: milk, eggs" | opens Notes, starts a new one, types |
| "What is on my phone's screen right now?" | only looks |

**You can stop it at any time: close the window and it cannot reach the phone any more.** While the phone is locked or an app uses the camera, it does nothing. The skill also tells it to ask before sending, paying, deleting or changing settings, and to stay away from passcodes.

Those "ask first" rules are instructions to Claude, not a technical lock, so watch it when something matters. The pictures it looks at become part of your conversation: do not leave things on the screen that it should not see.

<details>
<summary>Try the commands yourself</summary>

```powershell
.\phone.cmd status
```

```powershell
.\phone.cmd look --grid
```

```powershell
.\phone.cmd tap 0.5 0.25
```

Positions go from 0 to 1: `0 0` is the top left corner, `1 1` the bottom right. `look --grid` saves the screen with a grid, which helps to find a position. All commands: `.\phone.cmd --help`.

</details>

## When something does not work

| What you see | What helps |
|---|---|
| 找不到手机 (phone not found) | Wake the phone and try again. Without the cable both must be on the same Wi-Fi; a phone that has been locked for long may not answer, then plug it in |
| No connection after a restart of the phone | Do step 4 again |
| 手机正在用相机 (the phone is using its camera) | iOS does not let a computer watch while an app takes pictures or films. It comes back by itself |
| Voice messages do not record | Apps cannot use the microphone while the window is open. Put it away first |
| The phone shows no keyboard | You were typing on the computer. Touch the phone's screen and it comes back |
| A grey round button stays on the phone | That is AssistiveTouch, left on when the connection broke while the camera was in use. Open the window once more and it goes away |
| Claude does not know about the phone | Start a new session, so that it reads the skill |
| Nothing opens after moving the folder | Delete `.venv` in the folder and do step 2 again |

Details are in `phone_window.log` and `phone_screen.log`. When you report a problem, add the lines around the error, and check first that they do not show your computer's name or address.

## Safety and privacy

- **It runs only on your computer.** No account, no cloud, no statistics. The screen program accepts requests from this computer only, and each one needs a random key made on it.
- **It does not write down what you do.** The logs say when it connected and what went wrong, not which keys were pressed or where you tapped.
- **What it changes on the phone:** AssistiveTouch is switched off at every connection, and on only while an app uses the camera. If you rely on it yourself, set `KEEP_ASSISTIVE_TOUCH = True` in `phone_screen.py`. Developer Mode makes a phone a little less protected; switch it off when you no longer need it.
- **Use it only with your own phone.** Many apps do not allow automation and may close accounts for it.

## More

<details>
<summary>Optional extras</summary>

- **Your own lock page**: put a `wallpaper.jpg` in the folder.
- **Open at sign-in**: `powershell -ExecutionPolicy Bypass -File install.ps1 -NoPackages -StartWithWindows`
- **Touch while the camera is on**: `powershell -ExecutionPolicy Bypass -File finger\build.ps1` builds a small program that acts as a Bluetooth mouse. Pair the phone with the computer in its Bluetooth settings first.
- **Smooth picture and sound while the camera is on**: unpack [AirPlayServer](https://github.com/xenos1337/AirPlayServer) so that `airplay\app\airplay2dll.dll` exists here, then choose "Phone Window" under Screen Mirroring in the phone's Control Center. The first iPhone that connects is remembered and is the only one let in; delete `airplay\allowed.json` to change it.

</details>

<details>
<summary>Uninstall</summary>

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1 -Undo
```

Then delete the folder. Developer Mode can be switched off in the phone's settings.

</details>

<details>
<summary>What the files are</summary>

| | |
|---|---|
| `phone_window.py` | the window |
| `phone_screen.py` | connects to the phone; picture, touches, keys (extends pymobiledevice3) |
| `phone.py`, `phone.cmd` | the command line, used by Claude |
| `skill/` | the skill for Claude Code |
| `phone_link.py`, `phone_video.py`, `unlock_phone.py` | finding the phone and the access key, decoding, passcode entry |
| `phone_airplay.py`, `finger/` | the optional extras |
| `tests/` | checks for `phone.py`, without a phone |

</details>

**Limits for now**: the window speaks Chinese only; Claude can type only what is on a US keyboard, other text goes to the phone's clipboard and you paste it; an iOS update can break it.

## Licence and thanks

GPL-3.0-or-later. The hard part is done by [pymobiledevice3](https://github.com/doronz88/pymobiledevice3); the other projects are listed in [THIRD_PARTY.md](THIRD_PARTY.md).

Not connected with Apple or Anthropic. If you want a finished mirroring app with an installer, look at [iPhoneMirror](https://github.com/RayrenSX/iPhoneMirror) or [Pane](https://github.com/teyboxv1/pane-iphone-mirror-windows); the point of this one is letting Claude use the phone.
