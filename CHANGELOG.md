# 变更记录

## 未发布

- macOS 轻量包的构建自检遇到磁盘镜像暂时占用时会有限重试卸载；若程序自检也失败，保留两处错误信息。

## [0.1.0](https://github.com/EVC-Lab/stroop-efficacy-learning/releases/tag/v0.1.0) — 2026-12-21

用于小规模预实验的固定版本。正式采集版本在预实验后按 #7 确定。

- 若刺激恰在作答截止时或之后才显示，保留原始翻屏时间并标记为 `late_onset`，不计为截止未答，也不纳入正确率。作答窗、A/B 调度及计分规则不变。

## [0.1.0-rc.1](https://github.com/EVC-Lab/stroop-efficacy-learning/releases/tag/v0.1.0-rc.1) — 2026-12-19

用于学生预实验准备，不是正式采集版。先在计划使用的电脑上用新项目和合成资料演练；验收通过后，用同一版本开展小规模预实验。机房 Windows 电脑优先使用 Bundle；已安装兼容 PsychoPy 的电脑可选 Local PsychoPy。实机验收与定版见 [#7](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/7)。

- 「设备检查」在独立进程中运行。卡住时仍可操作主界面、取消或等超时；界面会显示最后到达的阶段。遇到明确的 OpenGL 错误时提示检查显卡驱动。
- 未测得稳定刷新率时，任务开场前会显示本次采用的估算值。按 Esc 可退出，重新测量后再开始。
- 主界面收紧并对齐常用按钮，突出「开始任务」。保存路径、项目路径和任务版本单行显示，过长时截断，悬停可看全文并可复制。窗口随可用空间调整，只有内容放不下时才需要纵向滚动。
- 登记时，出生日期的格式不符、日期不存在或晚于今天会分别提示。

## [0.1.0-beta.6](https://github.com/EVC-Lab/stroop-efficacy-learning/releases/tag/v0.1.0-beta.6)

内部演练版，不是 RC，不用于正式采集。请使用新的空项目与合成参与者，不要续采或恢复旧归档。

- 完整发行包统一称为 Bundle；构建清单和行为元数据用 `package_kind=bundle`，两种发行包都用 `release_version` 记录发布版本。构建清单升至 schema 2、行为导出升至 v8，旧归档不迁移或续采。本次不改下载文件名、行为 CSV 或实验协议。

- 新发布改用项目标签 `vX.Y.Z`（预发布如 `vX.Y.Z-rc.N`），完整 Bundle 和 Local PsychoPy 共用标签、通过附件名区分。既有标签和下载链接不变。

## [0.1.0-beta.5](https://github.com/EVC-Lab/stroop-efficacy-learning/releases/tag/standalone-v0.1.0-beta.5) — 2026-12-15

内部演练版，不是 RC，不用于正式采集。

- Local PsychoPy 轻量版不再因 Python 或 PsychoPy 版本号不同而拒绝启动。架构、依赖和 PTB 键盘后端仍须通过检查；未纳入本平台 CI 的组合只显示兼容性提醒。
- Windows CI 用同一份轻量版 EXE 测试 Python 3.10 / 3.11 与 PsychoPy 2026.2.4 / 2026.2.5 的四种组合。官方 Standalone 安装包上的离线启动、全屏翻帧和实体键盘仍待采集机验收。
- 修复 Python 3.10 下「备份项目到…」无法计算文件校验值的问题。完整 Bundle 的依赖和 v7 导出格式不变。 [PR #62](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/62)

## [0.1.0-beta.4](https://github.com/EVC-Lab/stroop-efficacy-learning/releases/tag/standalone-v0.1.0-beta.4) — 2026-12-14

内部演练版。

- 轻量版改名为 Local PsychoPy，附件后缀为 `-local-psychopy`，构建信息和会话元数据中的 `package_kind` 均为 `local_psychopy`。它复用本机兼容的 PsychoPy 环境，不要求安装 Studio；未找到环境时可手选解释器或使用完整独立版。

- 实验员窗口新增「备份项目到…」，由主试选择受控位置。完整备份包含登记库、批次配置和采集进度，回读校验后可用同一版本换机续采。

- 导出版本升至 v7：统一 `meta.json`、行为 CSV 和跨批编号对照的英文字段与固定代码，JSON 缺值统一为 `null`，补全[中英数据字典](docs/behavior-data-dictionary.md)。原始色词、计时、计分和施测流程不变；从空项目开始使用，不续采旧版归档。

- 发布前核对完整包与轻量版的目标平台，防止同名架构或不同平台附件混用。
- 结束后暂时无法读取归档时，仍显示会话编号和保存位置，方便实验员稍后核验。
- 「查找场次」只读取当前选择的模式；已载入批次的正式历史查询不再探测写权限，无须启动采集；载入采集项目和开场仍要求保存位置可写。查询失败会清空旧结果，避免误打开上一场。开场仍单独核对练习进度。

## [0.1.0-beta.3](https://github.com/EVC-Lab/stroop-efficacy-learning/releases/tag/standalone-v0.1.0-beta.3) — 2026-12-08

内部验证版，便于分别核验 A、B 两条计分来源序列。

- 新建内部演练时可以选择 A 或 B 序列。同一场演练的练习、任务和重跑沿用该序列。 [现场验收 #7](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/7)

## [0.1.0-beta.2](https://github.com/EVC-Lab/stroop-efficacy-learning/releases/tag/standalone-v0.1.0-beta.2) — 2026-12-08

内部验证版。

- 参与者指导语集中到一份 Markdown 文件，练习、正式任务和滑块预览从中读取文案。启动场次前检查章节、占位符和图例行数，并记录本场读取的文案摘要。发布包随附同一份指导语。 [指导语](stroop_efficacy/instructions.md)
- 按键练习增至 12 题，字色练习使用 16 道平衡题。连续作答练习增至六段，每种窗长各体验按表现计分和随机计分一次。第 2、5 段反馈后分别练效能和获分频率滑块，完成六段作答和两道滑块题后才记为完成。 [Issue #50](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/50)
- 第三轮「连续作答」加入两页可前后切换的指导语。两类滑块与正式任务共用题干、端点和作答操作。 [PR #46](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/46)
- 奖赏探测询问当前获得积分的频率，端点为「从不获得积分」和「每段都获得积分」。 [Issue #45](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/45)
- 实验员窗口按屏幕可用区域布局，长路径可换行。开发快跑写入独立的系统临时目录，可直接启动。 [PR #46](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/46)
- 随机段按当前作答窗长换算历史作答速率，预计答对题数四舍五入后每题计 10 分。正式任务确认前新增 10 段无计分短练习，准备页说明这轮不计分并请参与者认真、尽量又快又准地作答，段间以注视点衔接。正式任务确认页标明准备环节已结束，并分段呈现作答、计分和滑块说明。练习记录用于建立个人开局池。短练习在同一会话中记为 `phase=calibration`。 [Issue #47](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/47)
- 三张行为 CSV 使用英文表头，场次摘要、练习进度回读和快照校验同步更新。 [PR #49](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/49)
- 导出格式 v6 记录任务前短练习阶段及滚动池的每秒平均正确数。短练习数据与任务确认状态在首次存档时一并发布。 [PR #52](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/52) · [中英数据字典](docs/behavior-data-dictionary.md)

## [0.1.0-beta.1](https://github.com/EVC-Lab/stroop-efficacy-learning/releases/tag/standalone-v0.1.0-beta.1) — 2026-12-04

内部演练版，基于提交 `64f9260`。

- 新增独立的「内部演练」入口，无需登记参与者即可走完三轮练习和 288 个区段。参与者采集与内部演练分别归档。 [PR #39](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/39)
- 在界面中设置项目文件夹并创建采集批次。项目共用参与者登记库，各批独立分配编号、记录进度和归档。预实验与正式采集共用参与者入口。 [PR #32](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/32) · [PR #41](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/41)
- 三轮练习独立启动、保存和补练。程序按存档管理练习与正式任务进度，登记页显示最近一场的练习表现或任务积分。 [PR #29](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/29) · [PR #32](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/32)
- 区段反馈用键帽和骰子标记计分来源。正式任务的两类滑块使用随机起点，导出格式 v4 分别记录起点和确认值。 [PR #27](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/27) · [PR #43](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/43)
- CI 生成测试覆盖率报告并上传至 Codecov，增加了登记、采集、归档和打包回归。 [PR #37](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/37) · [PR #38](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/38)

## [0.1.0-alpha.1](https://github.com/EVC-Lab/stroop-efficacy-learning/releases/tag/standalone-v0.1.0-alpha.1) — 2026-11-29

部署试用版，基于提交 `fec078f`。

- 统一为一个 PsychoPy Studio 入口。沿用研究一的四色 Stroop 刺激和按键映射，结合研究二的 288 个连续作答区段、区段积分和两类探测。以公开日志核对窗长及计分来源序列，并以实际翻屏和 PTB 按键时间戳记录反应时。 [统一任务 #3](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/3) · [计时 #4](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/4) · [调度 #5](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/5)
- 新增常驻实验员窗口、设备检查、场次查询和结果核对，支持中断保存与快照恢复。修复启动页的中文字体显示，并在 Windows 任务窗口隔离输入法。 [PR #15](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/15) · [PR #19](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/19) · [PR #23](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/23)
- 首次提供 Windows x64、Linux x64、macOS Intel 和 Apple Silicon 的完整 Bundle 与 Studio 轻量版。Studio 轻量版自动检测本机环境，也可手动选择解释器。发布附 SHA-256 文件和附件清单。 [PR #24](https://github.com/EVC-Lab/stroop-efficacy-learning/pull/24) · [当时的下载与校验说明](https://github.com/EVC-Lab/stroop-efficacy-learning/blob/standalone-v0.1.0-alpha.1/docs/standalone-release.md)
