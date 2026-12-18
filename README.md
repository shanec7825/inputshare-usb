# InputShare Desk

一张桌子，两块屏幕。把 Windows 鼠标推给旁边的 Android 平板，伸手可及，不再需要打开远程桌面。Windows 控制台使用 WPF 矢量组件，并区分「USB 已连接」「鼠标已握手」「音频转发进程在线」和「文件通过校验」；没有收到服务信号，不显示成功。

![InputShare Desk：跨屏控制、剪贴板、传文件和声音在同一个原生窗口中](docs/single-screen.png)

## 先看，不碰设备

在 Windows 10/11、.NET Framework 4.8 和 Windows PowerShell 5.1 上，从项目目录运行：

```powershell
.\build.ps1
.\InputShareDesk.exe --preview
```

构建使用 Windows 自带 .NET Framework C# 编译器，不拉取 NuGet 包。预览不用 Python、平板、USB 调试、录音或剪贴板。面板内可调整预览选项，退出不写入设置。

## 一屏使用

- **鼠标**：移动速度、切入落点、Shift 横滚；调节自动保存，下一次启动鼠标生效。鼠标从左边缘进入平板；Ctrl+Alt+S 返回电脑。
- **剪贴板**：文字关闭、仅平板到电脑或双向；图片夹页入口单列。「夹页可打开」不是「已经贴入图片」。
- **文件**：发到平板或从 Download 接到电脑。显示实际字节，SHA-256 校验完成才到 100%；同名不覆盖。
- **声音**：把平板输出经 USB 转到电脑当前播放设备。只在手动打开后转发，不采集麦克风，不改 Windows 默认声音或音量；不同 Android 或受保护媒体的行为可能不同。
- **托盘**：关闭窗口会收起服务，双击图标恢复。要完全结束，请点托盘菜单「退出」。

## 连接真机

把 `workstation.example.json` 复制为 **workstation.local.json**，在文件内指定本机路径。示例不含个人路径，真实配置不会被提交。用 `Start.cmd` 或直接运行 `InputShareDesk.exe`。

| 配置字段 | 含义 |
| --- | --- |
| python | Python 3.10+ 解释器路径，或已在 PATH 上的 python.exe |
| adb | 已安装 Android SDK Platform Tools 中 adb.exe 的绝对路径 |
| scrcpy | 官方 Windows 版 scrcpy.exe 路径（与其 scrcpy-server、DLL 放在原目录） |
| model | 可选的设备型号过滤值；留空时仍须有唯一、已授权且经 USB 确认的设备 |
| legacyRoot | 可选：已有兼容 InputShare Unified 1.4 本地适配器的根文件夹 |

**公开代码不等于闭源适配器的替代品。** 独立构建可以打开完整控制台；配置 Python/ADB 和 scrcpy 后，可以传文件、转平板声音。跨边缘鼠标、文字同步和图片贴入还需要已有兼容的 1.4 引擎与本地图片组件。标准 scrcpy/adb 本身不会实现这个边缘手势和图片夹页。未配置的能力会显示不可用，不会把文件发送冒充图片粘贴。

通过 Android 开发者选项，在自己的平板上启用 USB 调试并确认电脑。连接前先在本机启动用户安装的 ADB；程序只检查环回的 5037 / 5038，不切换未知网络设备，不终止其他 ADB 服务。首次打开不接管鼠标，不自动播放音频。首次授权、设备选择或系统音量由使用者自己决定。

## 可重复验证

```powershell
python -B -m unittest discover -s tests -v
.\build.ps1
New-Item -Type Directory -Force proof | Out-Null
$p=Start-Process .\InputShareDesk.exe -ArgumentList '--proof', 'proof' -WindowStyle Hidden -PassThru -Wait
$p.ExitCode
```

`--proof` 从同一套真正的 WPF 内容控件生成 100/125/150% 原生渲染 PNG；测试检查控件边界、输入值和状态绑定。它不采集桌面截图，不访问设备，不等价于用三台显示器做真机试验。单元测试使用内存数据和本地测试文件，不读取个人剪贴板。

## 源码和依赖

`app/` 原生界面和托盘；`backend/` 本地标准输入输出控制器、USB 文件传输与音频管理；`tests/` 离线回归。详见 [依赖与边界](docs/DEPENDENCIES.md)。仓库不提供修改过的第三方可执行文件、签名密钥、真实设备资料、日志或用户的本机配置。