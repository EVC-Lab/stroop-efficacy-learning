# 色词 Stroop 表现效能学习任务

[![Stroop CI](https://github.com/EVC-Lab/stroop-efficacy-learning/actions/workflows/ci.yml/badge.svg?branch=main&event=push)](https://github.com/EVC-Lab/stroop-efficacy-learning/actions/workflows/ci.yml)
[![Codecov 覆盖率](https://codecov.io/gh/EVC-Lab/stroop-efficacy-learning/branch/main/graph/badge.svg)](https://app.codecov.io/gh/EVC-Lab/stroop-efficacy-learning)
[![独立版下载](https://img.shields.io/github/v/release/EVC-Lab/stroop-efficacy-learning?include_prereleases)](https://github.com/EVC-Lab/stroop-efficacy-learning/releases)
[![PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue)](LICENSE)

本项目用研究一的四色 Stroop 刺激和按键映射，结合研究二的定长连续作答区段、区段积分与效能反馈。方法来源见 [Grahek 等（2023），Study 2 — Experimental design](https://doi.org/10.1093/cercor/bhac215)。

## 在 PsychoPy Studio 运行

已初始化 PsychoPy Studio 2026.2.5 的电脑可从 Releases 下载对应平台的单文件轻量版。Windows 用 EXE，macOS 用 DMG，Linux 用 AppImage。启动器会检查默认环境，也可以手动选择环境里的 Python 解释器。没有可用 Studio 环境的电脑可下载对应平台的完整 Bundle。详见[独立版与轻量版发布说明](docs/standalone-release.md)。

在 PsychoPy Studio 打开 **Coder**，打开仓库根目录的 [run.py](run.py)，点击 **Run**。保留脚本旁的 `stroop_efficacy/` 和 `ui/` 目录。确认「本批保存目录」，再在「登记参与者」中登记新人或查找已有编号。核对序列和保存位置后启动。任务中可按 Esc 中断并保存已有记录。场次结束或启动出错后回到同一登记窗口，可以从这里重试或开始下一场。关闭登记窗口即结束本次运行。

- **首次登记**在「登记参与者」填写姓名、性别和出生日期。核对已有登记后确认发号。每个批次独立使用 `S001`、`S002` 等编号。补练、续接和复测用原编号。还未开始练习的编号也可从登记窗口查回。
- **查看与更正资料**使用已选编号旁的「查看资料」。主界面上的编号可复制。更正姓名、性别或出生日期后，继续使用原编号。
- **参与者采集**供招募预实验和正式采集共用。选定参与者后，程序自动确定初次采集或续接未完成的场次。在「练习」中依次完成「按键」「字色」「连续作答」。正式任务开始前，三轮均可补练。第三轮每次有四个区段。三轮在同一计划场次均至少完成一次并保存后，点「开始任务」直接进入确认页，参与者按空格开始 288 个正式区段。
- **内部演练**默认收起。展开后点「新建演练」，无需登记身份或输入编号。通过「练习检测」逐轮练习，再用「任务检测」完成同一套 288 段流程。重开程序可以选择已有演练继续。演练归档在 `rehearsal/`，可在「查找场次」筛选。
- 登记页中的**开发与验证**默认折叠。展开后可直接点击「启动快跑」。每次快跑用自动生成的 `QA-` 测试编号归档，确认窗口显示测试编号和保存位置。序列分配沿用登记页的设置，自动模式根据测试编号选择 A/B。快跑以窗口模式运行 12 个区段，单段作答窗口为 1 秒。
- **预实验和正式采集按批次分开保存。** 启动前用 `STROOP_EFFICACY_DATA_DIR` 指定各自的数据目录，例如 `pilot-01` 和 `formal-01`。确认任务版本、设备和批次名称。根据预实验结果定稿，计划做预注册时在正式招募前完成。[数据目录设置](docs/standalone-release.md) · [预实验验收 #7](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/7)

参与者采集从本批存档读回编号与计划场次的进度。每轮练习单独存档。首次完成前若中途退出，「练习」菜单会提示再次选择该轮时从头开始。已完成后的补练即使中断，也保留该轮的完成进度。若在正式任务确认页退出，重开同一场次会回到确认页。该处理待[预实验 #7](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/7)定稿。已完成的场次可通过「查找场次」核对。登记页按带计划场次号的存档计算进度。同一编号有多个待处理场次时，登记页会提示核对并选择要继续的一场。本批次内该参与者的场次均完成后，可以通过「安排复测」确认开始下一场。程序分配新场次号，并从练习 1 开始。参与者确认开始任务后，同一计划场次的重跑须使用原来的 A/B 序列。若两份快照均无法校验，登记页会暂停受影响的场次，并提示通过「查找场次」核对存档。正式任务只读到上一份快照且完成状态不明时，也会暂停场次。第三轮练习如果只能读到上一份未完成的快照，可以重做「连续作答」，从首段开始另存一场练习。正式任务仍需一份已校验的第三轮完成记录才可启动。

参与者编码支持 1–32 位字母、数字、连字符和下划线，以字母或数字开头，保存时统一使用大写。身份资料保存在保存目录的 `.participant-registry/` 内，场次数据通过实验编号识别参与者。首次登记使用没有既有采集归档的保存目录。备份前结束当前场次并关闭采集窗口，恢复同一份完整备份。登记表与场次归属校验失败时，程序会提示核对备份。POSIX 系统要求登记表和目录仅供当前采集账户访问。Windows 使用保存位置继承的权限，采集应使用仅授权人员可访问的本地账户和目录。登记页的**设备检查**在正式全屏显示上检查中文样字和 D、F、J、K 响应。**查找场次**可按编码、模式、开始日期和保存状态筛选，查看会话编号、版本与结束时间。最近一场显示实验状态、保存校验与目录入口。

练习结束后可在**最近一场**查看答对题数、正确率、错答数、超时未答数和正确反应时中位数，据此决定是否再练习。正确率计入超时未答，排除退出时被截断的试次。任务结束后另显示完整区段数和总积分。积分来自任务阶段已结算的表现计分及随机计分区段。场次中断或使用上一份快照时，积分标为「已保存积分」。

## 程序结构

[`run.py`](run.py) 负责启动、初始化键盘和场次收尾。[`experiment.py`](stroop_efficacy/experiment.py) 负责被试界面、作答、计分和区段流程。顶层的 [`ui/operator.py`](ui/operator.py) 提供实验员登记与保存结果，[`ui/session_browser.py`](ui/session_browser.py) 提供本地场次查询。

[`design.py`](stroop_efficacy/design.py) 管理实验参数、窗长与效能调度和历史积分抽样。[`timing.py`](stroop_efficacy/timing.py) 管理 PTB 按键和截止判定。[`archive.py`](stroop_efficacy/archive.py) 管理编码和归档查询。[`registration.py`](stroop_efficacy/registration.py) 管理本地登记和发号。[`session_data.py`](stroop_efficacy/session_data.py) 保存会话文件和代码摘要。

## 作答流程

判断字色，忽略字义。红、绿、蓝、黄分别按 **D、F、J、K**。例如，用绿色写的“红”应按 F。

1. 先练颜色与按键，再练色词冲突，最后练在一个区段内连续作答。第三段练习先介绍空白键帽和骰子的对应关系，再交替体验按表现计分和随机计分。随机练习从先前表现练习的积分抽取，练习独立记录，正式任务从自身的初始积分池和零累计分开始。
2. 正式任务每段先呈现注视点，再提供 2、3 或 4 秒作答窗口。作答后可接着做下一题。正式试次包含一致与不一致两类。
3. 每段结束显示一次积分与来源。表现决定的区段每答对一题加 10 分，随机区段从最近十次表现区段积分的滚动窗口中抽取。相邻的滑块问题之间有 2–4 个不带探测题的区段，效能与积分问题交替出现。

## 与 Grahek 研究二的对照

- 本项目沿用论文的 288 个区段、2/3/4 秒作答窗、1/1.5/2 秒注视点、1.5 秒反馈、每次正确作答 10 分和最近 10 个表现区段的积分匹配。刺激采用研究一的四色色词。区段反馈显示本段积分和一个图标，空白键帽表示按表现计分，单颗骰子表示随机计分。图标参照研究一，研究二的具体呈现形式尚无公开记录。[呈现方案与核对记录](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/25) 研究二将积分与奖金挂钩，本项目的积分兑现规则在采集方案中确定。正文见 [Study 2 — Experimental design](https://doi.org/10.1093/cercor/bhac215)。
- 84 个完整会话的窗长顺序一致。正式流程按 `2、2、3、3、4、4` 秒循环，组成 8 个组块，每组 36 段。本项目在组块之间安排休息。正式色词仍按 0.5 概率独立抽取一致性，记录实际配比供核查。[作者公开日志](https://github.com/igrahek/LFXC_EEG_2022/tree/eaebcb7a348109f20606a87f2210d3bb59bc7bf7/Data/Experiment2)
- 正式任务重放日志中的两条逐段互补的计分来源序列。序列 A 首段为随机计分，288 段中有 141 个表现区段。序列 B 首段按表现计分，有 147 个表现区段。自动分配时，编号最后一个数字为奇数或没有数字用 A，偶数用 B。旧登记界面的「正向」「反向」分别对应 A 和 B。序列与答题速度、出题和积分抽样无关。作者逐段概率尚不可得，区段表的「效能概率」留空。[核对记录](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/5)
- 正式任务开跑前打乱 3、4、5 段的探测间距，各 24 次。从区段 0 起算间距，最后一次探测在第 288 段。题型随机起始，随后交替，各 36 次。所用随机数流由编号和组别固定。这个生成规则重现公开日志的配额与间隔，具体位置由本程序生成。[作者公开日志](https://github.com/igrahek/LFXC_EEG_2022/tree/eaebcb7a348109f20606a87f2210d3bb59bc7bf7/Data/Experiment2)
- 正式积分池起始值按从旧到新排列为 `20, 30, 10, 20, 30, 20, 30, 10, 20, 30`。取公开日志中随机先行组 46 个完整会话的首段得分，以最近秩法取第 5、15、…、95 百分位并交错排列。均值为 22 分。这是本项目用于预测试的初始池。它会随表现区段结算逐步替换，满十次后只含该参与者最近十个表现区段的积分。随机区段用独立随机数流从池内抽取，整段作答完成后按反馈是否结算记录积分。分窗长的积分匹配留到色词版[预测试](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/7)核对。
- 当前开发版以作者分析脚本的 250 ms 作为区段内题间空屏基线。剩余可呈现时间不足 350 ms 时停止出新题，已经显示的末题可以作答到区段截止。350 ms 是本项目的末题规则，采集版在预测试后锁定。[作者分析脚本](https://github.com/igrahek/LFXC_EEG_2022/blob/eaebcb7a348109f20606a87f2210d3bb59bc7bf7/Analyses/Experiment2/Stats/brms/Experiment2_brms_models.R#L37)

## 计时核对

区段从首个目标翻屏开始计时。按键有效时段从本题翻屏起，到固定区段截止时刻前。反应时由 PsychoPy Studio 的 Psychtoolbox 按键时间戳减去目标翻屏时间得到。反馈在截止后翻屏，以实际反馈翻屏为起点计时约 1.5 秒。键盘交互统一使用 PTB，在注视、作答、题间空屏、等待反馈或反馈显示时按 Esc，均会保存当前区段和中断时刻。中断时还未答完的题保留呈现时间并标为「试次中断」，正确字段留空。积分在反馈翻屏时结算。Esc 按下时刻早于反馈翻屏时，区段标为「反馈前」并留空得分，实际发生的翻屏与显示时长仍会记录。刷新率未测得或明显异常时，记录所采用的备用帧长，实测刷新率字段留空。

在 PsychoPy Studio 的 Python 环境下，从仓库根目录运行：

```powershell
python tests/check_timing.py --studio
```

脚本在 2、3、4 秒区段验证正常作答、截止前、截止时、截止后和未答。它还覆盖说明页、探测按键以及区段内五个阶段的中断保存、反馈翻屏边界和落盘失败后的文件保留。真实窗口测试使用模拟按键，以软件时间戳核对计时。可加 `--fullscreen` 复测正式全屏。可用 `--isi 0.15` 对照旧版的题间空屏。

去掉 `--studio` 可运行虚拟时钟检查。它会对 A、B 序列各用两种合成作答速度执行第三段连续作答练习及完整的 288 段正式流程，核对预定序列、探测题、练习与正式积分池、历史积分抽样和累计分。

在采集设备上可运行以下命令，按屏幕提示各轻按一次 D 和 J，核对当前设备的原生 PTB 队列是否能收到首键和已松开的短按，并确认同一次按压只记一次。

```powershell
python tests/check_timing.py --ptb-keyboard --fullscreen
```

## 输出与版本

每次运行在归档目录的 `<模式>/<参与者编码>/<会话编号>/` 写出 `trials.csv`、`intervals.csv`、`probes.csv` 和 `meta.json`。同级目录 `quick/`、`rehearsal/`、`formal/` 分别保存快跑、内部演练和参与者采集数据。同一编码重跑有新的会话编号。单题 RT 以秒保存，并区分有效作答、截止未答与中断。元数据记录模式、时间、状态、调度、代码和参数版本、各表行数及 SHA-256。若当前文件校验失败，查找场次会标出是否有可恢复的上一份快照。

[行为数据导出与分析说明](docs/behavior-analysis.md)包含字段、合表键、反馈前模型预期和 DDM 筛选。真实被试数据保存在采集端。`data/` 已由 Git 忽略。

## 独立版发布

源码支持 PyInstaller 独立运行。PR、`main` 推送和手动 CI 会在 Windows、Linux、macOS Intel 与 Apple Silicon runner 上构建并运行启动自检；发布标签采用 `standalone-vX.Y.Z` 或 `standalone-vX.Y.Z-rc.N` 时，各平台构建与解压自检均通过后才上传程序包和 SHA-256 校验文件。独立版会话默认写入各操作系统的用户数据目录，升级程序不会覆盖既有场次，登记页显示实际保存位置。版本发布、包名、数据目录和设备验收边界见[独立版发布机制](docs/standalone-release.md)。

可在 PsychoPy Studio 的 Python 环境运行 `python tests/check_operator.py --studio-ui`，使用合成数据复测登记、查询和重跑确认。

迁入的研究一色词版本可从 [`v1.2`](https://gitee.com/evclab/stroop-efficacy-learning/tree/v1.2) 查阅。研究二水果版和原说明见 [`exp2-v1.0`](https://gitee.com/evclab/stroop-efficacy-learning/tree/exp2-v1.0)。

## 许可

本仓库用于运行任务的软件源代码及由其构建的可执行程序采用 [PolyForm Noncommercial License 1.0.0](LICENSE)。该许可允许非商业目的的使用、修改和再分发；同时明确允许慈善组织、教育机构、公共研究机构、公共安全或卫生组织、环境保护组织及政府机构使用，不因资金来源或资金义务而受限。除许可明确列出的组织用途外，其他商业用途未获该许可授权。许可范围仅限软件源代码及由其构建的可执行程序；说明文档、研究材料、图片等非软件内容不在本许可范围内。完整条款见 [LICENSE](LICENSE)。由于该许可限制商业用途，它不属于 OSI 定义的开源许可。
