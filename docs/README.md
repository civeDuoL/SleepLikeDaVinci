# Sleep Like DaVinci 技术文档

SLD 在 Windows 上识别 Codex 的一轮回复结束，按项目规则决定提醒强度，再通过局域网让 Android 手机显示项目名、振动或响铃。以下内容对应 0.8.0。

## 按问题查找

| 想了解的内容 | 推荐阅读 |
| --- | --- |
| 换了 IP、两端没出现校验码、锁屏不响 | [连接与排查](troubleshooting.md) |
| 如何找到 Codex 任务、判断项目和紧急度、避免重复提醒 | [事件与项目路由](architecture.md) |
| 如何自动找手机、更新 IP、完成首次配对、处理输入 | [发现与配对](pairing.md) |
| 提醒报文、手机回执、响铃和 APK 传输 | [通知与更新协议](delivery.md) |
| 怎样授权关机、两端如何取消、哪些情况会拦截 | [手机确认与本轮自动关机](shutdown.md) |
| 如何构建、测试、管理发布物、发布下载站 | [构建、验收和发布](release.md) |

## 各组件怎样协作

```mermaid
flowchart LR
    C[Codex 主对话] --> W[Windows 日志监听]
    C -.可选.-> H[Stop 钩子]
    W --> P[按项目匹配和轮次去重]
    H --> P
    P -->|TCP 47861| S[Android 接收服务]
    D[Windows 配对窗口] <-->|UDP 47863| F[设备发现]
    D <-->|TCP 47862| Q[手机确认配对]
    D -->|验证、试听或更新| S
    S --> N[通知栏与前台弹窗]
    S --> A[系统闹钟音量响铃]
    S --> U[Android 安装确认]
    S <--> PWR[Windows 单次授权与关机检查]
    Fd[公开版本清单及 APK] --> U
```

Windows 和手机都不依赖网站收发提醒。手机从下载站检查公开版本号，用户点下载后才获取新版 APK。可以在菜单关闭自动检查。自动发现只提供地址，手机端接收服务还会验证配对信息。使用前请确认两个设备处在可信局域网，避免将服务端口映射到公网。

## 建议的源码阅读顺序

1. 从 [desktop.py](../desktop.py) 的 `App.pair`、`App.test` 和 [watch.py](../watch.py) 的 `Watcher.poll` 看入口。
2. 跟到 [sld.py](../sld.py) 的 `handle → route → claim → publish`，核对一条提醒何时会发出。
3. 在 [Protocol.java](../android/src/Protocol.java) 找到同一套字段的读取和回执，再看 [ReceiverService.java](../android/src/ReceiverService.java) 的 `deliver` 和 `ring`。
4. 遇到连接问题时，从 [pairing.py](../pairing.py) 对照 [QuickPair.java](../android/src/QuickPair.java) 查看校验码出现前后的不同阶段。

[返回项目首页](../README.md)
