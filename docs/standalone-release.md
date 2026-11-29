# 独立版发布机制

Pull request、`main` 推送和手动 CI 会构建并测试四种完整 Bundle 和 Windows x64 Studio 轻量版。若发布采用 `standalone-vX.Y.Z` 或 `standalone-vX.Y.Z-rc.N` 标签的 GitHub Release，五个压缩包均通过解压自检后才上传程序包和 SHA-256 文件。

## 发布步骤

1. 在 `main` 合并已通过常规测试的代码，并完成该版本要求的预测试和设备验收。独立版不替代 Issue #7 的协议锁定。
2. 确定版本号后，以目标提交创建并发布 GitHub Release，标签使用 `standalone-v1.0.0` 这样的格式。不要复用或移动已经发布的标签。
3. `Standalone package build and release` 工作流在四个平台固定使用发布事件记录的同一 Git 提交，安装 `packaging/requirements-standalone.txt` 中锁定的依赖，分别构建压缩包，解压后再次运行启动自检。PR 和 `main` CI 使用相同矩阵。Windows CI 同时验证轻量版能自动找到标准位置的环境、使用指定解释器，并在环境缺失时报告失败。Linux CI 在 Xvfb 中收集图形模块并验证程序启动。
4. 五个包通过后，发布任务核对标签、包内源码提交和 SHA-256，再按发布事件的 Release ID 上传缺失附件。十个附件都通过远端摘要核对后，最后上传 `release-manifest.json`，标记整套附件齐备。
5. 从同一个 Release 下载 `release-manifest.json`、目标平台的程序包及其 `.sha256` 文件。分别计算程序包和 `.sha256` 文件本身的 SHA-256，按文件名逐项与发布清单的 `sha256` 条目比对。若附件或清单条目缺失，或任一摘要不一致，暂停使用并联系发布者核对。在实际采集设备完成下述人工验收后才投入使用。

上传中断可重跑本次失败的发布任务，继续使用该次构建产物。如果 GitHub 留下状态为 `starter` 的同名空占位附件，由发布者确认是零字节的失败占位后，移除该占位再重跑。[GitHub 附件上传状态](https://docs.github.com/en/rest/releases/assets#upload-a-release-asset)

若已上传的同名附件摘要不同，工作流会报错并保留已有附件。遇到内容冲突，或需要改动源码和工作流时，请用新版本标签发布。

自动生成的目标为：

| Runner | 包内目标 | 文件名中的平台标识 |
| --- | --- | --- |
| `windows-2025` | Windows x64 完整 Bundle | `windows-x64` |
| `windows-2025` | Windows x64 Studio 轻量版 | `windows-x64-studio` |
| `ubuntu-24.04` | Linux x64 | `linux-x64` |
| `macos-15` | macOS Apple Silicon | `macos-arm64` |
| `macos-15-intel` | macOS Intel | `macos-x64` |

这些不是通用二进制。其他操作系统或处理器架构需要在对应 runner 上单独构建和验证。

## Windows Studio 轻量版

1. 在采集机首次打开 PsychoPy Studio 2026.2.5，等待 Studio 初始化该版本的 Python 环境。
2. 下载文件名以 `windows-x64-studio.zip` 结尾的程序包。完整解压后双击 `Start-StroopEfficacyLearning.exe`。
3. 启动器查找 `%APPDATA%\psychopy4\.python\2026.2.5\Scripts\python.exe`。将环境安装在自定义位置时，在提示窗口选择其中的 `python.exe`。启动前检查 Python 3.11 x64、实际 PsychoPy 版本、Qt 导入与 PTB 键盘初始化。
4. 如果没有可用的环境，下载同一 Release 中以 `windows-x64.zip` 结尾的完整 Bundle。两个包使用同一份实验代码，默认保存到同一个持久数据目录。轻量版在会话元数据中记录实际 Python、PsychoPy 和 Psychtoolbox 版本。

## 源码适配

- `stroop_efficacy/runtime.py` 区分源码／Studio 与 PyInstaller 运行，读取包内 `build-info.json`，并解析持久数据目录。
- `run.py --standalone-smoke-test` 读取嵌入的构建信息，计算当前可执行文件的 SHA-256 并测试数据目录能否写入。构建脚本把解压后实际运行的文件摘要与归档前的程序比较，同时核对源码版本记录和符号链接。
- `packaging/build_standalone.py` 强制要求 `--tag` 或 `--version`，拒绝生成无版本包；同时要求工作树来自干净、可识别的 Git 提交。使用 `--output-root` 时，可指定仓库之外或已被 Git 忽略的输出目录。
- 构建记录包含发布版本、源码提交、入口与模块 SHA-256、Python／PsychoPy／PyInstaller 版本、目标平台和构建时间。包外也附一份供核对。
- `packaging/standalone-README.txt` 是包内的 `START-HERE.txt`，说明启动、数据位置和验收限制。

## 数据位置与升级

独立版不把会话写入程序目录。默认位置为：

- Windows：`%LOCALAPPDATA%\EVC-Lab\StroopEfficacyLearning\data`
- macOS：`~/Library/Application Support/EVC-Lab/StroopEfficacyLearning/data`
- Linux：`${XDG_DATA_HOME:-~/.local/share}/EVC-Lab/stroop-efficacy-learning/data`

因此重新解压或升级程序不会覆盖已有场次。登记页显示实际路径。需要统一采集目录时，可在启动前设置 `STROOP_EFFICACY_DATA_DIR`；该位置必须可写，并按项目要求控制访问和备份。源码／Studio 模式使用入口脚本旁的 `data/`。

## 发布验收边界

启动自检不打开窗口，也不测量显示延迟或实体键盘时间戳。每个目标采集平台仍需：

1. 在未预装 Python／PsychoPy Studio 的环境验证启动、中文界面、全屏、字体、PTB 键盘和中文输入法。
2. 从同一提交分别运行 Studio 与独立版，核对三种模式、A/B 分配、288 段调度、积分与来源反馈、两类探测、Esc 中断和导出。
3. 核对常驻登记、失败重试、场次保存状态、筛选和关闭；确认升级后仍能按编码找到旧场次。
4. 完成 Issue #7 的完整预测试，并记录采集版锁定的提交、协议参数、设备与预处理口径。

macOS 包目前未签名和公证；Linux 包依赖目标机的图形桌面、OpenGL、音频及 Psychtoolbox 运行环境。若项目需要签名、公证、安装器或更多架构，应另行验收后再加入发布矩阵。
