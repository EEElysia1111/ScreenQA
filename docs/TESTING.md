# ScreenQA 测试与构建

在主仓库根目录运行以下命令。建议用一份只包含源码、资源和测试的独立副本，保留正在使用的配置、题库和旧构建。不要把生产签名文件或运行数据放进副本。

## Android

使用 JDK 21、Android SDK 35、Gradle 8.9。首次使用 Wrapper、Android 插件、JUnit、Robolectric、JaCoCo 或 ML Kit 依赖时需要下载相应文件。Robolectric 的 Android 系统镜像有独立缓存，Gradle 离线模式本身不能保证镜像齐全。

```powershell
.\gradlew.bat :app:test :app:jacocoDebugReport :app:lintDebug :app:lintRelease :app:assembleDebug :app:assembleRelease
```

- JUnit 4 与 Robolectric 在 API 30 和 35 上分别运行测试。Debug 与 Release 还会各执行一次。同一方法的不同系统或构建结果要分列统计。
- 测试通过合成窗口、位图和替身连接验证权限、前台窗口、节点过滤、轮询、取消、OCR 回调、模型选择、重试、请求体、题库、悬浮窗和设置。网络测试不会调用付费接口。
- `CredentialStoreTest` 使用仅在测试中提供的内存密钥和真实 AES-GCM，覆盖旧偏好迁移、重开、更新、清空、损坏、丢失、非法地址、写入失败和表单状态。它无法代替系统 Keystore 的设备验收。`CaptureReceiverTest` 检查签名权限、发送方校验、兼容和限流。悬浮窗和截屏测试包含旋转、标题拖动、黑屏导航栏、冷却、取消与重新连接。
- 各变体结果在 `app/build/reports/tests/testDebugUnitTest/` 和 `app/build/reports/tests/testReleaseUnitTest/`。机器可读结果在 `app/build/test-results/`。
- Debug 的 JaCoCo 覆盖率见 `app/build/reports/jacoco/jacocoDebugReport/html/index.html` 和同级报告目录中的 XML。统计主模块包内已编译 Java 类的行与分支，包含两种系统的执行数据。
- Lint 结果见 `app/build/reports/lint-results-debug.html` 和 `lint-results-release.html`。APK 位于 `app/build/outputs/apk/`。没有正式签名配置时 Release 也用测试证书。请用 Android 构建工具中的 `apksigner verify --verbose --print-certs` 和 `zipalign -c -P 16 4` 分别检查每个 APK。

## Windows

使用带 Tk 的 Windows Python 3.10 或更高版本。以下命令在 PowerShell 运行。测试不需要真实 API 密钥。桌面测试使用隐藏的 Tk 窗口、合成图片、临时目录、模拟输入和本机回环 HTTP 服务。启动项测试仅在临时目录生成快捷方式。完整运行需要 Windows、PowerShell 和系统自带的快捷方式支持。

```powershell
python -m pip install -r windows\requirements.txt
python -m pip install coverage pyinstaller
python -m coverage run --branch --source=windows --omit="*/tests/*" -m unittest discover -s windows\tests -v
python -m coverage report --precision=2
python -m coverage html
python -m coverage json -o coverage.json
```

覆盖率统计 `windows/credentials.py`、`windows/knowledge.py` 和 `windows/screenqa_win.py`。`test_credentials.py` 在临时目录使用当前用户的真实 DPAPI，验证回读、旧配置兼容、密文替换、损坏、环境覆盖和失败回退。HTML 入口为 `htmlcov/index.html`。综合覆盖率按已执行语句和已走过分支合并计算，报告中还可以分别读取二者的分子和分母。只测跨平台题库可用 `python -m unittest discover -s windows/tests -p test_knowledge.py -v`。

### 打包与启动检查

```powershell
$out = Join-Path ([IO.Path]::GetTempPath()) ("ScreenQA-" + [guid]::NewGuid().ToString("N"))
.\windows\build-exe.ps1 -OutDir $out -NoUpx
$exe = Join-Path $out "ScreenQA.exe"
$run = Start-Process -FilePath $exe -ArgumentList "--version" -PassThru -Wait -WindowStyle Hidden
if ($run.ExitCode -ne 0) { throw "版本检查失败" }
Get-FileHash -LiteralPath $exe -Algorithm SHA256
```

单文件版无控制台窗口，版本检查以退出码为准。分发包只放程序、说明和适用的许可文件。检查包中没有个人配置、日志、题库、密钥或签名材料。命令行 `--test-image` 会发送图片，做离线冒烟测试时必须用临时数据目录、合成图片、假密钥和受控的本机回环接口。

## 实机验收

- 在空白测试设备中关闭联网，用合成凭据写入旧偏好。读取迁移后检查偏好及密文不含该值，关闭并重启进程，核对系统 Keystore 能解密。仅在独立测试目录破坏合成密文，验证拒绝联网、保留记录和明确重填。清空后检查本地题库仍可用。
- 使用同一独立测试证书构建配套应用，另用不同证书构建不受信任的测试发送方。核实权限授予与拒绝。分别记录磁贴、兼容开关、双击或三击动作回调和真实敲击传感器测试结果。模拟动作无法证明设备的传感器识别率。
- 默认将空白页、密文损坏和权限撤销纳入离线验收，检查失败时没有发起网络请求。检查截图重试上限和系统限频。悬浮窗展开后测试拖动标题、横竖屏切换与撤销授权。分别向左右旋转，在两个横屏方向实际点按“×”，确认按钮没有被导航栏或屏幕开孔遮挡。冷启动测试设备后，从磁贴和手势分别触发，点击胶囊中央，再将展开卡片拖到最上方并关闭。系统报告的状态栏边距有时会小于实际拦截触摸的范围。

- 在隔离的测试设备上使用自己准备的非敏感页面，核对初始权限、快捷开关、配套广播、切换窗口、分屏、输入法、画中画和撤销授权。分别在其他窗口可见和关闭时对同一张合成图片触发，前者应停止截图，后者应能重新识别。确认旧请求无法更新界面，不对受保护页面测试读屏。
- 用测试图片核对真实 OCR 的中文、小字、公式和图形。核对视觉开关关闭时不会上传截图。离线回调测试无法评价真实识别率和在线答案准确率。
- Windows 在不同缩放和多显示器排列下验收热键冲突、选区失效、暂停与关闭、恢复和退出。保留旧版本及其数据，另建数据目录测试。
- TapTap 的补丁和集成测试在独立仓库。归档工具和历史评测脚本不计入客户端覆盖率。
