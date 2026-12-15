# 色词 Stroop 表现效能学习任务

[![Stroop CI](https://github.com/EVC-Lab/stroop-efficacy-learning/actions/workflows/ci.yml/badge.svg?branch=main&event=push)](https://github.com/EVC-Lab/stroop-efficacy-learning/actions/workflows/ci.yml)
[![Codecov 覆盖率](https://codecov.io/gh/EVC-Lab/stroop-efficacy-learning/branch/main/graph/badge.svg)](https://app.codecov.io/gh/EVC-Lab/stroop-efficacy-learning)
[![程序包下载](https://img.shields.io/github/v/release/EVC-Lab/stroop-efficacy-learning?include_prereleases)](https://github.com/EVC-Lab/stroop-efficacy-learning/releases)
[![PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue)](LICENSE)

**同样得到 30 分，能说明刚才答对了 3 题吗？** 按表现计分时可以，随机计分时就不能。

这套中文 PsychoPy 任务用色词 Stroop 研究**表现效能**：人们如何根据反馈判断自己的表现对得分有多大影响？这种判断能否预测下一段的作答速度和准确率？

> **当前版本仅供内部演练，不用于正式采集。** 测试登记请用虚构身份和新建的空项目。当前导出格式为 v8，旧版归档不能迁移、恢复或续采。正式采集前须完成[设备和预实验验收](docs/pretest-release-checklist.md)。

[下载程序](https://github.com/EVC-Lab/stroop-efficacy-learning/releases) · [实验员操作单](docs/operator-guide.md) · [任务设计](#任务设计) · [行为数据分析](docs/behavior-analysis.md) · [版本记录](CHANGELOG.md)

## 下载与启动

在 [Releases](https://github.com/EVC-Lab/stroop-efficacy-learning/releases) 中打开目标版本，展开 **Assets**，按操作系统和处理器选择一个包。两种包的任务相同。

| 电脑上的环境 | 选哪个包 | Windows x64 怎么打开 |
| --- | --- | --- |
| 没装 PsychoPy、不确定版本或需要离线部署 | **完整 Bundle**，自带运行环境 | 下载以 `windows-x64.zip` 结尾的包，完整解压后运行文件夹中的 `StroopEfficacyLearning.exe` |
| 已装好 PsychoPy，希望复用本机环境 | **Local PsychoPy 轻量版** | 双击以 `windows-x64-local-psychopy.exe` 结尾的文件 |

macOS 和 Linux 的包名见[发布说明](docs/package-release.md#发布步骤)，启动方法见[完整 Bundle](packaging/bundle-README.txt)和[轻量版](docs/package-release.md#local-psychopy-轻量版)。使用前按发布说明核对 `release-manifest.json` 和 SHA-256。清单尚未上传时，发布附件还不齐。

轻量版会查找本机环境，找不到时可手动选择 Python 解释器。无需另装 Studio，程序也不会联网安装依赖。超出[自动测试范围](docs/package-release.md#自动测试覆盖范围)的版本组合只会触发提醒；架构、依赖和 PTB 键盘后端仍须通过检查。

## 第一次在机房运行

**只想试跑任务？无需建项目，也不用登记身份。**

1. 点「设备检查」。在全屏下确认中文清晰，逐个按 **D、F、J、K**，收到全部按键后按空格确认。
2. 展开「内部演练」，点「新建演练」，选择 A 或 B。程序自动分配演练编号。
3. 点「练习检测」，依次完成「按键」「字色」「连续作答」。随后点「任务检测」，做完 10 段短练习，在确认页按空格开始正式任务。
4. 想检查中断保存，可在任务中按 Esc。回到登记页，查看「最近一场」的保存状态；重开程序后，用「查找场次」按编号核对记录。

测试登记或换机请用参与者采集流程。三种入口的记录分开保存：

| 想检查什么 | 入口 | 记录保存在哪里 |
| --- | --- | --- |
| 完整的练习、反馈和 288 段任务 | 内部演练 | 当前账户的应用数据目录，可点「打开演练目录」 |
| 登记发号、批次、复测和换机续采 | 参与者采集 | 所选项目的当前批次 |
| 只快速检查程序能否走通 | 开发与验证 → 启动快跑 | 系统临时目录，自动生成 以 `QA-` 开头的编号 |

快跑只有 12 个测试区段，每段作答 1 秒，使用窗口模式。它不能替代全屏演练或参与者采集验收。

### 测试登记、备份与换机

每个批次从 `S001` 独立发号。项目登记库包含身份资料，公共机房测试不要录入真实信息。

1. **建项目。** 在「采集设置」点「选择项目文件夹…」，选择仅授权人员可访问的本地空目录，点「新建批次」再点「应用」。
2. **登记。** 点「登记参与者」，用虚构资料登记。核对当前批次、编号、序列、任务版本和保存位置。点「练习」完成并保存三轮练习，再点「开始任务」。
3. **检查续采。** 在短练习后的确认页按 Esc，重开程序并查回原编号。再次点「开始任务」，应生成新会话并重新做 10 段短练习。如果在进入正式任务后中断，重跑同一计划场次须沿用原 A/B 序列。
4. **备份。** 结束场次，确认其他窗口已停止写入，点「备份项目到…」。备份会包含登记库。只备份到受限位置；若用 U 盘，须用实验室批准的加密盘，Windows 下使用 NTFS。程序会回读核验，但不检查磁盘是否加密。核验成功后再安全弹出 U 盘。
5. **换机。** 把备份内的 `project` 文件夹复制到另一台电脑受限的本地目录，用同一版本在「采集设置」中选中它。核对原编号、A/B 序列和练习进度。不要直接在 U 盘上续采，也不要使用标有 `.incomplete` 的备份。

<details>
<summary>补练、复测与存档异常怎么处理？</summary>

- **补练**：每轮练习单独存档。未完成的练习从该轮开头重做。已完成的练习即使在补练时中断，也保留原完成进度。第三轮要完成全部 6 段并确认两道滑块题。
- **看表现**：「最近一场」显示正确率、错答数、超时未答数和正确反应时中位数。正确率计入超时未答，排除退出时被截断的试次。任务中断或读取上一份快照时，「已保存积分」仅反映已保存的结算结果。
- **复测**：更正资料、补练和复测都用本批原编号。资料有误点「查看资料」。有多个待处理场次时先核对要继续的场次；本批该编号的场次全部完成后，点「安排复测」，新场次从第一轮练习开始。
- **存档异常**：暂停受影响的场次，在「查找场次」核对会话编号、保存状态和上一份快照，保留原档。若只能读到上一份快照且无法确认正式任务已完成，程序会暂停该场次。详见[存档校验与恢复](docs/behavior-analysis.md#会话文件)。

</details>

## 任务设计

参与者判断**字的颜色**，忽略字义。红、绿、蓝、黄分别按 **D、F、J、K**。例如，绿色的「红」应按 **F**。

正式任务分 **8 个组块，每组 36 段**，组块之间可以休息。一个区段可以答多道题：

| 注视 | 连续作答 | 积分与来源反馈 | 部分区段追加滑块题 |
| --- | --- | --- | --- |
| 1、1.5 或 2 秒 | 2、3 或 4 秒 | 约 1.5 秒 | 判断表现效能或获分频率 |

两种反馈都可以显示 **+30 分**，得分下方的图标告诉参与者这次积分从哪里来：

| 按表现计分 · 键帽 | 随机计分 · 骰子 |
| :---: | :---: |
| ![键帽反馈示例：按表现计分，获得 30 分](docs/feedback-examples/performance.png) | ![骰子反馈示例：随机计分，获得 30 分](docs/feedback-examples/random.png) |
| 本段每答对 1 题得 10 分 | 按历史作答速率抽取，与本段作答无关 |

两类[滑块题](stroop_efficacy/instructions.md)交替出现，各 36 次：

- **表现效能**：你觉得目前的得分在多大程度上取决于你的作答表现？
- **获分频率**：你觉得自己目前获得积分的频率有多高？

本项目改编自 [Grahek 等（2023）](https://doi.org/10.1093/cercor/bhac215)的研究。我们保留了[研究二的定长区段与反馈设计](https://escholarship.org/content/qt2674k6c9/qt2674k6c9.pdf#page=7)，把原来的水果图词干扰任务换成中文色词 Stroop，沿用研究一的四色按键映射。

<details>
<summary>方法对照：哪些来自公开日志，哪些是本项目的选择？</summary>

### 窗长、来源和探测

根据[作者公开日志](https://github.com/igrahek/LFXC_EEG_2022/tree/eaebcb7a348109f20606a87f2210d3bb59bc7bf7/Data/Experiment2)中 84 场完整记录，程序重放相同的窗长顺序（2、2、3、3、4、4 秒循环）和两条逐段互补的计分来源序列。每种窗长各 96 段。正式试次以 0.5 的概率独立抽取一致或不一致条件，实际配比随场次而异。

| 序列 | 首段计分 | 288 段中的表现段 | 自动分配时看编号最后一个数字 |
| --- | --- | ---: | --- |
| A | 随机 | 141 | 奇数或编号中无数字 |
| B | 按表现 | 147 | 偶数 |

作答速度、出题和积分抽样都不会改变预定来源。论文补充图 S2A 展示了效能概率的变化，但逐段概率值尚未核实，因此 `efficacy_probability` 留空。见[调度核对记录 #5](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/5)。

正式任务从区段 0 起算探测位置，间距 3、4、5 各 24 次，打乱后累加，最后一次在第 288 段。相邻两题之间有 2–4 个不带探测的区段。起始题型随机，之后交替。编号与组别决定探测表，程序重现的是间距和配额，不逐场复制原始位置。

日志中两类滑块的起点都覆盖 0–100 的全部整数。本项目用会话编号初始化独立随机数流，每题等概率抽取一个整数起点。作者的起点生成规则和研究二的反馈图标尚未确认。键帽和骰子参照[研究一的反馈设计](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/25)。原研究二将积分与奖金挂钩，本项目的兑现规则由采集方案确定。

### 练习和随机积分

- 前两轮分别练 12 道按键题和 16 道字色题。第三轮按 2、2、3、4、4、3 秒连续作答，交替体验两种计分，在第 2、5 段反馈后练习滑块。第三轮的积分池独立于正式任务。
- 正式确认前的 10 段短练习不显示积分，不计入总分。2、3、4 秒分别出现 3、4、3 次，纯作答共 30 秒。每段的每秒正确题数构成个人初始池。这个开局方案是本项目的适配，原研究的开局池来源尚待确认。
- 每个已结算的表现段用本段速率替换池中最早的一项。满 10 个表现段后，池中只保留最近 10 个表现段。随机段从池中等概率抽一项，乘以当前窗长，四舍五入到整数题数（半题进一）再乘以 10。比如抽到 2 秒答对 3 题的记录，换算到 3 秒为 4.5 题，按 5 题给 50 分。

[积分复核 #47](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/47) 显示，公开日志中已有完整表现历史的 11,032 个随机段，其得分均落在上述算法可产生的候选值中。这支持该换算规则，但不能据此确定作者的抽样代码或种子。

### 计时与中断

作答窗从首题实际翻屏开始。程序只接受本题翻屏起至区段截止前的按键，反应时为 Psychtoolbox（PTB）按下时间戳减去本题翻屏时间。当前[题间空屏基线](https://github.com/igrahek/LFXC_EEG_2022/blob/eaebcb7a348109f20606a87f2210d3bb59bc7bf7/Analyses/Experiment2/Stats/brms/Experiment2_brms_models.R#L37)为 250 ms。计入空屏并预留一帧后，预计还能作答超过 350 ms 才出下一题；已显示的题仍可答到区段截止。350 ms 是本项目待预实验核对的阈值。

反馈从实际翻屏起计时，积分在此时结算。若 Esc 的按下时间早于反馈翻屏，该段得分留空，保留实际呈现记录。被中断的试次保留呈现时间，正确性留空。没有有效实测刷新率时，`refresh_hz` 为 `null`，`frame_period_s` 记录实际采用的备用帧长。

</details>

## 数据与分析

参与者采集和内部演练的每轮练习都单独保存。跑完一场完整任务后，点「最近一场」中的「打开场次目录」。核对 `intervals.csv`：短练习（`phase=calibration`）占 10 行，正式区段（`phase=main`）占 288 行。

| 会话文件 | 记录内容 |
| --- | --- |
| `trials.csv` | 每道题的刺激、按键、反应时（秒）及作答、超时或中断状态 |
| `intervals.csv` | 各段窗长、计分来源和实际积分。未结算留空，已结算的 0 分保留 |
| `probes.csv` | 每次已确认的滑块答案和起点。第三轮练习的 2 题和正式任务的 72 题分属不同会话 |
| `meta.json` | 会话编号、状态、调度、程序版本及校验信息；参与者采集另记批次 ID |

**先按批次筛选，再合表。** 预实验和正式采集都用 `run_mode=formal`，应分批登记。编号可以在不同批次重复，同一人的每次重跑也有新的 `session_id`。用 `batch_id + participant_code` 识别批内参与者，用 `session_id + phase + interval_index` 把试次与探测关联到相应区段。前两轮练习不分区段。

**区分主观报告和实际积分。** 滑块 `probe_type=reward` 记录参与者判断的**获分频率**，奖赏学习模型使用每段实际结算的**积分量**（`interval_points`）。分析当段表现时用该段反馈前的预期。详见[行为数据导出与分析](docs/behavior-analysis.md)和[中英数据字典](docs/behavior-data-dictionary.md)。

v8 的字段名和固定代码使用英文，中文刺激原样保留。JSON 缺值用 `null`，不适用的可选字段可省略；CSV 缺值留空。身份资料保存在项目的 `.participant-registry/`，不要随行为数据分发。仓库和问题报告只使用合成样例或脱敏汇总。

## 源码与验证

<details>
<summary>从源码启动、修改指导语和运行检查</summary>

在[兼容的 PsychoPy 环境](docs/package-release.md#用独立虚拟环境准备运行)中，从仓库根目录运行 `python run.py`，保留旁边的 `stroop_efficacy/` 和 `ui/`。若已初始化 PsychoPy Studio，也可在 Coder 中打开 [run.py](run.py) 并点 Run。

| 要查看的内容 | 入口 |
| --- | --- |
| 登记、批次、场次查询与备份 | [实验员窗口](ui/operator.py) · [采集设置](ui/collection.py) · [场次查询](ui/session_browser.py) · [项目备份](stroop_efficacy/project_backup.py) |
| 刺激、计时与计分 | [任务流程](stroop_efficacy/experiment.py) · [按键时限](stroop_efficacy/timing.py) · [实验参数](stroop_efficacy/design.py) · [来源序列](stroop_efficacy/study2_schedule.py) |
| 身份、归档与行为导出 | [登记库](stroop_efficacy/registration.py) · [归档](stroop_efficacy/archive.py) · [会话文件](stroop_efficacy/session_data.py) |
| 版本标识、打包与发布 | [发布说明](docs/package-release.md) · [构建工作流](.github/workflows/package-release.yml) |

修改[指导语](stroop_efficacy/instructions.md)时只改代码块内的文案，保留章节名和占位符，用源码启动内部演练预览。每场都核对文本结构并记录摘要，完整 Bundle 还会核对构建时的摘要。

| 要检查什么 | 从仓库根目录运行 |
| --- | --- |
| 虚拟时钟、A/B 调度与积分池 | `python tests/check_timing.py` |
| 使用模拟按键核对全屏软件翻屏时间 | `python tests/check_timing.py --psychopy-window --fullscreen` |
| 在采集机按提示轻按 D、J，核对实体键盘 | `python tests/check_timing.py --ptb-keyboard --fullscreen` |
| 登记、场次查询与重跑确认 | `python tests/check_operator.py --psychopy-ui` |
| 合成行为数据导出与合表 | `python tests/check_behavior_export.py` |

给 `check_timing.py` 的虚拟时钟或模拟按键测试加上 `--isi 0.15`，可对照 150 ms 题间空屏。软件翻屏时间不能替代实际显示延迟测量。设备验收及协议定稿见[现场验收 #7](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/7)。

历史版本：[研究一色词版](https://gitee.com/evclab/stroop-efficacy-learning/tree/v1.2) · [研究二水果版](https://gitee.com/evclab/stroop-efficacy-learning/tree/exp2-v1.0)。

</details>

## 许可

软件源代码及由其构建的可执行程序采用 [PolyForm Noncommercial License 1.0.0](LICENSE)。许可允许非商业用途的使用、修改和再分发，另列明教育机构、公共研究机构等组织的许可用途，不受其资金来源或相关义务限制。其他商业用途未获授权。该许可不属于 OSI 定义的开源许可，也不涵盖说明文档、研究材料或图片等非软件内容。
