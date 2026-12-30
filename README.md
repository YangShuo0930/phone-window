# Phone Window

**Your iPhone in a window on Windows, and Claude can operate it when you ask.**

[简体中文](README.zh-CN.md)

Apple's iPhone Mirroring only runs on a Mac. This is a small version for Windows: the phone's screen in a rounded, borderless window that you control with mouse and keyboard. It also comes with a skill for [Claude Code](https://claude.com/claude-code), so you can write "open the weather app on my phone and tell me if it rains tonight" and watch it happen in the window.

> A personal project, tested with **one phone and one computer**: iPhone 15 Pro Max, iOS 27.3, Windows 11. The code was written largely with the help of AI (Claude). Expect rough edges.

## What it does

- Live picture over the cable or Wi-Fi; the window turns when the phone turns
- Click, drag, scroll, touchpad gestures; the computer's keyboard types on the phone, and with a pinyin keyboard 1, 2, 3 pick a suggestion
- A lock page: you enter the passcode in the window. It is used once and never saved
- Frosted glass over the picture for privacy, always on top, real size, larger, smaller
- Side buttons: lock, volume, silent
- `phone.cmd`: look, tap, swipe, type from the command line. This is what Claude uses

## What you need

| | |
|---|---|
| iPhone | **iOS 27 or later** and **Developer Mode** on. The window is laid out for a 1290 × 2796 screen; other sizes are not adapted yet |
| Computer | Windows 11, [Python 3.12](https://www.python.org/downloads/) 64-bit, "Apple Devices" from the Microsoft Store (for the USB driver) |
| For Claude | [Claude Code](https://claude.com/claude-code) on the same computer |

The texts in the window are Chinese for now.

## Set up

Download this repository, open PowerShell in its folder, and:

**1. Install** (makes a `.venv` in this folder and a Start menu entry)

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

**2. Connect the phone once with the cable**, unlock it, tap *Trust*. If Developer Mode is off: *Settings > Privacy & Security > Developer Mode*. If the switch is not there, this makes it appear:

```powershell
.\.venv\Scripts\pymobiledevice3.exe amfi reveal-developer-mode
```

**3. Load Apple's developer image** (again after every restart of the phone)

```powershell
.\.venv\Scripts\pymobiledevice3.exe mounter auto-mount
```

**4. Optional: work without the cable.** Do this once with the cable in. It pairs the phone with this computer for Wi-Fi; there is no question on the phone.

```powershell
.\.venv\Scripts\pymobiledevice3.exe lockdown remotepairing --pair
```

**5. Open "Phone Window"** from the Start menu.

### In the window

Move the mouse to the top for the bar. `Ctrl` with `1` home, `2` app switcher, `3` search, `4` back, `L` lock, `P` privacy glass, `+` `-` `0` size. Right-click is home. Closing puts it in the taskbar and disconnects the phone; closing it there again ends the program.

## Let Claude use it

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1 -NoPackages -Skill
```

This copies [the skill](skill/iphone-control/SKILL.md) to `~/.claude/skills/iphone-control`. Start a new Claude Code session and ask for something:

- "Open Settings on my phone and tell me which iOS version it has"
- "Find the notes app and write a shopping list: milk, eggs"
- "在手机上打开天气，看看明天下不下雨"

Claude looks at the picture, does one step, looks again. If you use Remote Control in the Claude app, you can even write to it from the phone itself.

You can try the same commands yourself:

```powershell
.\phone.cmd status
```

```powershell
.\phone.cmd look --grid
```

**What keeps you in charge**

- It works only while the window is open. **Close the window and nothing can touch the phone.**
- It refuses to do anything while the phone is locked, and it has no way to unlock it.
- It stops while an app uses the camera.
- The skill tells Claude to ask before sending, posting, paying, deleting or changing settings, never to enter passcodes, and not to do mass actions. These are instructions, not a technical lock: watch what it does, and approve commands one by one if you want to be sure.
- Pictures that Claude looks at become part of your conversation with it. Do not leave private things on the screen that it should not see.

## Safety and privacy

- The screen program listens on `127.0.0.1` only, and every request needs a random key that is made on your computer (`access-key.txt`). Programs running under your Windows account can read that file, as they can read your other files.
- The logs say when it connected and what went wrong, never which keys were pressed or where you tapped.
- No account, no cloud, no statistics. The installation downloads Python packages; step 3 downloads Apple's image and has Apple sign it for your phone.
- While the window shows the phone, AssistiveTouch is switched on so that a pointer appears, and off again afterwards. If you use AssistiveTouch yourself, you will notice.
- Developer Mode makes a phone a little less protected. Switch it off when you no longer use this.
- Use it with your own phone. Many apps do not allow automation and may close accounts for it.

## Limits

- While an app films, iOS does not let a computer watch. The window then shows a few screenshots a second and comes back by itself. Apps that only use the microphone (voice messages) are not noticed: close the window for those.
- Text in other languages cannot be typed directly by `phone.cmd type`. `phone.cmd clipboard` puts it on the phone's clipboard and you paste it.
- An iOS update can break it, because it relies on Apple's developer services.

### Optional extras

- **Touch while the camera is on**: `powershell -ExecutionPolicy Bypass -File finger\build.ps1` builds a small program that acts as a Bluetooth mouse. The phone has to be paired with the computer in its Bluetooth settings.
- **Smooth picture and sound while the camera is on**: unpack [AirPlayServer](https://github.com/xenos1337/AirPlayServer) so that `airplay\app\airplay2dll.dll` exists here, then choose "Phone Window" under Screen Mirroring in the phone's Control Center. The first iPhone that connects is remembered and is the only one let in; delete `airplay\allowed.json` to change it.
- **Your own lock page**: put a `wallpaper.jpg` in this folder.
- **Open at sign-in**: `install.ps1 -NoPackages -StartWithWindows`. **Remove everything**: `install.ps1 -Undo`, then delete the folder.

## Files

| | |
|---|---|
| `phone_window.py` | the window |
| `phone_screen.py` | connects to the phone; picture, touches, keys (extends pymobiledevice3) |
| `phone.py`, `phone.cmd` | the command line, used by Claude |
| `skill/` | the skill for Claude Code |
| `phone_link.py`, `phone_video.py`, `unlock_phone.py` | finding the phone and the access key, decoding, passcode entry |
| `phone_airplay.py`, `finger/` | the optional extras |
| `tests/` | checks for `phone.py`, without a phone |

## Licence and thanks

GPL-3.0-or-later, because it builds on [pymobiledevice3](https://github.com/doronz88/pymobiledevice3), which does the hard part. See [LICENSE](LICENSE) and [THIRD_PARTY.md](THIRD_PARTY.md).

Not made or supported by Apple or Anthropic. If you want a finished mirroring app with an installer, look at projects like [iPhoneMirror](https://github.com/RayrenSX/iPhoneMirror) or [Pane](https://github.com/teyboxv1/pane-iphone-mirror-windows); the point of this one is letting Claude work with the phone.
