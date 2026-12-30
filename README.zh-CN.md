# Phone Window

**在 Windows 上用一个窗口显示和操作 iPhone，还可以让 Claude 替你操作。**

[English](README.md)

苹果的「iPhone 镜像」只能在 Mac 上用。这是一个 Windows 上的小版本：圆角、无边框的窗口里就是手机屏幕，用鼠标和键盘操作。它还带一份给 [Claude Code](https://claude.com/claude-code) 用的 skill，你可以说「在手机上打开天气，看看今晚下不下雨」，然后看着它在窗口里一步一步做。

> 这是个人作品，只在**一台手机和一台电脑**上试过：iPhone 15 Pro Max，iOS 27.3，Windows 11。代码大部分是在 AI（Claude）协助下写的，难免有不完善的地方。

## 能做什么

- 有线或 Wi-Fi 实时显示手机画面，手机横过来窗口也跟着转
- 点击、拖动、滚动、触控板手势；电脑键盘直接打字，用拼音时按 1、2、3 选候选词
- 锁屏页：你在窗口里输密码，只用一次，不保存
- 磨砂玻璃隐私模式、置顶、真实大小、放大缩小
- 侧边按键：锁屏、音量、静音
- `phone.cmd`：用命令看画面、点击、滑动、打字，Claude 用的就是它

## 需要什么

| | |
|---|---|
| iPhone | **iOS 27 或更高**，打开**开发者模式**。窗口按 1290 × 2796 的屏幕排版，其他尺寸还没有适配 |
| 电脑 | Windows 11，[Python 3.12](https://www.python.org/downloads/) 64 位，微软商店里的「Apple 设备」（提供 USB 驱动） |
| 让 Claude 操作 | 同一台电脑上装好 [Claude Code](https://claude.com/claude-code) |

## 安装

下载这个仓库，在它的文件夹里打开 PowerShell。

**1. 安装**（在这个文件夹里建一个 `.venv`，并在开始菜单加一个入口）

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

**2. 第一次用数据线连上手机**，解锁，点「信任」。开发者模式在「设置 → 隐私与安全性 → 开发者模式」。看不到这个开关的话，运行：

```powershell
.\.venv\Scripts\pymobiledevice3.exe amfi reveal-developer-mode
```

**3. 装载苹果的开发者镜像**（手机每次重启以后都要再做一次）

```powershell
.\.venv\Scripts\pymobiledevice3.exe mounter auto-mount
```

**4. 可选：以后不插线也能用。** 插着线做一次就行，它会把手机和这台电脑配对，手机上不会弹出询问。

```powershell
.\.venv\Scripts\pymobiledevice3.exe lockdown remotepairing --pair
```

**5. 在开始菜单里打开「Phone Window」。**

### 窗口怎么用

鼠标移到顶部，会出现按钮。`Ctrl` 加：`1` 主屏幕，`2` 最近的 App，`3` 搜索，`4` 返回，`L` 锁屏，`P` 隐私磨砂，`+` `-` `0` 调大小。点右键回主屏幕。点关闭会收到任务栏并断开手机；在任务栏里再关一次才是真正退出。

## 让 Claude 操作手机

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1 -NoPackages -Skill
```

它会把 [skill](skill/iphone-control/SKILL.md) 放到 `~/.claude/skills/iphone-control`。新开一个 Claude Code 对话，直接说：

- 「在手机上打开设置，看看 iOS 是什么版本」
- 「打开手机备忘录，写一个购物清单：milk, eggs」
- 「在手机上打开天气，看看明天下不下雨」

Claude 每次先看画面，做一步，再看一次。如果你用了 Claude App 里的 Remote Control，还可以直接在手机上发指令给它。

同样的命令你也可以自己试：

```powershell
.\phone.cmd status
```

```powershell
.\phone.cmd look --grid
```

**怎样保证是你说了算**

- 只有窗口开着时才有用。**关掉窗口，就没有东西能碰手机了。**
- 手机锁着时，它什么都不做，也没有解锁的办法。
- 有 App 在用相机时，它会停下。
- skill 里要求 Claude：发送、发布、付款、删除、改设置之前先问你；不输密码；不做批量操作。这些是写给 Claude 的规则，不是技术上的锁。想更放心，就看着它做，每条命令都手动批准。
- Claude 看过的画面会成为你们对话的一部分。不想让它看到的内容，不要留在屏幕上。

## 安全和隐私

- 画面程序只在本机（`127.0.0.1`）监听，每个请求都要带一把在你电脑上随机生成的钥匙（`access-key.txt`）。用你的 Windows 账号运行的程序都能读到这个文件，和你的其他文件一样。
- 日志只记什么时候连上、出了什么错，不记按了什么键、点了哪里。
- 没有账号，不经过云端，不做统计。安装时会下载 Python 包；第 3 步会下载苹果的镜像，并由苹果为你的手机签名。
- 窗口显示手机时会打开「辅助触控」，好让手机上出现鼠标指针，用完关上。如果你平时就在用辅助触控，会感觉到变化。
- 开发者模式会让手机的保护稍弱一点，不用这个工具时可以关掉。
- 只用在你自己的手机上。很多 App 不允许自动操作，可能会因此封号。

## 目前的限制

- 有 App 在录像或拍照时，iOS 不让电脑看画面。这时窗口每秒显示几张截图，用完自动恢复。只用麦克风的情况（比如发语音）识别不到，要先关掉窗口。
- `phone.cmd type` 只能打美式键盘上的字符。中文可以用 `phone.cmd clipboard` 放到手机剪贴板，再由你粘贴。
- 它依赖苹果的开发者服务，iOS 更新后可能会失效。

### 可选功能

- **相机开着时也能点**：运行 `powershell -ExecutionPolicy Bypass -File finger\build.ps1`，会生成一个小程序，把电脑变成手机的蓝牙鼠标。手机要先在蓝牙设置里和电脑配对。
- **相机开着时画面流畅、有声音**：把 [AirPlayServer](https://github.com/xenos1337/AirPlayServer) 解压到这里，让 `airplay\app\airplay2dll.dll` 存在；然后在手机控制中心的「屏幕镜像」里选「Phone Window」。第一台连上来的 iPhone 会被记住，以后只放行它；要换手机就删掉 `airplay\allowed.json`。
- **换锁屏壁纸**：在这个文件夹里放一张 `wallpaper.jpg`。
- **开机自动打开**：`install.ps1 -NoPackages -StartWithWindows`。**全部移除**：运行 `install.ps1 -Undo`，再删掉文件夹。

## 文件

| | |
|---|---|
| `phone_window.py` | 窗口 |
| `phone_screen.py` | 连接手机，负责画面、触摸和按键（在 pymobiledevice3 上扩展） |
| `phone.py`、`phone.cmd` | 命令行，给 Claude 用 |
| `skill/` | 给 Claude Code 的 skill |
| `phone_link.py`、`phone_video.py`、`unlock_phone.py` | 找手机和本机钥匙、解码画面、输入密码 |
| `phone_airplay.py`、`finger/` | 可选功能 |
| `tests/` | `phone.py` 的检查，不需要手机 |

## 许可证和致谢

GPL-3.0-or-later，因为它建立在 [pymobiledevice3](https://github.com/doronz88/pymobiledevice3) 之上，最难的部分是它做的。见 [LICENSE](LICENSE) 和 [THIRD_PARTY.md](THIRD_PARTY.md)。

本项目与苹果、Anthropic 无关，也没有得到它们的支持。只想要一个带安装包的成熟投屏软件，可以看看 [iPhoneMirror](https://github.com/RayrenSX/iPhoneMirror) 或 [Pane](https://github.com/teyboxv1/pane-iphone-mirror-windows)；这个项目的重点是让 Claude 能用手机。
