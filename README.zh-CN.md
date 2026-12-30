# Phone Window

**在 Windows 上用一个窗口操作 iPhone，也可以让 Claude 替你操作。**

[English](README.md)

![三个手机窗口：锁屏页输入密码、正常操作、隐私磨砂](docs/window.jpg)

<sub>窗口是真实界面，手机里的内容是画出来的示意图。从左到右：输入密码、正常使用、隐私磨砂。</sub>

苹果的「iPhone 镜像」只能在 Mac 上用，这是一个 Windows 上的小版本。手机屏幕显示在一个圆角小窗口里，用鼠标点、用键盘打字就行。

它还带一份给 [Claude Code](https://claude.com/claude-code) 的 skill，装好以后可以直接说：

> 「在手机上打开天气，看看今晚下不下雨」

Claude 会看着手机画面一步一步点，做完告诉你结果，你在窗口里能看到全过程。

> [!NOTE]
> 这是个人作品，代码大部分在 AI（Claude）协助下完成，只在 iPhone 15 Pro Max（iOS 27.3）和一台 Windows 11 电脑上试过。

## 开始之前

- [ ] iPhone 是 **iOS 27 或更高**，屏幕是 1290 × 2796（其他尺寸还没有适配）
- [ ] 电脑是 Windows 11，装好了 [Python 3.12](https://www.python.org/downloads/) 64 位
- [ ] 从微软商店装好「Apple 设备」（提供连接手机的驱动）
- [ ] 一根数据线，第一次要用

## 安装

**第 1 步：下载。** 点这个页面上方绿色的 **Code → Download ZIP**，解压到一个以后不会移动的地方。进入文件夹，在空白处点右键，选「在终端中打开」。

**第 2 步：安装。** 复制下面这行，粘贴后按回车，等到出现 `Done.`。

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1 -Skill
```

它会在这个文件夹里装好需要的东西，在开始菜单加上「Phone Window」，并把 skill 交给 Claude Code。不用 Claude 的话，去掉最后的 `-Skill`。

**第 3 步：打开手机的开发者模式。** 用数据线连上手机，解锁，点「信任」。然后在手机上打开「设置 → 隐私与安全性 → 开发者模式」，按提示重启。找不到这个开关，就先运行：

```powershell
.\.venv\Scripts\pymobiledevice3.exe amfi reveal-developer-mode
```

**第 4 步：装载苹果的开发者镜像。** 手机解锁，运行：

```powershell
.\.venv\Scripts\pymobiledevice3.exe mounter auto-mount
```

**第 5 步（可选）：以后不插线。** 插着线运行一次。之后只要手机和电脑在同一个 Wi-Fi，就能自动找到。

```powershell
.\.venv\Scripts\pymobiledevice3.exe lockdown remotepairing --pair
```

**完成。** 在开始菜单打开「Phone Window」。

> [!TIP]
> 手机重启以后，只需要再做一次第 4 步。

## 日常使用

| 想做什么 | 怎么做 |
|---|---|
| 解锁 | 鼠标移到窗口上，点数字或用键盘输入密码。密码只用一次，不保存 |
| 点击、拖动 | 直接用鼠标 |
| 滚动、左右翻页 | 滚轮，或触控板双指滑动 |
| 回主屏幕 | 点右键，或 `Ctrl` + `1` |
| 最近的 App | `Ctrl` + `2` |
| 搜索 | `Ctrl` + `3` |
| 返回上一页 | `Ctrl` + `4` |
| 打字 | 点输入框，直接用电脑键盘。拼音候选词按 `1` `2` `3` 选 |
| 挡住画面 | `Ctrl` + `P`，手机照常运行，画面变成磨砂 |
| 调大小 | 拖外框的角，或 `Ctrl` + `+` `-`，`Ctrl` + `0` 回到真实大小 |
| 锁屏、音量、静音 | 鼠标移到窗口两侧，会出现按键 |
| 置顶、移动窗口 | 鼠标移到顶部，会出现外框：图钉是置顶，按住外框拖动 |
| 收起 | 点红色按钮，收到任务栏并断开手机；在任务栏里再关一次是退出 |

## 让 Claude 操作手机

安装时带了 `-Skill` 就已经接好了。以后想补上，运行：

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1 -NoPackages -Skill
```

然后打开 Phone Window，解锁手机，**新开一个** Claude Code 对话，像平常说话一样告诉它：

| 你可以说 | Claude 会做什么 |
|---|---|
| 「在手机上打开设置，看看 iOS 是什么版本」 | 找到「设置」，一层层点进去，读给你听 |
| 「打开手机备忘录，写一个购物清单：milk, eggs」 | 打开备忘录，新建，打字 |
| 「看看手机上现在是什么画面」 | 只看，不点 |

**你随时可以喊停：关掉窗口，它就碰不到手机了。** 手机锁着，或有 App 正在用相机时，它什么都不做。skill 也要求它在发送、付款、删除、改设置之前先问你，而且不碰密码。

这些「先问你」的规则是写给 Claude 的说明，不是技术上的锁，所以重要的操作请看着它做。它看过的画面会成为对话的一部分，不想让它看到的内容不要留在屏幕上。

<details>
<summary>自己用命令试试</summary>

```powershell
.\phone.cmd status
```

```powershell
.\phone.cmd look --grid
```

```powershell
.\phone.cmd tap 0.5 0.25
```

位置从 0 到 1：`0 0` 是左上角，`1 1` 是右下角。`look --grid` 会存一张带格子的画面，方便找位置。全部命令见 `.\phone.cmd --help`。

</details>

## 遇到问题

| 现象 | 怎么办 |
|---|---|
| 找不到手机 | 点亮手机再试。不插线时，手机和电脑要在同一个 Wi-Fi，锁屏太久也可能找不到，插上线就行 |
| 手机重启后连不上 | 再做一次安装的第 4 步 |
| 提示手机正在用相机 | 有 App 在拍照或录像时，iOS 不让电脑看画面。用完会自动恢复 |
| 发不了语音 | 窗口开着时，App 用不了麦克风。先收起窗口 |
| 手机不弹出键盘 | 你在用电脑键盘打字。用手点一下手机屏幕，它就回来 |
| 手机上留下一个灰色圆点 | 那是「辅助触控」，在用相机时突然断线才会留下。重新打开一次窗口就会消失 |
| Claude 说不知道怎么操作手机 | 要新开一个对话，它才会读到 skill |
| 移动文件夹后打不开 | 把文件夹里的 `.venv` 删掉，再做一次第 2 步 |

出错的细节在 `phone_window.log` 和 `phone_screen.log` 里。提问时可以附上出错的几行，先看一眼有没有你的电脑名或地址。

## 安全和隐私

- **只在你的电脑上运行。** 没有账号，不经过云端，不做统计。画面程序只接受本机的请求，每个请求都要带一把随机生成的钥匙。
- **不记你做了什么。** 日志只写什么时候连上、出了什么错，不写按了什么键、点了哪里。
- **会动到的手机设置：** 每次连接时会关掉「辅助触控」，只在有 App 用相机时临时打开。如果你自己平时要用它，把 `phone_screen.py` 里的 `KEEP_ASSISTIVE_TOUCH` 改成 `True`。开发者模式会让手机的保护稍弱一点，不用时可以关掉。
- **只用在你自己的手机上。** 很多 App 不允许自动操作，可能会因此封号。

## 更多

<details>
<summary>可选功能</summary>

- **换锁屏壁纸**：在文件夹里放一张 `wallpaper.jpg`。
- **开机自动打开**：`powershell -ExecutionPolicy Bypass -File install.ps1 -NoPackages -StartWithWindows`
- **相机开着时也能点**：运行 `powershell -ExecutionPolicy Bypass -File finger\build.ps1`，生成一个小程序，把电脑变成手机的蓝牙鼠标。手机要先在蓝牙设置里和电脑配对。
- **相机开着时画面流畅、有声音**：把 [AirPlayServer](https://github.com/xenos1337/AirPlayServer) 解压到这里，让 `airplay\app\airplay2dll.dll` 存在，再到手机控制中心的「屏幕镜像」里选「Phone Window」。第一台连上来的 iPhone 会被记住，以后只放行它；换手机就删掉 `airplay\allowed.json`。

</details>

<details>
<summary>卸载</summary>

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1 -Undo
```

再删掉整个文件夹。手机上的开发者模式可以在设置里关掉。

</details>

<details>
<summary>文件说明</summary>

| | |
|---|---|
| `phone_window.py` | 窗口 |
| `phone_screen.py` | 连接手机，负责画面、触摸和按键（在 pymobiledevice3 上扩展） |
| `phone.py`、`phone.cmd` | 命令行，给 Claude 用 |
| `skill/` | 给 Claude Code 的 skill |
| `phone_link.py`、`phone_video.py`、`unlock_phone.py` | 找手机和本机钥匙、解码画面、输入密码 |
| `phone_airplay.py`、`finger/` | 可选功能 |
| `tests/` | `phone.py` 的检查，不需要手机 |

</details>

**目前的限制**：窗口里的文字只有中文；Claude 直接打字只能用美式键盘上的字符，中文要先放到手机剪贴板，再由你粘贴；iOS 更新后可能会失效。

## 许可证和致谢

GPL-3.0-or-later。最难的部分来自 [pymobiledevice3](https://github.com/doronz88/pymobiledevice3)，其他用到的项目见 [THIRD_PARTY.md](THIRD_PARTY.md)。

本项目与苹果、Anthropic 无关。只想要一个带安装包的成熟投屏软件，可以看看 [iPhoneMirror](https://github.com/RayrenSX/iPhoneMirror) 或 [Pane](https://github.com/teyboxv1/pane-iphone-mirror-windows)；这个项目的重点是让 Claude 能用手机。
