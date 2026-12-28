# ScreenQA

一个 Android 屏幕识题助手：双击手机背面（或点快捷开关）后，读取当前屏幕的题目，调用 DeepSeek 给出答案，并在顶部胶囊里显示结果。

> 仅用于学习、复习和自测。请勿用于考试、测评或其他需要独立完成的场合。

> 当前源码包含未发布的修复。历史安装包仍保留原行为。应用图标现在进入设置页，识别需要明确触发。两端新保存的 API 密钥使用各自的系统加密服务。Android 默认关闭视觉上传和未提供身份的广播兼容。请先备份旧配置，升级细节见 [隐私说明](PRIVACY.md)。验证方法见 [测试说明](docs/TESTING.md)。

## 功能

- 静默截屏：使用 Android 无障碍服务的 `takeScreenshot()`，不弹系统截图预览。
- 自适应等待 + 自动重试：触发后轮询等待页面稳定（最多约 1.5 秒），识别不到或页面仍在加载时自动重拍重试（最多 3 次）。
- 优先读取当前应用的无障碍文字。文字不足或只读到选项字母时，若目标窗口可确认且适合截屏，隐藏胶囊后回退到 ML Kit 中文 OCR。
- 按题型分流模型：
  - 选择题 / 判断题 → `deepseek-chat`
  - 填空题 / 简答题 / 论述题 / 计算题 / 证明题 → `deepseek-reasoner`
  - 推理模型报告可恢复的模型或输出错误时可回退一次到不同的普通模型。鉴权、超时等终止性错误停止请求。
- 联网搜索：没有命中本地资料时，请求会附带 DeepSeek 服务端联网搜索工具（`deepseek_web_search`，由模型自行判断是否需要搜索），适合时政、地方政策、最新数据类题目；命中本地资料时不启用搜索，避免画蛇添足。模型不支持工具（400/422）时自动去掉工具重试。
- 视觉模型默认关闭。明确允许后，图形题已有截图或 OCR 无法识别时，可能将裁剪后宽度不超过 1080 像素的 JPEG 发给所选接口。文字可用时，视觉模型返回信息不足可退回文字作答。
- 资料按文件单独切段，题目二元组覆盖率至少 40% 才进入候选。片段可能含同文件的相邻文字。
- 普通模型和推理模型的输出预算分别为 2048 和 4096 tokens。
- 顶部胶囊只显示 `答案：...`（答案行带 Markdown 时也能提取），点一下展开完整解析。
- 本地知识库：
  - `题目|答案` 形式的 `.txt` 作为题库，命中后直接返回，不调用模型。
  - 普通 `.txt` 作为资料，按关键词检索相关片段，拼进提示词（RAG）。
- 支持双击背面触发（需要配套的 TapTap 补丁）或控制中心快捷开关。

## 环境要求

- Android 11（API 30）及以上，因为使用 `AccessibilityService.takeScreenshot()`。
- 原发布版有 Android 17 / HyperOS 4.0 的历史记录。当前修订需要在目标设备上重新验证手势、权限和 OCR。
- JDK 21、Android SDK 35、Gradle 8.9（仓库自带 Gradle Wrapper）。

## 构建

```bash
./gradlew :app:assembleRelease
```

产物：`app/build/outputs/apk/release/app-release.apk`

注意：默认 `release` 在没有 `keystore.properties` 时使用 debug 签名，方便本地构建。正式发布请复制 `keystore.properties.example` 为 `keystore.properties`，填入自己的 keystore 信息；构建会自动使用 release 签名。

## 安装与权限

1. 使用可信来源的应用。不同签名不能直接覆盖安装，测试构建建议使用独立测试设备。
2. 打开 ScreenQA 设置。只使用本地题库可留空密钥。在线使用时请核实 HTTPS 地址、提供商和模型，再填写密钥。视觉模型需另行勾选才会发送截图。
3. 保存后导入学习资料，授予悬浮窗权限并开启 ScreenQA 无障碍服务。
4. 在允许读屏的页面用控制中心快捷开关触发，或在设置中点“返回上一页并识别”。图标本身不触发读屏。

更完整的步骤见 [docs/INSTALL.md](docs/INSTALL.md)。

## 双击背面触发

使用 [TapTap 补丁](https://github.com/EEElysia1111/TapTap-ScreenQA-Patch) 时，ScreenQA 和 TapTap 必须使用同一可信签名，且配套补丁必须包含新的权限声明。选择“双击动作 → 启动应用 → ScreenQA”。Android 14 及以上由配套应用请求共享发送方身份。Android 11–13 需要在 ScreenQA 设置里手动勾选同签名兼容并保存。若签名或版本不匹配，请保留现有应用和数据，使用控制中心磁贴。

## Windows 便携桌面版（可选）

Android 版 APK 不能直接在 Windows 上运行（依赖 Android 无障碍服务与静默截屏）。`windows/` 目录下提供了一个独立的 Windows 便携 GUI 桌面版：

- **发布下载**：[ScreenQA Windows 便携版 v1.0.2](https://github.com/EEElysia1111/ScreenQA/releases/tag/windows-v1.0.2)（`ScreenQA-Windows-v1.0.2.zip`：`ScreenQA.exe` + `README.txt`；API Key 与题库由使用者在自己的电脑上配置，**不在发布包/仓库内**）。
- **单文件 `ScreenQA.exe` + 旁边 `data\` 文件夹**（配置、题库、日志都在里面），整个文件夹拷到 U 盘即可带走，换台 Windows 10/11 电脑双击即用；不需要安装 Python。
- **设置窗口**（仿手机版深色风格）：API Key / 地址 / 视觉模型 / 测试连接 / 联网搜索、全局热键（手输或录制）、监控屏幕、**截屏范围（整屏 / 自定义框选区域，点「录制选区…」鼠标框选题目区域）**、**暂停识别 / 恢复识别**、**本地自检（按所选范围实际截屏，不调用 API、不上传、不保存图片）**、卡片宽度与最大高度、答案字号、本地知识库管理（导入 / 删除 / 刷新 / 打开文件夹）、开机自启动、退出程序。
- 全局热键（默认 `Ctrl+Alt+Q`）→ 截取光标所在显示器（或只截框选的题目区域）→ 把截图交给 `deepseek-flash` 视觉模型读题（带本地题库/资料参考）→ 屏幕顶部答案胶囊，点开看解析（复制 / 设置 / 收起 / ×，卡片头部可拖动）。
- **Windows 的题库匹配**使用与 Android 接近的算法。有题库时仍会先向视觉模型发送截图进行转录，命中后省去第二次作答请求。与本地自检的区别见 [隐私说明](PRIVACY.md)。
- 支持多显示器、高 DPI；开机自启动（登录后 `--minimized` 后台运行）。
- v1.0.2：暂停识别时释放热键、取消/关闭结果后迟到的答案不再弹出；选区无效、系统拒绝截屏、截图黑屏/纯色时停止本次识别并提示（不会自动改截整屏）；识别进度只在首次显示时置顶；日志不再写入题目和答案内容（旧日志仍可能含历史内容，分享前请检查）。
- [Windows 使用与打包说明](windows/README.md) 和 [自动化测试说明](docs/TESTING.md) 提供运行命令。热键冲突时请在设置里改用未占用的组合。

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
TapTap 双击 / 快捷开关 / 设置页明确触发
        ↓
CaptureReceiver / ScreenQaTileService / SettingsActivity
        ↓
CapturePipeline（等待页面稳定 / 最多重试 3 次）
        ↓
QuestionProcessor
  ├─ 无障碍节点文本（优先；过滤网址工具栏，判断是否像题目）
  ├─ ML Kit 中文 OCR（回退；先隐藏胶囊再截屏）
  ├─ LocalKnowledge 题库匹配 / 资料检索
  ├─ 已允许且有截图的图形题或 OCR 不足 → 视觉模型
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
| `com.dsh.screenqa.permission.CAPTURE` | 本应用声明的签名级权限，限制配套广播的发送方 |

没有申请存储、相册、通讯录、定位、摄像头、麦克风权限。

## 隐私

Android 在题库直接命中或未配置密钥时不发起作答请求。在线请求可能含界面文字、资料片段和模型名称。启用视觉识别后还可能包含截图。Windows 在线识别会发送截图。密钥发往你配置的接口，选择自定义地址前请确认接收方可信。请核对 [各操作的数据流和存储说明](PRIVACY.md)。

## 已知限制

- Android 版只支持 Android；iOS 不可用。Windows 请用上面的 Windows 便携桌面版（`ScreenQA.exe`，或从源码运行）。
- 复杂公式、小字和图形可能识别不全。未开启视觉识别时，可用的文字仍能用于回答。
- 遇到受保护页面、无法确认目标窗口、权限变化或黑屏时，可能停止识别。只在允许读屏的页面使用。
- 地方政策、时政等模型本身不知道的知识，正确率取决于模型与联网搜索命中情况；导入本地资料更稳定。
- MIUI/HyperOS 可能冻结后台服务；需要电池无限制、自启动，必要时锁定最近任务。
- 无障碍文本在页面切换后可能短暂滞后，代码里已加延迟与“只允许最新请求更新”的保护。
- 部分 App（如学习通作业页）的无障碍树只暴露题干和 A/B/C/D 选项字母、不暴露选项正文；1.0.5 起会自动回退 OCR 去读选项（实测可用）。若截图里的选项文字也看不清（模糊、遮挡、小字），模型可能只能给出有限推断。

## 安全

系统先检查 TapTap 的签名级权限。Android 14 及以上对提供身份的广播再核对 UID 和可见包名，调试版同样执行校验。兼容选项仅适用于持有此权限且系统未提供身份的应用。广播相邻触发至少间隔 1.2 秒，每个 60 秒窗口最多 8 次。更多边界见 [SECURITY.md](SECURITY.md)。

## 许可证

本项目使用 **GNU General Public License v3.0**。详见 [LICENSE](LICENSE)。

你可以修改、分发，但衍生作品必须同样以 GPL-3.0 开源，并提供完整对应源码。

## 致谢

- [TapTap](https://github.com/KieronQuinn/TapTap)（GPL-3.0）：背部手势识别。
- [ML Kit](https://developers.google.com/ml-kit)：中文文字识别。
- [DeepSeek](https://www.deepseek.com/)：题目作答 API。

本项目与 TapTap、DeepSeek 官方均无隶属关系。
