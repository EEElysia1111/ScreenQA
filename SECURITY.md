# Security Policy

## 报告问题

请通过 GitHub 的 **Private vulnerability reporting** 或 Security Advisory 联系维护者，不要在公开 Issue 中贴出可利用细节、API Key 或个人信息。

## 范围

本应用使用无障碍服务和悬浮窗，属于高敏感权限组合。以下问题尤其重要：

- 任意应用可触发截屏或读取屏幕内容
- 广播/组件导出导致的权限绕过
- API Key 泄露
- 本地知识库路径穿越
- 恶意构造的题目文本导致的注入或崩溃
- 供应链/依赖漏洞

## 不在范围内

- 需要 root、解锁 Bootloader 或物理接触设备的攻击
- 用户自行安装的第三方修改版 APK
- DeepSeek API 本身的安全问题（请联系 DeepSeek）
- 社会工程或用户主动泄露 Key

## 当前工作树的边界

- 应用图标只进入设置。设置页未导出。控制中心磁贴和无障碍服务分别受系统绑定权限保护。
- `CaptureReceiver` 的 `android:permission` 要求发送者持有 `com.dsh.screenqa.permission.CAPTURE`。系统按 [签名级权限](https://developer.android.com/guide/topics/manifest/permission-element) 和 [接收器声明](https://developer.android.com/guide/topics/manifest/receiver-element) 执行校验。配套应用发送前也检查签名和权限。调试版没有 shell 例外。
- Android 14 及以上，配套补丁用 [BroadcastOptions.setShareIdentityEnabled](https://developer.android.com/reference/android/app/BroadcastOptions#setShareIdentityEnabled(boolean)) 请求共享身份。接收端核对已安装 TapTap 的 UID 和系统提供的包名。单独的包名不能通过校验。
- 未提供身份的请求默认拒绝。Android 11–13 需要明确开启同签名兼容，此时其他持有该签名级权限的应用也可能触发。请保护签名私钥，不要共用公开测试证书。若无法使用同一可信签名，请保留已有数据，使用磁贴。冷却 1.2 秒和每 60 秒最多 8 次用于减少重复操作。
- Android 只处理可识别的当前应用，发现密码节点、活动窗口变化或截图前检测到其他应用窗口时停止对应操作。窗口树无法识别所有隐私内容。
- 密钥密文与记录编号和接口地址绑定。Windows 使用当前用户的 DPAPI，Android 使用 Keystore 生成的独立 AES 密钥，不要求设备具备硬件密钥库。请保护原设备和旧备份。接口请求禁止重定向，响应上限为 2 MiB。收到鉴权错误或超时后不自动重复上传。
- 本地加密不验证接口运营者的身份。首次迁移前请先核实旧地址，之后改地址请在设置中明确保存。无法解密时保留原记录并暂停使用该凭据。备份还原和清理的限制见 [隐私说明](PRIVACY.md)。
- 详细数据流见 [隐私说明](PRIVACY.md)。旧发布版并不自动具备上述保护。

## 发布校验

正式 Release 会提供 APK 的 SHA-256 校验和。请只从本仓库的 Releases 下载。

## 签名

- 官方构建使用维护者持有的 release keystore。
- 仓库不包含任何 keystore、密码或 API Key。
- 发现签名不一致时请停止覆盖安装并联系维护者。卸载可能清除现有数据。

## 免责声明

本项目按“现状”提供，不提供任何担保。使用本软件造成的成绩、账号、数据或设备问题由使用者自行承担。
