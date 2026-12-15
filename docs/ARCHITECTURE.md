# 架构说明

## 组件

| 组件 | 作用 |
| --- | --- |
| `TriggerActivity` | 应用图标入口；透明 Activity，触发截屏后结束 |
| `CaptureReceiver` | 接收 TapTap 广播 `com.dsh.screenqa.CAPTURE`，尽量校验发送方身份、限流并检查管线是否空闲后交给 `CapturePipeline` |
| `ScreenQaTileService` | 控制中心快捷开关 |
| `CapturePipeline` | 统一触发流程：轮询等待文本稳定、回退 OCR、隐藏悬浮窗、重拍重试 |
| `ScreenCaptureService` | 无障碍服务；`takeScreenshot()`；读取当前窗口及其他应用窗口文本（按屏幕位置排序、过滤网址栏） |
| `QuestionProcessor` | 判断文本是否像题目、题型判断、题库匹配、资料检索、图形题视觉兜底、联网开关、模型选择、请求序号控制 |
| `LocalKnowledge` | 读取 `.txt`，解析题库，切段与关键词检索（带覆盖率门槛） |
| `DeepSeekClient` | OpenAI 兼容的 `/chat/completions` 请求；文字 / 视觉两种消息；可附带 DeepSeek 服务端联网搜索工具 |
| `OverlayManager` | 顶部胶囊与展开卡片 |
| `SettingsActivity` | API Key、模型、知识库导入、权限入口 |

## 触发流程

```text
TapTap 双击
  → LaunchAppAction 发送广播
  → CaptureReceiver
  → CapturePipeline.start()
  → 每 120ms 轮询无障碍文本，连续 2 次稳定后交给 QuestionProcessor.processText()
  → 若约 1.5 秒内没有像题目的文本：隐藏胶囊 → 180ms 后 ScreenCaptureService.capture()
  → QuestionProcessor.process(bitmap)（OCR 不可用时由 CapturePipeline 重拍，最多 3 次）
```

应用图标和快捷开关走相似路径，但不经过广播。

广播发送方校验的细节：Android 14+ 上若系统提供了发送方包名/UID，就只放行 `com.kieronquinn.app.taptap` 和 `com.android.shell`；Android 17 默认隐藏发送方身份（发送方未用 `BroadcastOptions.setShareIdentityEnabled(true)` 显式共享时，`getSentFromPackage()` 为 `null`、`getSentFromUid()` 为 `-1`），TapTap 补丁版实测拿不到身份，此时放行，仅依赖 1.2 秒冷却、每分钟 8 次限流和 `CapturePipeline` 的空闲检查兜底。

## 文本来源

1. 优先 `AccessibilityNodeInfo` 树：`ScreenCaptureService.extractText()`。会扫描活动窗口及同应用的其他窗口，按屏幕位置排序，并过滤浏览器地址栏/`data:` URI。
2. 判断文本是否"像题目"（问号、括号/填空、两个以上 A–D 选项、常见设问词等），避免把浏览器工具栏误当题目；不像时回退 OCR。另外，若文本“有选项字母但没有选项正文”（如学习通作业页：A/B/C/D 单独成项、选项正文为自定义绘制，无障碍树里只有字母），`QuestionProcessor.lacksOptionTexts()` 会判定为不可用，`CapturePipeline` 会立刻回退 OCR 读取选项，而不是把残缺文本发给模型。
3. OCR 回退：先隐藏悬浮胶囊再截屏，裁剪掉状态栏/导航栏，灰度 + 对比度增强并放大 1.6 倍；不够用再以 2.2 倍重试一次。
4. 黑屏检测：`FLAG_SECURE` 页面不会让 `takeScreenshot()` 报错，而是返回全黑画面（Android 17/HyperOS 实测）。`ScreenCaptureService.isBlackFrame()` 采样内容区（排除状态栏/导航栏）判断全黑，命中时跳过 OCR 并重拍，最多 3 次；仍为全黑则提示“当前页面禁止截屏”。`onFailure` 的 1–6 号错误码也会映射成对应中文提示（禁止截屏、太频繁、无截屏权限等）。
5. 图形/图片题视觉路径：题干含“如图/图中/下图/上图/图示/见图/如下表/下表/图1/图①”等，或 OCR 完全读不出时，`QuestionProcessor` 把截图裁掉上下 3.5%、缩到宽 1080、JPEG 82 后以 `image_url`（`detail: high`）发给视觉模型（默认 `deepseek-flash`）；OCR 文本与命中的本地资料作为辅助文字一起发送。视觉失败或回答“信息不足”时回退文字模型；只有 OCR 不可用且 `CapturePipeline` 传了回调时才重拍。

这样能避免 OCR 把选项字母、标点、专有名词认错。

## 题型与模型

`QuestionProcessor.shouldUseReasoner()`：

- 含“选择题/单选题/多选题/判断题”或至少两个 A/B/C/D 选项 → `deepseek-chat`
- 含“填空/简答/论述/名词解释/简述/试述/问答/计算题/解答题/证明题”或 `____` → `deepseek-reasoner`
- 其余 → `deepseek-chat`

含图形关键词且拿到了截图位图时优先视觉模型（`deepseek-flash`，最多 2048 tokens）。`DeepSeekClient` 对 `reasoner` 不发送 `temperature` 参数；`max_tokens` 为 chat 2048 / reasoner 4096；调用失败时回退 `chat`。

联网搜索：`QuestionProcessor.ask()` 只在**没有本地资料命中**时给请求附带 `tools: [{"type":"deepseek_web_search"}]`（由模型自行决定是否检索），命中本地资料时确定性关闭；DeepSeek 返回 400/422（例如模型不支持工具）时自动去掉 tools 重试一次。

本地资料检索：`LocalKnowledge.retrieve()` 先按题目二元组计算每个片段的覆盖率（`交集 / 题目二元组数`），覆盖率 `< 0.40` 的片段丢弃；题目全文出现在片段中时覆盖率按 0.99 计。没有相关片段时不拼接任何“参考”，避免把无关内容发给模型。

## 并发与“上一题”问题

- 每次 `process()` 生成递增 `requestId`。
- 只有 `requestId == LATEST_REQUEST` 的回调才能更新胶囊。
- 旧请求晚到的结果会被丢弃，避免覆盖当前题。
- `CapturePipeline` 用 `GENERATION` 序号丢弃过期轮询/截图回调；重复触发时若仍在等待则忽略。
- `CapturePipeline.PENDING` 只在等待节点文本、隐藏胶囊、截屏与 OCR 期间为 true；一进入处理/请求阶段就复位（1.0.4 修复），否则 OCR 成功后 `PENDING` 永远为 true，后续广播触发会被当成“管线忙”静默丢弃。
- 触发后自适应等待：连续两次读到相同文本才发送；页面加载慢时回退 OCR 并重拍，最多 3 次。

## 悬浮窗

`OverlayManager` 使用 `TYPE_APPLICATION_OVERLAY`：

- 顶部居中、位于状态栏下方（避开 MIUI 灵动岛）、不可聚焦、不拦截触摸。
- 截屏前会临时移除胶囊与卡片，避免 OCR 把答案胶囊拍进题目。
- 胶囊只显示 `答案：` 行。
- 点击展开完整解析，带关闭按钮。

## 隐私边界

- 图片只在内存中处理。
- 题目文字发送到用户配置的 API。
- 本地知识库不离开设备；命中片段会随请求发送。
