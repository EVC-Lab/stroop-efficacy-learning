# 程序包发布机制

Pull request、`main` 推送和手动 CI 会构建并测试四个平台各自的完整 Bundle 和 Local PsychoPy 轻量版。若发布采用 `vX.Y.Z` 或 `vX.Y.Z-<预发布标识>` 标签的 GitHub Release，八个程序包均通过启动自检后才上传程序包和 SHA-256 文件。

## 发布步骤

1. 在 `main` 合并已通过常规测试的代码，并完成该版本要求的预测试和设备验收。自动构建与自检不替代 Issue #7 的协议锁定。
2. 确定版本号后，以目标提交创建并发布 GitHub Release，标签使用项目版本，如 `v1.0.0`、`v1.0.0-beta.1` 或 `v1.0.0-rc.1`。完整 Bundle 与 Local PsychoPy 共用同一标签，包型通过附件文件名区分。历史发布沿用原有标签及下载链接，不复用、不移动。
3. `Package build and release` 工作流在四个平台固定使用发布事件记录的同一 Git 提交，用构建环境的 Python 3.11 安装 `packaging/requirements-release-build.txt` 中锁定的依赖，分别构建压缩包，解压后再次运行启动自检。PR 和 `main` CI 使用相同矩阵。各平台 CI 从实际轻量产物读取构建信息，并验证已知位置、指定解释器和缺少环境的情况。Linux CI 在 Xvfb 中收集图形模块并验证程序启动。
4. 八个程序包通过后，发布任务核对标签、包内源码提交和 SHA-256，再按发布事件的 Release ID 上传缺失附件。轻量版的构建任务从实际产物读取版本并与文件摘要一并交给发布任务核对。十六个附件都通过远端摘要核对后，最后上传 `release-manifest.json`，标记整套附件齐备。
5. 从同一个 Release 下载 `release-manifest.json`、目标平台的程序包及其 `.sha256` 文件。分别计算程序包和 `.sha256` 文件本身的 SHA-256，按文件名逐项与发布清单的 `sha256` 条目比对。若附件或清单条目缺失，或任一摘要不一致，暂停使用并联系发布者核对。在实际采集设备完成下述人工验收后才投入使用。

上传中断可重跑本次失败的发布任务，继续使用该次构建产物。如果 GitHub 留下状态为 `starter` 的同名空占位附件，由发布者确认是零字节的失败占位后，移除该占位再重跑。[GitHub 附件上传状态](https://docs.github.com/en/rest/releases/assets#upload-a-release-asset)

若已上传的同名附件摘要不同，工作流会报错并保留已有附件。遇到内容冲突，或需要改动源码和工作流时，请用新版本标签发布。

自动生成的目标为：

| Runner | 目标平台 | 完整 Bundle 文件名末尾 | Local PsychoPy 轻量版文件名末尾 |
| --- | --- | --- | --- |
| `windows-2025` | Windows x64 | `windows-x64.zip` | `windows-x64-local-psychopy.exe` |
| `ubuntu-24.04` | Linux x64 | `linux-x64.tar.gz` | `linux-x64-local-psychopy.AppImage` |
| `macos-15` | macOS Apple Silicon | `macos-arm64.zip` | `macos-arm64-local-psychopy.dmg` |
| `macos-15-intel` | macOS Intel | `macos-x64.zip` | `macos-x64-local-psychopy.dmg` |

## Local PsychoPy 轻量版

**先选运行方式。** 轻量版不自带运行环境，也不要求安装 Studio。已具备兼容的本机环境，可以下载 `-local-psychopy`；没有环境或实验室电脑无法在线配置时，优先用完整 Bundle。轻量版由 `packaging/build_local_psychopy.py` 构建，构建记录和会话元数据均使用 `package_kind=local_psychopy`。历史 Release 的 `-studio` 附件和标签保持原样。

1. 先使用明确指定或上次验证成功的解释器。未曾指定或已记住的路径失效时，按固定顺序查找支持的本机位置：Windows 官方 PsychoPy Standalone、已初始化的 PsychoPy Studio 环境等。只装 Studio 但未初始化，不会被当成可用环境。
2. 轻量版需要与目标平台匹配的 64 位解释器。启动器核对包内代码、加载实际 PsychoPy 和 PyQt6 依赖，并尝试初始化 PTB 键盘后端。检查通过即可启动；若 Python 或 PsychoPy 版本组合不在该平台的自动测试范围内，登记页顶部会显示实际版本及兼容性提醒，不弹窗阻止使用。
3. 都失败时手选已安装环境的 `python.exe` 或 `bin/python`，也可从命令行用 `--python <完整解释器路径>` 指定。明确指定失败会说明原因，不悄悄切到别的环境。实验员窗口的「本机环境…」显示实际解释器和版本；如要改用其他解释器，关闭程序后用 `--choose-python` 启动轻量版。启动器不联网、安装、升级或改写所选环境。
4. Windows 双击 EXE；macOS 打开 DMG 并运行包内应用；Linux 为 AppImage 添加执行权限后运行，没有 FUSE 时可用 `--appimage-extract-and-run`。轻量版会在会话元数据记录实际 Python、PsychoPy 和 Psychtoolbox 版本，两类发行形式的实验代码一致。

### 自动测试覆盖范围

- **Windows x64**：[版本清单](../packaging/local-psychopy-windows.json)由 CI 和轻量包共用。CI 将同一份 EXE 交给 Python 3.10、3.11 分别搭配 PsychoPy 2026.2.4、2026.2.5 的四个 pip 环境，检查实际解释器报告、Qt 与 PTB 后端、离屏登记页、虚拟计时及合成项目备份恢复。
- **macOS 和 Linux**：只按对应平台打包时的 Python 与 PsychoPy 组合进行启动自检，不套用 Windows 矩阵。
- 以 Python 主次版本和 PsychoPy 完整版本比对；补丁版本不同也不会阻止启动。`--check-environment` 返回的 `in_ci_matrix` 仅表示是否纳入该平台测试范围，不表示当前设备已验收。清单缺失或无法读取按未确认处理。构建版本仍写入 `build_info`，采集时的实际版本看 `runtime_environment`。
- 可启动不代表可以正式采集。自动测试没有覆盖官方安装包或实体设备；请在每种实际部署组合上完成[发布验收](#发布验收边界)。同一采集批次应保持运行环境一致，完整 Bundle 的依赖仍按发布配置锁定。

### 用独立虚拟环境准备运行

例如在联网的 Windows x64 电脑上，用同架构的 Python 3.11 准备 venv（以下三项是本项目本机冒烟测试使用的版本）：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install "psychopy==2026.2.5" "PyQt6==6.12.1" "psychtoolbox==3.0.19.14"
```

将该解释器交给轻量启动器检查。所需系统库或可用的依赖轮子可能因平台而异。

若要给离线采集机准备环境，先在相同操作系统、架构与 Python 版本的联网机器上下载这些依赖及其传递依赖的预编译 wheel：

```powershell
py -3.11 -m pip download --only-binary=:all: --dest .\wheelhouse "psychopy==2026.2.5" "PyQt6==6.12.1" "psychtoolbox==3.0.19.14"
```

此命令不从源码编译。Windows x64 的 [Psychtoolbox 3.0.19.14 发布文件](https://pypi.org/project/psychtoolbox/3.0.19.14/#files)包含适用于 CPython 3.11 的 `cp37-abi3-win_amd64` wheel，可在该页核对 SHA-256。如果命令无法下载全部依赖的匹配 wheel，请使用完整 Bundle。

把 `wheelhouse` 整个目录复制到离线机，在包含该目录的位置重新创建 venv 并安装：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-index --find-links .\wheelhouse "psychopy==2026.2.5" "PyQt6==6.12.1" "psychtoolbox==3.0.19.14"
```

不要直接复制另一台电脑的 venv。如果缺少匹配的 wheel 或系统库，优先使用完整 Bundle。

参考：[PsychoPy 官方安装说明](https://psychopy.org/download)、[2026.2.5 上游发布说明](https://github.com/psychopy/psychopy/releases/tag/2026.2.5)。官方安装版实机组合需在采集机逐项验收；CI 的模拟目录不是官方安装实测。

Linux AppImage 随包提供 libfuse 3.15.0 的 LGPL 2.1 原文、版权声明、源码和对应的 AppImage 运行时构建材料。使用 `--appimage-extract` 可在解出的 `usr/share/doc/appimage-runtime/` 目录中查看。

## 源码适配

- `stroop_efficacy/runtime.py` 区分源码／Local PsychoPy 与 PyInstaller 运行，读取包内 `build-info.json`，并解析持久数据目录。
- `run.py --bundle-smoke-test` 读取嵌入的构建信息，计算当前可执行文件的 SHA-256 并测试数据目录能否写入。构建脚本把解压后实际运行的文件摘要与归档前的程序比较，同时核对源码版本记录和符号链接。
- `packaging/build_bundle.py` 强制要求 `--tag` 或 `--version`，拒绝生成无版本包；同时要求工作树来自干净、可识别的 Git 提交。使用 `--output-root` 时，可指定仓库之外或已被 Git 忽略的输出目录。
- 两种包共用 `packaging/release_common.py` 解析项目标签、命名附件并生成构建记录。`build-info.json` 的 `schema_version` 为 2，`package_kind` 是 `bundle` 或 `local_psychopy`，`release_version` 是发布版本；其余包含源码提交、入口与模块 SHA-256、Python／PsychoPy 版本、目标平台和构建时间。只有完整 Bundle 写入 PyInstaller 版本。
- `packaging/bundle-README.txt` 是包内的 `START-HERE.txt`，说明启动、数据位置和验收限制。

## 数据位置与升级

两种程序包都不把会话写入程序目录。「选择项目文件夹…」的建议位置为：

- Windows：`%LOCALAPPDATA%\EVC-Lab\StroopEfficacyLearning\data`
- macOS：`~/Library/Application Support/EVC-Lab/StroopEfficacyLearning/data`
- Linux：`${XDG_DATA_HOME:-~/.local/share}/EVC-Lab/stroop-efficacy-learning/data`

首次使用时在「采集设置」点「选择项目文件夹…」。选择空文件夹并应用以建立项目，选择已存在的项目文件夹以继续。文件夹选择器建议使用上述平台数据位置，源码版建议使用入口脚本旁的 `data/`。程序记住上次选择，批次由实验员在窗口内切换。登记页显示实际写入位置。项目登记库与批次归档的备份步骤见[实验员操作单](operator-guide.md)。

内部演练使用固定的本机应用数据目录。在 Windows 上为 `%LOCALAPPDATA%\EVC-Lab\StroopEfficacyLearning\rehearsal`，macOS 与 Linux 使用上述应用数据位置下的同级 `rehearsal/`。源码和两类发布包共用该位置。无需先创建采集项目，目录可从演练区打开。

统一部署或自动化测试可用 `STROOP_EFFICACY_DATA_DIR` 指定项目根目录，不要指向 `batches/` 下的批次目录。登记页显示环境变量指定的来源；批次仍在「采集设置」中选择。

**首次使用参与者登记。** 建议使用空的保存目录。普通文件（如 `desktop.ini`）和本版快跑记录可以留在原处。发现已有采集归档但登记表缺失、空白或格式有误时，程序暂停发号并提示核对备份。首次登记遇到非预期目录或散落的归档文件时，也会提示核对保存位置。

按研究团队的实验记录核对每批使用的任务版本。手动备份前，等正在进行的场次结束，关闭所有使用该目录的程序窗口。复制整个保存目录，包含 `.participant-registry/` 和归档内的隐藏文件。如使用文件系统快照，登记表和场次目录须在同一时间点取快照。

恢复前关闭使用该目录的程序，将同一份完整备份恢复到空目录。登记表含身份资料，备份位置和恢复位置都应限制为授权的采集人员可访问。参与者目录和内部演练目录带有本地归属标记，每份会话快照也记录该会话的归属校验值。已有场次的参与者目录缺少归属标记，或现有归属标记与登记表不符时，程序暂停该编号的场次启动，并在「查找场次」标为「归属待核对」。首次保存时会为该编号建立归属标记。单个会话校验失败时，程序提示核对该计划场次。恢复较早的备份后，继续发号前须核对备份之后已发放的编号，尤其是尚未产生场次的编号。

## 发布验收边界

预实验候选版按[内部预实验验收单](pretest-release-checklist.md)区分软件回归、采集机放行，以及预实验后锁定正式版。

启动自检不打开窗口，也不测量显示延迟或实体键盘时间戳。每个目标采集平台仍需：

1. 在未预装本机运行环境的采集机验证完整 Bundle 的启动、中文界面、全屏、字体、PTB 键盘和中文输入法。另在不装 Studio 的 Windows x64 上，分别用官方 PsychoPy Standalone 的 Python 3.10 和 3.11 安装包断网验证轻量版自动识别、中文界面、全屏翻帧、实体 PTB 键盘和一个合成场次的保存与回读；无可用环境时验证手选和完整 Bundle 回退。
2. 从同一提交分别运行 Local PsychoPy 轻量版与完整 Bundle，不选择项目即可打开内部演练，核对两种发布包能查到同一演练记录。在「内部演练」下走完三轮练习并用「任务检测」运行任务，核对确认页前 10 段短练习、A/B 分配、288 段正式调度、积分与来源反馈、两类探测、Esc 中断和导出。
3. 用同一个按钮新建和重新打开本地项目。新建两个自动编号的批次并登记合成参与者，重开后核对恢复的项目、批次、独立发号、实际保存路径和练习进度。用一个合成参与者完成三轮练习，从参与者采集区点「开始任务」。第一次在确认页按 Esc，核对短练习已保存。再次启动同一计划采集场次，确认生成新的会话编号，再按第 2 步的检查项走完任务。在「查找场次」中筛选内部演练和参与者采集，核对记录归属。在同一批次用两个窗口尝试启动同一编号的同一计划场次，核对第二个窗口收到占用提示。
4. 核对常驻登记、失败重试、场次保存状态和关闭。关闭并重开本版，在「登记参与者」按已有编号查找，确认能找回已保存的场次。通过「查看资料」核对合成登记，更正后核对编号和场次进度。
5. 完成 Issue #7 的完整预测试，并记录采集版锁定的提交、协议参数、设备与预处理口径。

macOS 完整 Bundle 和轻量 DMG 目前未签名和公证。Linux 包依赖目标机的图形桌面、OpenGL、音频及 Psychtoolbox 运行环境。若项目需要签名、公证、安装器或更多架构，应另行验收后再加入发布矩阵。
