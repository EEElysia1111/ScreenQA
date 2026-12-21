# ScreenQA for Windows（便携 GUI 桌面版）

Android 版 APK 不能直接在 Windows 上运行（它依赖 Android 的无障碍服务与静默截屏）。
这里是一个独立的 Windows 便携桌面版：**单文件 `ScreenQA.exe` + 旁边一个 `data\` 文件夹**，
整个文件夹拷到 U 盘就能带走，换一台 Windows 10/11 电脑双击即用（配置、题库、日志都在 `data\` 里）。

**按全局热键 → 截取光标所在显示器（或自定义框选的区域）→ 把截图交给 DeepSeek 视觉模型读题 → 屏幕顶部弹出答案胶囊，点开看完整解析。**
支持设置窗口（API 接入、本地知识库/题库、全局热键、截屏范围/自定义选区、胶囊/卡片尺寸与字号、开机自启动），
外观与交互仿照手机版（深色界面、顶部胶囊、点开卡片、复制/收起/×）。

> Windows **v1.0.2** 增加暂停识别和本地自检。选区失效时停止截屏，识别进度更新时不再反复置顶窗口。

> 仅用于学习、复习和自测。请勿用于考试、测评或其他需要独立完成的场合。

## 快速开始（用打包好的 exe）

1. 把整个发布文件夹（`ScreenQA.exe` + `data\`）放到一个**可写**目录里（例如 U 盘根目录或 `D:\Tools\ScreenQA\`）。
   不要把 exe 单独放进 `C:\Program Files\`（那里不可写，配置和日志会存不下）。
2. 双击 `ScreenQA.exe` → 弹出「ScreenQA — 设置」窗口：
   - 首次使用：填 API Key（或直接把带 Key 的 `data\config.json` 一起拷走），点「测试连接」；
   - 在「触发与显示」里设置全局热键（默认 `Ctrl+Alt+Q`，可点「录制」或直接输入，如 `ctrl+alt+j`）；
   - 屏幕里有多道题或干扰文字时：在「触发与显示 → 截屏范围」选「自定义框选区域」，点「录制选区…」，
     屏幕变暗后按住左键拖出题目所在区域，松开即保存生效（`Esc` 或右键取消）；
   - 需要本地题库就点「导入文件…」或把 `.txt`/`.md` 放进 `data\kb\`，点「刷新」；
   - 需要开机自启动就勾选「登录后自动在后台启动」；
   - 点「保存并应用」。
3. 关闭设置窗口（×）后程序仍在后台常驻；把题目显示在屏幕上，按热键，屏幕顶部出胶囊。
4. 再次双击 `ScreenQA.exe`（或再次运行）会重新打开设置窗口（不会启动第二个实例）。

> 本机（开发机）上 `Ctrl+Alt+Q` 被其他软件占用，所以 `data\config.json` 里配的是 `Ctrl+Alt+J`。
> 到你自己的电脑上可以在设置里改回 `Ctrl+Alt+Q`，或任何不冲突的组合。

## 功能

- **便携**：`ScreenQA.exe`（单文件，约 18 MB）+ `data\`（`config.json`、`kb\`、`screenqa-win.log`）。
  拷走即用，不写注册表、不需要安装 Python。
- **设置窗口**（仿手机版深色风格）：
  - API 接口：API Key（可显示/隐藏）、API 地址、视觉模型、联网搜索开关、测试连接；
  - 触发与显示：全局热键（手输或录制，冲突会提示且保留旧热键）、监控屏幕（光标所在屏幕/主屏/全部屏幕）、
    截屏范围（整屏 / 自定义框选区域；「录制选区…」鼠标框选、`Esc`/右键取消、过小会提示重拖；「清除选区」恢复整屏）、
    卡片宽度（400–1600，默认 820）、最大高度（0=屏高 62%，或 200–2000）、答案字号（8–20）；
  - 本地知识库：启用开关、文件列表、导入文件…、删除选中、打开文件夹、刷新；
  - 启动与后台：开机自启动（登录后以 `--minimized` 后台启动）、退出程序；
  - 底部状态栏实时显示“就绪 / 认识中 / 热键生效 / 已保存 / 连接正常”等状态。
- **答案胶囊 / 解析卡片**：顶部居中的不透明深色胶囊只显示 `答案：...`（过长截断加 `…`）；
  左键点开卡片看完整解析；卡片头部 `复制 / 设置 / 收起 / ×` 可点，**拖住头部可移动卡片**；
  右键胶囊或 `Esc` 关闭；胶囊/卡片显示在**本次截屏所在的显示器**顶部（多显示器友好）。
- **本地知识库**（与 Android 版同一套规则）：
  - 先用视觉接口从截图提取题目文字。题库匹配成功后直接返回答案，省去第二次模型调用；
  - 资料式摘录：题目没命中题库时，把相关片段作为参考交给视觉模型作答（此时不联网搜索）；
  - 都没命中：纯视觉模型答题（默认允许联网搜索，模型自己判断是否搜；不支持工具时自动去掉工具重试）。
- **视觉读题**：截图直接发给 `deepseek-flash`（`detail=high`），不依赖 OCR；图形、公式、图片题都能读。
- **高 DPI 已适配**：125%/150% 缩放下坐标与截图都按物理像素处理。
- 日志：`data\screenqa-win.log`（记录尺寸、耗时、token 用量、KB 命中情况；不记录题目/答案正文）。

## 目录结构（发布文件夹）

```text
ScreenQA.exe            主程序（单文件，无控制台窗口）
data\
  config.json           配置（含 API Key 明文，勿外传）
  kb\                   本地知识库（.txt / .md；没有文件时为空库）
  screenqa-win.log      运行日志
```

从源码运行时的默认数据目录是 `windows\data\`，可用 `--data-dir` 或环境变量 `SCREENQA_DATA_DIR` 指定；
旧版 `%USERPROFILE%\.screenqa\config.json` 会在首次启动时自动迁移到数据目录。

## 配置字段（`data\config.json`）

```json
{
  "api_key": "sk-你的Key",
  "base_url": "https://api.deepseek.com",
  "model": "deepseek-flash",
  "hotkey": "ctrl+alt+q",
  "monitor": "cursor",
  "capture_mode": "monitor",
  "capture_region": null,
  "web_search": true,
  "max_width": 1600,
  "card_width": 820,
  "card_max_height": 0,
  "font_size": 11,
  "kb_enabled": true,
  "autostart": true
}
```

| 字段 | 说明 |
| --- | --- |
| `api_key` | DeepSeek API Key（也可用环境变量 `DEEPSEEK_API_KEY` 覆盖） |
| `base_url` | API 地址，默认 `https://api.deepseek.com` |
| `model` | 视觉模型，默认 `deepseek-flash`（`deepseek-v4-pro` 不支持图片输入，不要填） |
| `hotkey` | 全局热键，如 `ctrl+alt+q`、`ctrl+alt+j`、`alt+q`、`ctrl+shift+space`、`f9`；至少带一个修饰键（ctrl/alt/shift/win） |
| `monitor` | `cursor` = 光标所在显示器（默认）；`primary` = 主显示器；`all` = 全部显示器拼成一张 |
| `capture_mode` | `monitor` = 按上面的「监控屏幕」抓整屏（默认）；`region` = 只抓 `capture_region` 框选的那一块 |
| `capture_region` | 自定义选区 `[x, y, 宽, 高]`（虚拟桌面物理像素；选「自定义框选区域」后由「录制选区…」写入，`null` 表示未设置） |
| `web_search` | 是否允许模型联网搜索，默认 `true` |
| `max_width` | 发给模型的截图最大宽度（默认 1600，自动缩放后 JPEG 压缩） |
| `card_width` / `card_max_height` / `font_size` | 胶囊/卡片尺寸与答案字号（设置窗口里可调） |
| `kb_enabled` | 是否启用本地知识库 |
| `autostart` | 开机自启动（由设置窗口勾选时同步创建/删除启动快捷方式） |

## 使用

1. 让题目显示在屏幕上（任意软件：浏览器、Word、网课页面、图片查看器……）。
2. 按全局热键。
3. 屏幕顶部先出现「识别中…」/「DeepSeek 解题中…」，随后变成 `答案：...`。
4. 左键点胶囊展开完整解析：
   - **复制**：复制全部答案与解析到剪贴板；
   - **设置**：打开设置窗口；
   - **收起**：回到胶囊；
   - **×** 或按 `Esc`：关闭本次结果。
5. 再按一次热键开始新的识别；识别期间重复按会被忽略。关闭正在识别的胶囊或卡片会停止本次识别，迟到的结果不会再次弹出。

### 暂停和检查热键

- 进入要求独占桌面的应用前，点设置右上角的「暂停识别」。显示「已暂停 · 热键已释放」后，ScreenQA 不再占用该热键，当前结果窗口也会收起。已发出的请求无法撤回。回到普通桌面后点「恢复识别」。
- 在允许截图的桌面，打开「触发与显示」，点「本地自检」后按已注册的热键。热键下方会显示最近一次检查的时间、截图尺寸或失败原因。如果时间没有更新，说明 ScreenQA 没有处理到这次按键，先确认热键已注册且程序未暂停。
- 自检只检查已保存的截屏范围，不需要 API Key，不保存图片，不发起识别请求。点「结束自检」后，热键恢复正常识别。暂停和自检只在本次运行期间有效，关闭设置窗口不会退出程序，彻底退出后重启会恢复正常模式。
- 识别时只在首次显示胶囊时置顶，后续更新文字。切到卡片后，进度和结果直接更新在卡片里。如果系统拒绝截图或整张图接近纯色，程序会停止本次识别并在「触发与显示」里提示。纯色检查无法判断局部遮挡或确认目标内容是否被保护。

### 只识别题目那一块（自定义截屏范围）

1. 打开设置窗口 →「触发与显示」→ 找到「截屏范围」。
2. 选「自定义框选区域」（选「整屏（按上方监控屏幕）」则按原样抓整屏）。
3. 点「录制选区…」：设置窗口暂时隐藏，整个虚拟桌面变暗，顶部有提示条，按住鼠标左键拖出题目所在的矩形，松开即保存并生效。
   - 按 `Esc`、点鼠标右键或等待 60 秒可取消，不改动原有选区。预览截图失败时直接返回设置窗口；
   - 拖得太小（< 24×24 像素）会提示“区域太小，请重新拖动框选”；
   - 也可以反向拖（从右下往左上）；从任意屏幕拖到另一块屏幕也可以（选区按虚拟桌面绝对坐标保存）。
4. 之后按热键只截取这块区域发给模型；日志里会显示 `mode=region rect=(x,y,x2,y2)`。
5. 想恢复整屏识别：点「清除选区」（模式回到「整屏」），或在「截屏范围」里改回「整屏」再保存。

> 选区保存在 `data\config.json` 的 `capture_mode` / `capture_region` 里，重启后保留。
> 选区坐标是按下鼠标时那个显示器的**物理像素**绝对坐标，换显示器布局、改分辨率或换到另一台电脑后请重新录制一次。
> 胶囊和卡片显示在选区中心所在显示器的顶部。选区损坏、超出虚拟桌面或与显示器完全不相交时，程序停止截屏，不会自动改截整屏。
> 框选时请让题目区域完整露出，别被设置窗口或其他窗口挡住；录制时设置窗口会自动隐藏。

## 本地知识库格式

把 `.txt` / `.md` 文件放进 `data\kb\`（或用设置窗口「导入文件…」，支持中文文件名），点「刷新」即生效。

**题库（一问一答）**，每行一条，支持以下分隔写法：

```text
题目<TAB>答案
题目|答案
题目｜答案
题目=>答案
题目->答案
题目 答案：xxx      （或 答案:xxx）
```

也支持两行一组：`Q: 题目` 下一行 `A: 答案`。
题目归一化后长度不足 5 字不参与匹配；相似度 ≥ 0.72 视为命中，命中后**直接返回答案**（视觉读题仍消耗 token），
并在答案后标注「（来自本地题库）」。

**资料（参考片段）**：其它文本按约 500 字、重叠 80 字切段；题目归一化后与片段做 bigram 覆盖度计算，
覆盖度 ≥ 0.40（片段包含完整题目时按 0.99 计）才作为参考，最多取 4 段 / 2500 字。
命中资料时把「本地资料摘录」随截图一起发给视觉模型，并**不再启用联网搜索**；资料不相关时模型会忽略它。

## 从源码运行 / 重新打包

环境：Windows 10/11 x64；Python 3.10+（实测 3.14.3，python.org 安装包自带 tkinter）；Pillow；打包需要 PyInstaller（实测 6.22.3）。

```powershell
# 安装依赖
python -m pip install -r windows\requirements.txt
python -m pip install pyinstaller

# 源码方式运行（会看到控制台日志；pythonw 则无窗口）
python windows\screenqa_win.py
pythonw windows\screenqa_win.py

# 跑知识库和 Windows 桌面版离线测试
python -m unittest discover -s windows\tests -v

# 重新打包成单文件 exe（默认输出 dist\windows\ScreenQA.exe）
powershell -ExecutionPolicy Bypass -File windows\build-exe.ps1

# 直接打到发布目录（本机示例）
powershell -ExecutionPolicy Bypass -File windows\build-exe.ps1 -OutDir ..\..\release\windows

# 可选：onedir（启动快 ~4 倍，但输出 40+ MB / 近千文件）
powershell -ExecutionPolicy Bypass -File windows\build-exe.ps1 -Onedir
```

打包要点（`build-exe.ps1` 已处理）：`--onefile --windowed`；排除 `numpy`（Pillow 只在类型检查引用它，省约 11 MB）；
`knowledge.py` 与主脚本同目录会自动打进包；`assets\screenqa.ico` 同时作为 exe 图标与窗口图标；
不启用 UPX。**未签名 exe 首次运行可能被 SmartScreen/杀软提示**，属正常现象，可对比 `SHA256SUMS.txt`。

### 源码方式的开机自启动（仅开发/源码模式）

打包版直接用设置窗口里的「开机自启动」勾选即可（快捷方式指向 `ScreenQA.exe --minimized`）。
如果从源码运行，可用：

```powershell
powershell -ExecutionPolicy Bypass -File windows\install-autostart.ps1
powershell -ExecutionPolicy Bypass -File windows\install-autostart.ps1 -Remove
```

`ScreenQA-Windows.vbs` 是源码模式的无窗口启动器。打包版不需要它们。

## 命令行参数

```text
ScreenQA.exe                          # 常驻，弹出设置窗口，注册全局热键
ScreenQA.exe --minimized              # 常驻后台，不弹设置窗口（开机自启用这个）
ScreenQA.exe --hotkey alt+q           # 临时换一个热键（不写入配置）
ScreenQA.exe --data-dir D:\ScreenQA\data   # 指定数据目录（默认：exe 旁边的 data\）
ScreenQA.exe --version                # 打印版本号（windowed exe 无控制台输出）
python windows\screenqa_win.py --test-image 题目.png   # 对一张图片跑一次识别并打印答案（不弹窗）
```

## 隐私

- 按热键后，**当前显示器（或你框选区域）的截图**会被发送到你在配置里填写的 DeepSeek API 地址（默认 `api.deepseek.com`），仅用于读题作答。
  使用自定义选区时只发送框选的那一块。
- 截图只在内存中处理。v1.0.2 的运行日志记录热键、截屏范围、耗时、token 用量和匹配摘要，移除了题目和答案片段。旧日志可能仍含题目和答案，请勿直接分享。
- API Key 明文存放在 `data\config.json`，**不要把 `data\config.json` 或含 Key 的整个文件夹提交到仓库/发给别人**。
- 题库匹配在本机执行。启用知识库且有内容时，程序先发送截图给视觉接口读题。匹配到参考资料时，相关摘录会随截图发送给模型。关闭联网搜索只关闭搜索工具，识别仍需调用 API。
- 没有统计、埋点或广告。

## 已知限制

- 整屏模式只截取**光标所在的那块显示器**；多显示器时把光标移到题目所在屏幕再按热键（或把 `monitor` 设为 `primary` / `all`），
  或改用「自定义框选区域」只框题目。
- 发给模型的是整屏画面，屏幕上杂项太多（聊天记录、代码、广告）时准确率会下降，尽量让题目区域干净、清晰；或点「录制选区…」只框题目那一块。
- 自定义选区按虚拟桌面物理像素保存；换显示器布局/分辨率/电脑后坐标可能失效，需要重新录制（失效时按整屏思路重新框选即可）。
- 纯视觉读图，没有 OCR 预处理；小字、复杂公式、被遮挡/模糊的题目可能读错或漏读。
- 知识库检索是 bigram 覆盖度 + 问答匹配（与 Android 版一致），不是向量检索；同义改写/大幅换行的题可能匹配不到，可把题补进题库。
- 仅支持允许截屏和窗口显示的普通桌面。受保护的窗口可能返回空白或从截图中消失。软件不会尝试绕过锁屏、截屏保护或输入限制。
- 仅支持 Windows 10/11 x64；Linux/macOS 未适配。
- 单文件 exe 冷启动约 3–5 秒（解包到临时目录）；偏好秒开可用 `-Onedir` 打包。
- exe 未签名，可能触发 SmartScreen/杀软提示。

## 文件说明

| 文件 | 说明 |
| --- | --- |
| `screenqa_win.py` | 桌面版主程序（单文件：热键、截屏、视觉/联网 API、知识库、tkinter 设置窗与悬浮胶囊/卡片） |
| `knowledge.py` | 本地知识库模块（纯标准库；题库解析、资料分块、覆盖度检索；与 Android `LocalKnowledge.java` 行为对齐） |
| `tests/test_knowledge.py` | 知识库单元测试（69 个用例，`python -m unittest discover -s windows\tests`） |
| `tests/test_windows.py` | Windows 热键、截图、取消、日志和窗口刷新测试，使用模拟输入与合成图片 |
| `build-exe.ps1` | PyInstaller 打包脚本（输出单文件 exe；`-OutDir` 指定目录；`-Onedir` 可选） |
| `version_info.txt` | exe 版本资源（发版时与 `screenqa_win.py` 的 `APP_VERSION` 同步改） |
| `assets/screenqa.ico` | 应用图标（exe 图标 + 窗口图标） |
| `ScreenQA-Windows.vbs` | 源码模式的无窗口启动器（打包版不需要） |
| `install-autostart.ps1` | 源码模式的开机自启快捷方式安装/删除脚本（打包版用设置窗口勾选） |
| `requirements.txt` | Python 依赖（Pillow） |

## 常见问题

- **按热键没反应**：看 `data\screenqa-win.log` 是否有 `hotkey registered: ...`；如果提示 `已被其他程序占用`，在设置里换一个热键并点「保存并应用」。
- **双击 exe 没窗口**：可能已在后台运行——再次双击会唤起设置窗口；或看日志/任务管理器里的 `ScreenQA.exe`。
- **换电脑后题库不在**：确认拷走的是整个文件夹（`ScreenQA.exe` + `data\`）；数据目录在 exe 旁边。
- **开机没自启**：换电脑/换路径后需重新在设置里勾选一次「开机自启动」，把启动快捷方式指向新位置。
- **答案“信息不足”**：屏幕里没有题目，或题目区域太小/被遮挡/是禁止截屏的黑屏；把题目放大、干净地显示后再按热键。
- **想彻底退出**：设置窗口底部点「退出程序」，或任务管理器结束 `ScreenQA.exe`。
