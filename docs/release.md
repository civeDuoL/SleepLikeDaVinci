# 构建、验收和发布

[文档目录](README.md) · [配对时序](pairing.md) · [连接排查](troubleshooting.md)

## 依赖和目录

- Windows x64，Python 3.10 或更高版本，含 Tk。正式构建使用 [requirements-build.txt](../requirements-build.txt)，其中包含 [requirements.txt](../requirements.txt) 中生成临时证书所需的 `cryptography`。
- Android 使用 JDK 17、SDK Platform 36、Build Tools 36.0.0。通过 `JAVA_HOME` 和 `ANDROID_SDK_ROOT` 指定，也可以使用 [android/build.py](../android/build.py) 中默认的本机 Unity 工具链。
- 已经配置解释器时使用相同环境。先核对现有依赖。若希望隔离构建依赖，可以用当前解释器安装至项目的 `.build-tools`。它只存放包，不需要在仓库中新建虚拟环境。
- 旧版的 `.cmd` 启动器已移除。双击 `Sleep Like DaVinci.pyw` 优先启动 `dist` 中与版本匹配的便携版，没有 EXE 时才运行源码。直接调试源码使用 `python desktop.py`。

```powershell
python -c "import sys, tkinter as t; print(sys.executable, t.Tcl().eval('info patchlevel'))"
python -m pip show cryptography PyInstaller Pillow
```

在核对依赖后，如有需要再安装构建依赖。

```powershell
python -m pip install --target .build-tools -r requirements-build.txt
```

## 生成同版本的两端

从仓库根目录按以下顺序执行。准备发布新版本时，同时修改 [sld.VERSION](../sld.py)、Android 清单的 `versionName` 和 `versionCode`，并更新 [站点首页](../site/index.html) 与 [下载响应头](../site/_headers)。Android 的版本号整数必须递增。

```powershell
python -B -X utf8 -m unittest -v
python -B -X utf8 android/build.py
python -B -X utf8 build_windows.py
python -B -X utf8 build_site.py
```

| 阶段 | 实现与验证 |
| --- | --- |
| Android | AAPT2 处理资源与清单，javac 编译，D8 生成 DEX，zipalign 对齐，apksigner 签名并验证。使用临时工作目录，成功后才替换 APK。 |
| Windows | PyInstaller 生成单文件 GUI 程序，包含图标和同版本的 APK。Conda 环境优先选当前解释器的 Tcl/Tk 动态库。构建结束后从 EXE 读回 APK 和显式指定的动态库，对照原始文件。 |
| 网站 | 只复制清单中的 HTML、CSS、JS、图标、响应头及当前版本的两个应用、校验文件和 `android.txt`。验证下载链接、响应头与大小。普通执行只生成校验清单和临时预览目录，退出时回收预览文件，不会发布。 |

`dist` 是成品目录，只应保留当前版本的 EXE、APK 和 `SHA256SUMS.txt`。发布新版本时先归档旧成品并核验归档可读，保留应用数据和签名材料。`build` 是可再生的中间结果。`.sld-archive` 是本地封存目录，任何归档、签名文件、个人配置都不应提交到 GitHub 或复制到下载站。

### 签名与覆盖安装

首次执行 Android 构建会生成 `android/local-test.p12` 和 `android/local-test.password`。请离线备份并妥善保管。若遗失原密钥，重新生成的 APK 无法覆盖既有安装。不要把这两个文件放进仓库、站点、安装包或问题报告。公开源码的自行构建者应使用自己的签名。

Windows 便携版没有 Authenticode 签名。发版前检查 [SHA-256 清单](https://sleep-like-davinci.pages.dev/downloads/SHA256SUMS.txt) 和实际文件。下载后也可以在本地用 `Get-FileHash` 复核。

## 自动化测试覆盖

[测试主流程](../test_sld.py) 和 [配对测试](../test_pairing.py) 使用临时配置，不读取真实手机密钥。测试依赖 JDK 的部分在找不到编译器时会跳过，验收时应检查测试输出中的跳过项。

- 用临时数据库覆盖迁移的项目归属、共享目录、七天边界、归档对话、钩子安装卸载和轮次去重。
- 用实际 Tk 控件覆盖自动补点、长码分组、粘贴、退格、草稿保护与三种配对按钮的分流。
- [Loopback.java](../android/test/Loopback.java) 直接复用 Android 的 `Protocol` 与 `Discovery` 类，验证 UDP 候选和认证响应、TLS 双端校验码、拒绝确认、错误密钥、中文项目名、不同提醒强度和更新数据。
- `test_handover_delivers_once_to_a_new_address` 用两个回环地址模拟 DHCP 换址。旧地址无法连接后，必须先完成带身份校验的 UDP 查询，再从新地址收到无声验证回执，保存新地址，最后只送达一次项目提醒。
- [LocalPhone.java](../android/test/LocalPhone.java) 用于同机手工验收 Windows 便携版。它只接受本机私网地址，使用一次性测试密钥，模拟一次配对与无声验证。只在隔离的测试用户目录运行，不要拿它替换日常配置。它不会发出真实手机铃声。

- [桌面测试](../test_desktop.py) 覆盖提示超时、分段输入、设置授权默认值、项目折叠与托盘异常。Windows 桌面会话下设置 `$env:SLD_TRAY_TEST="1"` 可启用真实托盘图标创建、重建与回收测试。
- [关机测试](../test_power.py) 使用模拟时钟、模拟关机接口，覆盖倒计时、取消、通信中断、任务变化和提交前检查。与 [CompanionChecks.java](../android/test/CompanionChecks.java) 联测时使用本机回环端口，直接验证 Android 端确认状态、更新清单解析和哈希校验。

## 真机验收清单

| 场景 | 通过条件 |
| --- | --- |
| 首次配对 | 手机点快速配对，电脑找到地址，双端校验码一致，手机允许后电脑才保存 |
| 拒绝、取消、超时 | 手机取消后可立即重新等待，电脑保留原配对信息 |
| 已配对手机换地址 | 手机重新显示当前 IP，电脑启动或首次连接失败后能用旧密钥验证新地址 |
| 广播被隔离 | 手填 IP 后能通过可达的 TCP 端口连接 |
| 另一部手机出现 | 未经确认的发现结果不得修改配对配置 |
| 关闭接收 | 电脑测试连接显示失败，不虚报成功 |
| 项目与锁屏 | 开启的项目在完成后提醒且显示项目名，关闭的项目不提醒，锁屏与亮屏分别测试 |
| 设置 → 测试响铃 | 先调低闹钟音量，测试提前停止及 30 秒自动停止 |
| 更新 | 同签名高版本出现更新图标，用户确认后覆盖安装。旧版本不触发更新 |
| 后台恢复 | 关闭界面但保持接收，锁屏后仍能接收。手动停止后重开应用仍保持关闭 |
| 无电脑更新 | 关闭局域网接收，手机菜单独立检查更新。仅在发现高版本时提示下载，安装需用户确认 |
| 提醒历史 | 多条任务显示最新居中，浏览历史不会被轮询打断，连接和铃声测试不写记录 |
| 关机保护 | 保留工作文档时显示阻碍，关机必须被拦截。其他流程使用模拟关机测试，不在工作电脑上提交真实关机 |

## 手工发布

源码和安装包分别发布。先检查 Git 暂存区只包含源码、文档和发布脚本。网站使用已登录的 Wrangler CLI，显式指定已创建的 Pages 项目。从仓库根目录运行如下命令。

```powershell
python build_site.py --deploy --project sleep-like-davinci
```

Wrangler 未在 PATH 中时，用 `--wrangler` 指定可执行文件路径。发布后从正式域名重新下载 EXE、APK、校验文件和 `android.txt`，并对照 `dist` 中的文件。只有在下载链接、字节内容和页面版本一致后才算完成更新。
