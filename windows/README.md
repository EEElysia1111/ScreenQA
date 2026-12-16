# ScreenQA for Windows（桌面版）

Android 版 APK 不能直接在 Windows 上运行（它依赖 Android 的无障碍服务与静默截屏）。
这里是一个独立的 Windows 桌面版：Python + tkinter 单文件脚本——

**按全局热键 → 截取光标所在显示器 → 把截图交给 DeepSeek 视觉模型读题 → 屏幕顶部弹出答案胶囊，点开看完整解析。**

> 仅用于学习、复习和自测。请勿用于考试、测评或其他需要独立完成的场合。

## 功能

- 全局热键（默认 `Ctrl+Alt+Q`，可在配置里改）。
- 截取光标所在显示器的当前画面；Windows 10/11 高 DPI（125%/150% 等缩放）已适配。
- 直接发截图给视觉模型 `deepseek-flash`（`detail=high`）读题作答，不依赖 OCR；能读图形、公式和图片题。
- 无本地知识库时默认启用 DeepSeek 服务端联网搜索（`deepseek_web_search`，由模型自行判断是否搜索）；模型不支持工具（400/422）时自动去掉工具重试。
- 顶部居中胶囊只显示 `答案：...`；左键点开卡片看完整解析与“复制 / 收起 / ×”；右键胶囊或按 `Esc` 关闭。
- 胶囊/卡片显示在**本次截屏所在的显示器**（多显示器友好）。
- 日志：`%USERPROFILE%\.screenqa\screenqa-win.log`。

## 环境要求

- Windows 10 / 11（x64）
- Python 3.10+（python.org 安装包自带 tkinter；需要 `pythonw.exe` 以便无黑窗常驻）
- Pillow：`python -m pip install -r windows/requirements.txt`（**要装在实际运行脚本的那个 Python 里**）

> 本机可能装了多个 Python，且 PATH 里的 `pythonw` 不一定是有 Pillow 的那个。`install-autostart.ps1` 会把解析到的 `pythonw.exe` 绝对路径写进 `%USERPROFILE%\.screenqa\pythonw.txt`，`ScreenQA-Windows.vbs` 会优先用它；也可以手动创建这个文件指向正确的 `pythonw.exe`。

## 配置

配置文件：`%USERPROFILE%\.screenqa\config.json`（首次运行会自动生成模板）。

```json
{
  "api_key": "sk-你的Key",
  "base_url": "https://api.deepseek.com",
  "model": "deepseek-flash",
  "hotkey": "ctrl+alt+q",
  "monitor": "cursor",
  "web_search": true,
  "max_width": 1600
}
```

| 字段 | 说明 |
| --- | --- |
| `api_key` | DeepSeek API Key（也可用环境变量 `DEEPSEEK_API_KEY` 覆盖） |
| `base_url` | API 地址，默认 `https://api.deepseek.com` |
| `model` | 视觉模型，默认 `deepseek-flash`（`deepseek-v4-pro` 不支持图片输入） |
| `hotkey` | 全局热键，如 `ctrl+alt+q`、`ctrl+alt+j`、`alt+q`、`ctrl+shift+space`、`f9`；至少带一个修饰键（ctrl/alt/shift/win）。也可用环境变量 `SCREENQA_HOTKEY` 或命令行 `--hotkey` 临时覆盖 |
| `monitor` | `cursor` = 截取光标所在显示器（默认）；`primary` = 主显示器；`all` = 全部显示器拼成一张 |
| `web_search` | 是否允许模型联网搜索，默认 `true` |
| `max_width` | 发给模型的截图最大宽度（默认 1600，自动缩放到该宽度再 JPEG 压缩） |

> 如果热键被其他软件占用，日志里会出现 `hotkey register failed err=1409`，换一个 `hotkey` 即可（例如 `ctrl+alt+j`）。

## 启动

```powershell
# 方式一：直接运行（会看到控制台日志）
python windows\screenqa_win.py

# 方式二：无窗口常驻（推荐）
pythonw windows\screenqa_win.py
# 或双击 windows\ScreenQA-Windows.vbs
```

后台常驻时日志写在 `%USERPROFILE%\.screenqa\screenqa-win.log`。

### 开机自启

```powershell
# 在“启动”文件夹创建快捷方式（登录后自动以 pythonw 无窗口运行）
powershell -ExecutionPolicy Bypass -File windows\install-autostart.ps1

# 取消开机自启
powershell -ExecutionPolicy Bypass -File windows\install-autostart.ps1 -Remove
```

脚本会在 `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\ScreenQA.lnk` 创建/删除快捷方式（指向 `pythonw.exe` + `screenqa_win.py` 的绝对路径）。

### 命令行参数

```text
python screenqa_win.py                     # 常驻，注册全局热键
python screenqa_win.py --hotkey alt+q      # 临时换一个热键
python screenqa_win.py --test-image 题目.png   # 对一张图片跑一次识别并打印答案（不弹窗）
python screenqa_win.py --config D:\path\config.json
```

## 使用

1. 让题目显示在屏幕上（任意软件：浏览器、Word、网课页面、图片查看器……）。
2. 按热键（默认 `Ctrl+Alt+Q`）。
3. 屏幕顶部出现“识别中…”，随后变成 `答案：...`。
4. 左键点胶囊展开完整解析：

   - **复制**：复制全部答案与解析到剪贴板；
   - **收起**：回到胶囊；
   - **×** 或按 `Esc`：关闭本次结果。

5. 再按一次热键开始新的识别；识别期间重复按会被忽略。

## 隐私

- 按热键后，**当前显示器的整屏截图**会被发送到你在配置里填写的 DeepSeek API 地址（默认 `api.deepseek.com`），仅用于读题作答。
- 截图只在内存中处理，不保存、不上传别处；日志只记录尺寸、耗时、token 用量等，不保存题目或答案。
- API Key 明文存放在 `%USERPROFILE%\.screenqa\config.json`，请注意本机账户与磁盘安全，不要把这个文件提交到仓库或发给别人。
- 联网搜索由 DeepSeek 服务端执行。
- 没有统计、埋点或广告。

用不到时直接退出进程即可（任务管理器结束 `pythonw.exe`，或 `Get-Process pythonw | Stop-Process`）。

## 已知限制

- 只截取**光标所在的那块显示器**；多显示器时把光标移到题目所在屏幕再按热键（或把 `monitor` 设为 `primary` / `all`）。
- 发给模型的是整屏画面，模型会把屏幕上“看起来像题目”的内容当题读；屏幕上杂项太多（聊天记录、代码、广告）时准确率会下降，尽量让题目区域干净、清晰。
- 纯视觉只依赖模型读图能力；小字、复杂公式、被遮挡/模糊的题目可能读错。
- 没有本地知识库/本地题库（Android 版才有）；需要联网调用 DeepSeek。
- 仅支持 Windows 10/11 x64；Linux/macOS 未适配。
- 禁止截屏的窗口（如某些安全软件/DRM 内容）截出来可能是黑屏或空白，此时模型会答“信息不足”；这不是脚本能绕开的限制。
- 依赖的 Python 运行环境（Python 3.10+、Pillow、tkinter）需自行安装。

## 文件说明

| 文件 | 说明 |
| --- | --- |
| `screenqa_win.py` | 桌面版主程序（单文件） |
| `ScreenQA-Windows.vbs` | 无窗口启动器（用 `pythonw` 后台运行） |
| `install-autostart.ps1` | 开机自启快捷方式安装/删除脚本 |
| `requirements.txt` | Python 依赖（Pillow） |
