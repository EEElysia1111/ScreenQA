# ScreenQA

一个 Android 屏幕识题助手：双击手机背面（或点快捷开关）后，读取当前屏幕的题目，调用 DeepSeek 给出答案，并在顶部胶囊里显示结果。

> 仅用于学习、复习和自测。请勿用于考试、测评或其他需要独立完成的场合。

## 功能

- 静默截屏：使用 Android 无障碍服务的 `takeScreenshot()`，不弹系统截图预览。
- 自适应等待 + 自动重试：触发后轮询等待页面稳定（最多约 1.5 秒），识别不到或页面仍在加载时自动重拍重试（最多 3 次）。
- 优先读取无障碍节点文本：WebView 题目直接拿到准确题干/选项；节点文本不像题目（例如只有浏览器工具栏/网址，或只有 A/B/C/D 选项字母而没有选项文字）或读不到时，隐藏悬浮胶囊后回退 ML Kit 中文 OCR（灰度/对比度增强 + 放大）。
- 按题型分流模型：
  - 选择题 / 判断题 → `deepseek-chat`
  - 填空题 / 简答题 / 论述题 / 计算题 / 证明题 → `deepseek-reasoner`
  - `reasoner` 失败时自动回退 `chat`
- 联网搜索：没有命中本地资料时，请求会附带 DeepSeek 服务端联网搜索工具（`deepseek_web_search`，由模型自行判断是否需要搜索），适合时政、地方政策、最新数据类题目；命中本地资料时不启用搜索，避免画蛇添足。模型不支持工具（400/422）时自动去掉工具重试。
- 图形/图片题视觉兜底：题干含“如图 / 图中 / 下表”等，或 OCR 完全读不出时，把裁掉状态栏、宽度 1080 的 JPEG 截图交给视觉模型（默认 `deepseek-flash`）读题作答；视觉失败再回退文字模型。
- 本地资料检索带命中门槛：只有与题目相关（二元组覆盖率 ≥ 40%）的片段才会拼进提示词，不相关资料不再发送。
- 足够的输出长度：`chat` 2048 tokens、`reasoner` 4096 tokens，避免思考模型的答案被截断。
- 顶部胶囊只显示 `答案：...`（答案行带 Markdown 时也能提取），点一下展开完整解析。
- 本地知识库：
  - `题目|答案` 形式的 `.txt` 作为题库，命中后直接返回，不调用模型。
  - 普通 `.txt` 作为资料，按关键词检索相关片段，拼进提示词（RAG）。
- 支持双击背面触发（需要配套的 TapTap 补丁）或控制中心快捷开关。

## 环境要求

- Android 11（API 30）及以上，因为使用 `AccessibilityService.takeScreenshot()`。
- 已在 Android 17 / HyperOS 4.0 / Redmi K80 上验证；其他 ROM 可能需要调整后台保活设置。
- JDK 21、Android SDK 35、Gradle 8.9（仓库自带 Gradle Wrapper）。

## 构建

```bash
./gradlew :app:assembleRelease
```

产物：`app/build/outputs/apk/release/app-release.apk`

注意：默认 `release` 在没有 `keystore.properties` 时使用 debug 签名，方便本地构建。正式发布请复制 `keystore.properties.example` 为 `keystore.properties`，填入自己的 keystore 信息；构建会自动使用 release 签名。

## 安装与权限

1. 安装 APK。
2. 打开 ScreenQA，填写：
   - DeepSeek API Key
   - 选择题模型（默认 `deepseek-chat`）
   - 填空/简答模型（默认 `deepseek-reasoner`）
   - 视觉模型（默认 `deepseek-flash`，用于图形/图片题）
   - API 地址（默认 `https://api.deepseek.com`）
3. 授予悬浮窗权限。
4. 在系统设置 → 无障碍中启用 **ScreenQA**。
5. 将 ScreenQA 电池策略设为“无限制”，避免被 MIUI/HyperOS 冻结。

更完整的步骤见 [docs/INSTALL.md](docs/INSTALL.md)。

## 双击背面触发

Android 没有给普通应用开放背部双击传感器。要让“双击背面”生效，需要配合 TapTap 的一个非官方补丁：

- 仓库：[TapTap-ScreenQA-Patch](https://github.com/EEElysia1111/TapTap-ScreenQA-Patch)
- 先卸载官方 TapTap，再安装按补丁构建的 TapTap。
- 双击动作设置为“启动应用 → ScreenQA”。

如果不使用 TapTap，也可以在控制中心添加 **“ScreenQA 识题”** 快捷开关，或直接点应用图标。

## Windows 便携桌面版（可选）

Android 版 APK 不能直接在 Windows 上运行（依赖 Android 无障碍服务与静默截屏）。`windows/` 目录下提供了一个独立的 Windows 便携 GUI 桌面版：

- **发布下载**：[ScreenQA Windows 便携版 v1.0.2](https://github.com/EEElysia1111/ScreenQA/releases/tag/windows-v1.0.2)（`ScreenQA-Windows-v1.0.2.zip`：`ScreenQA.exe` + `README.txt`；API Key 与题库由使用者在自己的电脑上配置，**不在发布包/仓库内**）。
- **单文件 `ScreenQA.exe` + 旁边 `data\` 文件夹**（配置、题库、日志都在里面），整个文件夹拷到 U 盘即可带走，换台 Windows 10/11 电脑双击即用；不需要安装 Python。
- **设置窗口**（仿手机版深色风格）：API Key / 地址 / 视觉模型 / 测试连接 / 联网搜索、全局热键（手输或录制）、监控屏幕、**截屏范围（整屏 / 自定义框选区域，点「录制选区…」鼠标框选题目区域）**、**暂停识别 / 恢复识别**、**本地自检（模拟一次截图，不调用 API、不上传、不保存图片）**、卡片宽度与最大高度、答案字号、本地知识库管理（导入 / 删除 / 刷新 / 打开文件夹）、开机自启动、退出程序。
- 全局热键（默认 `Ctrl+Alt+Q`）→ 截取光标所在显示器（或只截框选的题目区域）→ 把截图交给 `deepseek-flash` 视觉模型读题（带本地题库/资料参考）→ 屏幕顶部答案胶囊，点开看解析（复制 / 设置 / 收起 / ×，卡片头部可拖动）。
- **本地知识库与 Android 版同规则**：`题目|答案` 题库命中直接返回；资料按 40% 覆盖度门槛检索参考片段；无资料时可联网搜索（`deepseek_web_search`）。
- 支持多显示器、高 DPI；开机自启动（登录后 `--minimized` 后台运行）。
- v1.0.2：暂停识别时释放热键、取消/关闭结果后迟到的答案不再弹出；选区无效、系统拒绝截屏、截图黑屏/纯色时停止本次识别并提示（不会自动改截整屏）；识别进度只在首次显示时置顶；日志不再写入题目和答案内容（旧日志仍可能含历史内容，分享前请检查）。
- 从源码运行/重新打包见 [windows/README.md](windows/README.md)（Python 3.10+ / Pillow / PyInstaller；`windows\build-exe.ps1` 一键打包；`windows\tests` 85 个离线单测：69 个知识库 + 16 个热键/截屏/取消/日志/窗口）。

> 本机（开发机）实测 `Ctrl+Alt+Q` 被其他程序占用（热键注册 err=1409），`data\config.json` 里改用了 `Ctrl+Alt+J`；在你自己的电脑上可在设置里改回任意不冲突的组合。

## 本地知识库

在 ScreenQA 设置页点 **“导入知识库 .txt”**，选择手机上的文本文件。

题库格式（一行一题）：

```text
题目|答案
题目<Tab>答案
题目=>答案
题目 答案：答案
```

普通文本会按约 500 字切段，识别题目后检索最相关的片段；只有相关度足够（覆盖率 ≥ 40%）的片段才会拼进提示词，命中本地资料时不会启用联网搜索。

详见 [docs/KNOWLEDGE_BASE.md](docs/KNOWLEDGE_BASE.md)。

## 工作流程

```text
TapTap 双击 / 快捷开关 / 应用图标
        ↓
CaptureReceiver / TileService / TriggerActivity
        ↓
CapturePipeline（等待页面稳定 / 最多重试 3 次）
        ↓
QuestionProcessor
  ├─ 无障碍节点文本（优先；过滤网址工具栏，判断是否像题目）
  ├─ ML Kit 中文 OCR（回退；先隐藏胶囊再截屏）
  ├─ LocalKnowledge 题库匹配 / 资料检索
  ├─ 图形题 → 视觉模型（deepseek-flash，发截图）
  └─ DeepSeekClient（chat 或 reasoner；无本地资料时带联网搜索工具）
        ↓
OverlayManager（顶部胶囊 / 展开卡片）
```

## 权限

| 权限 | 用途 |
| --- | --- |
| `INTERNET` | 调用 DeepSeek API |
| `ACCESS_NETWORK_STATE` | 网络状态 |
| `SYSTEM_ALERT_WINDOW` | 显示顶部胶囊 |
| 无障碍服务 | 读取当前界面文本、静默截屏 |

没有申请存储、相册、通讯录、定位、摄像头、麦克风权限。

## 隐私

- 截图只在本地内存中处理，不上传、不保存到相册。
- OCR 出的题目文字会发送到用户配置的 DeepSeek API 地址；图形/图片题会把裁掉状态栏的截图发送到视觉模型。
- 本地知识库只存在手机本地；只有命中的片段会随题目发送给 API。
- 联网搜索由 DeepSeek 服务端执行；未命中本地资料时，题目文字会随请求发给 DeepSeek 服务端（由模型决定是否实际检索）。
- API Key 存在应用私有的 `SharedPreferences`，未加密；root 设备或备份可能读取。
- 没有统计、埋点或广告 SDK。

详见 [PRIVACY.md](PRIVACY.md)。

## 已知限制

- Android 版只支持 Android；iOS 不可用。Windows 请用上面的 Windows 便携桌面版（`ScreenQA.exe`，或从源码运行）。
- 复杂公式、图形题、纯图片题会走视觉模型兜底（默认 `deepseek-flash`），但视觉模型不保证能读全小字或复杂公式；`deepseek-v4-pro` 不支持图片输入。
- 禁止截屏的页面（`FLAG_SECURE`）无法用 OCR 识别：系统返回的是黑屏，不是错误。若该应用只是防截图、题目文字仍可被无障碍读取，读屏路径仍能识别（已实测）；若它同时屏蔽无障碍文本，或题目本身是图片，则无法识别。
- 地方政策、时政等模型本身不知道的知识，正确率取决于模型与联网搜索命中情况；导入本地资料更稳定。
- MIUI/HyperOS 可能冻结后台服务；需要电池无限制、自启动，必要时锁定最近任务。
- 无障碍文本在页面切换后可能短暂滞后，代码里已加延迟与“只允许最新请求更新”的保护。
- 部分 App（如学习通作业页）的无障碍树只暴露题干和 A/B/C/D 选项字母、不暴露选项正文；1.0.5 起会自动回退 OCR 去读选项（实测可用）。若截图里的选项文字也看不清（模糊、遮挡、小字），模型可能只能给出有限推断。

## 安全

无障碍 + 悬浮窗属于高敏感权限组合。请只安装可信来源的 APK，并自行审查源码。

`com.dsh.screenqa.CAPTURE` 是一个导出的广播，用于让 TapTap 补丁触发识题。从 1.0.1 起：

- Android 14 及以上会尝试校验发送方包名/UID（白名单：`com.kieronquinn.app.taptap`、`com.android.shell`），并带 1.2 秒冷却、每分钟最多 8 次；
- 但 Android 17（HyperOS 实测）默认隐藏广播发送方身份：发送方未用 `BroadcastOptions.setShareIdentityEnabled(true)` 显式共享时，接收方拿到的 `getSentFromPackage()` 为 `null`、`getSentFromUid()` 为 `-1`。TapTap 补丁版没有 opt-in，因此 1.0.4 起：**拿得到身份时仍按白名单校验，拿不到身份时放行**，由冷却、限流和“同一时刻只跑一次识别”兜底；ADB 的 `am broadcast` 也能触发；
- Android 11–13 没有可靠的发送方身份 API，**任何应用仍可触发**，请勿在装有不可信应用的设备上开启无障碍。

安全问题请见 [SECURITY.md](SECURITY.md)。

## 许可证

本项目使用 **GNU General Public License v3.0**。详见 [LICENSE](LICENSE)。

你可以修改、分发，但衍生作品必须同样以 GPL-3.0 开源，并提供完整对应源码。

## 致谢

- [TapTap](https://github.com/KieronQuinn/TapTap)（GPL-3.0）：背部手势识别。
- [ML Kit](https://developers.google.com/ml-kit)：中文文字识别。
- [DeepSeek](https://www.deepseek.com/)：题目作答 API。

本项目与 TapTap、DeepSeek 官方均无隶属关系。
