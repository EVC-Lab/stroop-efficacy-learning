# 行为数据导出与分析

## 会话文件

每次运行都有唯一的会话编号。同一参与者重跑也生成新编号。参与者目录为 `<项目>/batches/<批次ID>/formal/<参与者编号>/<会话编号>/`。内部演练保存于当前账户的应用数据目录 `rehearsal/`。快跑保存在系统临时目录下的 `stroop-efficacy-<标识>/quick/<测试编号>/<会话编号>/`，每次打开实验员窗口会分配一个独立目录。可从「最近一场」打开场次目录，也可在当前窗口的「查找场次」按「快跑」筛选。每场包含 UTF-8 BOM 编码的三个 CSV 和 UTF-8 编码的 `meta.json`，导出版本 7 的 JSON 字段、CSV 列名和固定代码使用英文，空表保留表头；实际中文刺激原样记录。JSON 字段缺值写作 `null`，不适用的可选字段可以省略；CSV 缺值仍留空，已记录的 `0` 不变。参与者会话的元数据记录 `batch_id` 和批内 `participant_code`。即使复制会话目录，批次来源仍随文件保留。身份资料与内部人员 ID 留在项目内受限的登记库，行为导出不含这些字段。会话时间采用带本地时区偏移的 ISO 8601。

每次保存先在临时目录写完整文件，将上一份通过校验的快照保存在 `.previous.zip`，再逐个替换当前文件，最后替换 `meta.json`。读取时先取元数据，再用同一批 CSV 原始字节计算 SHA-256 和解析数据，核对 `tables` 下面按文件主名记录的 `sha256` 和 `row_count`。运行中读取可能跨到两次保存，校验不一致时可在保存完成后重新读取。若当前快照持续不一致，保留原档，将 `.previous.zip` 解压到单独的本地目录并重新校验。Windows 上短暂的文件占用会触发有限重试。若占用持续，登记页会报告保存失败，已写入的备份仍可核对。归档时以会话编号去重。摘要用于核对 CSV 与元数据是否一致。参与者采集和内部演练的会话元数据还包含 `session_owner_tag`，用于和参与者目录的本地标记核对，发现单个会话误放到另一人的同号目录。分析按 CSV 的 `session_id` 关联元数据的 `session_id`，归属校验值用于存档核对。

`run_mode` 为 `quick`（快跑）、`rehearsal`（内部演练）或 `formal`（招募参与者），与归档目录名一致。预实验和正式采集共用 `formal`，由实验员按批次分别保存和记账。参与者采集采用批次记录判定采集用途。

分阶段分析以 `plan_index` 和 `stage` 核对记录。

`session_status` 为 `running`（未完成，含运行中或未正常结束）、`completed`（完整流程结束）、`interrupted`（主动退出）或 `error`（异常结束并保存）。`sequence_assignment` 为 `auto` 或 `manual`，实际序列见 `main_schedule.sequence`。

| 文件 | 一行代表 | 主键或关联键 |
| --- | --- | --- |
| `trials.csv` | 一次实际呈现的题，包括练习。异常未关联试次见下文 | `session_id + trial_index` 唯一。区段内还有 `trial_index_in_interval` |
| `intervals.csv` | 一次完成或记录了中断的区段 | `session_id + phase + interval_index` 唯一 |
| `probes.csv` | 一次已确认的滑块报告 | `session_id + probe_index` 唯一。也有该报告之前区段的 `phase` 和 `interval_index`。`phase` 为 `main` 或 `prac3` |
| `meta.json` | 一场会话的当前记录 | `session_id` 对应同目录三张表的 `session_id` |

正式区段使用 `phase=main`，区段编号在会话内从 1 连续编号。组块号和末段位置来自该会话的 `main_schedule`，区段号跨组块连续。练习 `prac1`、`prac2` 的单题独立呈现，`interval_index` 留空。`prac3` 和 `calibration` 的区段号各从 1 开始。正式任务会话开头的 10 段短练习记为 `phase=calibration`，记录作答、窗长和注视时刻，计分、反馈时间和组块字段留空。`feedback_interrupted` 与累计积分均为 0，且没有滑块报告。`prac3` 在第 2、5 段反馈之后各有一道滑块练习，在 `probes.csv` 中记 `phase=prac3`、`interval_index` 为该报告之前的练习区段号、`block_index` 留空，`probe_index` 在各会话内从 1 开始。用 `run_mode` 排除快跑和内部演练。正式分析再按研究团队登记的批次 ID 和任务版本选取会话。

对 `main`、`prac3`、`calibration` 的试次及练习、正式探测，分别以 `session_id + phase + interval_index` 左连接到区段表，检查关联为多对一，再核对组块。`prac1`、`prac2` 的独立单题保留在试次表，区段关联留空属于正常情况。与元数据关联时，在 CSV 和 `meta.json` 中均使用 `session_id`。用批次 ID 和 `participant_code` 识别同批参与者的重复场次。会话异常结束时，已呈现但缺少对应区段记录的 `main`、`prac3` 和 `calibration` 试次保存在 `meta.json` 的 `orphan_trials`。区段层分析使用能关联到区段的试次。

`export_version` 标识字段契约。`code_commit`、脚本与模块的 SHA-256 标识实际运行的实现。`module_sha256` 以路径和摘要的数组记录模块，并包含 `stroop_efficacy/instructions.md` 的摘要，用于追溯参与者看到的指导语。`package_kind` 的取值为 `source`（源码）、`standalone`（完整 Bundle）和 `studio`（Studio 轻量版）。两个发布包都在 `build_info` 中保存发布版本、构建依赖和目标平台，`app_version` 包含对应的发布号。轻量版另在 `runtime_environment` 中记录实际运行的 Python、PsychoPy 和 Psychtoolbox 版本。`settings` 及 `settings_sha256` 记录配置，参数摘要取排序键、紧凑分隔符和 UTF-8 编码的 JSON。`main_schedule` 记录来源提交、A/B 序列、每段窗长、预定来源及探测位置。`main_stimulus_presented_counts` 和 `main_stimulus_responded_counts` 汇总全部已记录的正式试次，含 `orphan_trials` 中的正式记录。分析结果应保留所用版本信息。

内部演练和参与者采集的分阶段存档都记录 `plan_index`、`stage`、`third_practice_completed` 和 `main_confirmed`。参与者采集先筛选 `run_mode=formal`，再用 `batch_id + participant_code + plan_index` 关联同一计划下的独立练习与任务尝试。批内编号可在不同批次重复，不能省略 `batch_id`。内部演练没有批次时，在同一演练归档内用 `run_mode + participant_code + plan_index` 关联。每次尝试有唯一的 `session_id`，新版分阶段存档的会话编号带有 `p<计划采集场次>-` 前缀，用于核对目录与元数据中的场次号。采集阶段为 `prac1`、`prac2`、`prac3` 或 `main`。第三轮练习 `prac3` 单独存档，完成后才可开始同一计划场次的 `main`。`main` 存档中的 `third_practice_completed` 记录该前置条件已满足，`main_confirmed` 标记参与者是否在短练习后通过确认页。首次存档在确认或收尾时一次写入短练习数据和确认状态。确认前按 Esc 会保存该次短练习记录，重试原计划采集场次时以新会话重新做 10 段。分析正式行为时，先按实验记录中纳入的批次 ID 筛选，再取 `run_mode=formal` 且 `phase=main` 的记录。`batch_id + participant_code` 标识一条批内登记，不用于推断两批编号是否属于同一人。三张行为表仍按 `session_id` 关联。确需跨批配对时，由授权人员在「采集设置」单独导出跨批编号对照。对照表只含两个批次的 ID 与批内编号，列名为 `batch_id_1`、`participant_code_1`、`batch_id_2` 和 `participant_code_2`。

内部演练和参与者采集采用同样的快照校验、恢复和重跑规则。

- 当前和上一份快照均无法校验时，程序暂停启动该计划场次。无法确定场次号时，暂停该参与者在当前模式下的采集，直至存档核对完成。
- `main` 阶段只读到上一份快照时，若它证实任务已完成，场次继续记为完成。其他情况先核对最新存档再启动。已校验的存档若表明参与者通过了任务确认页，中断后可按原 A/B 序列确认重跑。
- `prac3` 的最后一个区段与完成状态一同保存。第三轮练习须完成 `settings.prac_windows` 中的全部六段，并确认两道滑块才记为完成。程序按存档中的 `settings.prac_probes` 核对滑块出现位置和类型。每道滑块须在对应区段完成后确认。若存档已记录下一段，前一段安排的滑块须已确认。如果结束保存报错，但六个已完成区段和两道已确认的滑块都已写入可校验的快照，场次保留异常记录，第三轮进度记为已完成。只读到上一份快照时，若该快照或同一计划场次的其他已校验记录能证明第三轮已完成，保留完成进度。可校验的练习记录显示该阶段未完成时，可以从首段重做「连续作答」。程序提示存档无法校验时，先在「查找场次」核对。正式任务须等到有一份通过校验的第三轮完成记录才可启动。
- 前两轮练习的较旧快照无法确认完成次数时，如果同一计划场次已有可校验的任务确认记录，登记页显示「完成次数待核对」。如果尚无任务确认记录，且快照只证明练习已开始，登记页显示「有未完成记录」。首次进入任务要求同一计划场次的三轮练习均已完成。

各列的中英文定义、取值及单位见[行为数据字典](behavior-data-dictionary.md)。

元数据原有的 `scored_interval_count` 统计正式阶段已结算区段。`completed_interval_count` 和 `interrupted_interval_count` 按正式区段状态分别计数。「查找场次」对独立的第三轮练习直接显示已校验快照中的实际完整区段数。程序用存档参数和区段明细核对第三轮完成标记。若两者不一致，检查上一份快照。快照的三个 CSV 优先用于核对明细和计数。

## 预实验的积分匹配

使用预实验会话中 `phase=main` 且已结算的区段（`interval_points` 非空），保留已结算的 0 分。零分率的分母是已结算区段，不含未结算区段；会话 `total_points` 为 0 时，用 `scored_interval_count` 区分尚无结算与已结算但总分为零。单独标记已结算但在反馈中退出的区段，并用 `interval_status=completed` 的记录复核结果。用 `response_window_s` 和实际 `reward_source` 分组。每场以区段顺序累计此前已经结算的表现段数，少于 10 段表示池中仍有短练习的速率，满 10 段后全部来自该场的正式表现段。可用各段的 `correct_count / response_window_s` 复算速率池，按当前窗长换算可抽到的积分。元数据的 `yoke_mean_correct_per_s` 是保存时池内速率的均值。

分别报告 2、3、4 秒内两种计分来源的区段数与积分分布。先按场次、窗长和初始池是否已完全替换分组，在两种来源均有记录的组内计算平均积分差（随机段均值减表现段均值），再按 A/B 序列汇总各窗长和池状态的场次差值。每组同时报告有足够数据的场次数和缺少任一来源的场次数。另报告短练习与正式任务早期的每秒正确数，核对各窗长的零分率和两类来源的积分分布，作为评估开局池的依据。[预实验验收](https://github.com/EVC-Lab/stroop-efficacy-learning/issues/7) · [Study 2 实验设计](https://doi.org/10.1093/cercor/bhac215)

## 学习模型和行为分析

对正式区段按会话和区段号排序。`reward_source` 是效能学习的反馈，`performance` 记 1，`random` 记 0。`interval_points` 是奖赏量反馈。区段没有结算时保留缺失，并记录缺失反馈在模型里的处理。对反馈中断的区段记录显示时长及纳入标准。主观探测行按相应区段关联到区段反馈之后的估计。[Study 2 学习模型](https://doi.org/10.1093/cercor/bhac215) · [作者区段汇总](https://github.com/igrahek/LFXC_EEG_2022/blob/eaebcb7a348109f20606a87f2210d3bb59bc7bf7/Analyses/Experiment2/Stats/brms/Experiment2_brms_models.R#L133-L150)

解释当段的反应时、正确率或 DDM 参数时，用该段**反馈前**的效能预期和奖赏预期。具体做法是把学习模型在前一段结束时的更新结果关联到下一段。`probe_type=reward` 记录主观获分频率，仅在预定的探测位置采集，可与对应区段的模型估计并列分析。首段的初始值或缺失处理写入分析方案。奖赏学习模型以实际结算的 `interval_points` 为输入；若做归一化或标准化，记录原单位、转换公式和计算范围。模型复核时同时检查当前窗长和区段内一致比例。行为 RT 与正确率的分析样本应写清所用作答筛选，另报告各窗长的截止未答率。可核对作者的分析结果与本项目为质量检查保留的区段正确率。[作者反馈前变量](https://github.com/igrahek/LFXC_EEG_2022/blob/eaebcb7a348109f20606a87f2210d3bb59bc7bf7/Analyses/Experiment2/Stats/brms/Experiment2_brms_models.R#L581-L586) · [行为回归](https://github.com/igrahek/LFXC_EEG_2022/blob/eaebcb7a348109f20606a87f2210d3bb59bc7bf7/Analyses/Experiment2/Stats/brms/Experiment2_brms_models.R#L1333-L1360)

## DDM 准备与区段尾部

1. 从匹配到区段的正式试次中挑 `response_status=responded`、有效按键和有限的秒制 RT。核对 `0 ≤ rt_s < available_response_time_s`。保留完整原始表，按阶段、状态和窗长记录排除数量。预先说明是否排除中断区段内已经有效作答的题。
2. 论文描述排除低于 250 ms 的反应。作者公开预处理脚本使用严格的 `250 < RT < 2000 ms`，并在 HDDM 输入时保留正确和按干扰词键的错误，将原数据的毫秒换成秒。复现这一版筛选时，本项目直接用秒制 `0.25 < RT < 2.0`。按元数据中的颜色—词与颜色—按键表，判断错误键是否是当前字义对应键。记录是否采用各项筛选及各步骤排除量。[论文 DDM 方法](https://doi.org/10.1093/cercor/bhac215) · [作者 RT 筛选](https://github.com/igrahek/LFXC_EEG_2022/blob/eaebcb7a348109f20606a87f2210d3bb59bc7bf7/Analyses/Experiment2/Stats/brms/Experiment2_brms_models.R#L588-L597) · [错误分类](https://github.com/igrahek/LFXC_EEG_2022/blob/eaebcb7a348109f20606a87f2210d3bb59bc7bf7/Analyses/Experiment2/Stats/brms/Experiment2_brms_models.R#L193-L197) · [HDDM 数据导出](https://github.com/igrahek/LFXC_EEG_2022/blob/eaebcb7a348109f20606a87f2210d3bb59bc7bf7/Analyses/Experiment2/Stats/brms/Experiment2_brms_models.R#L824-L845)
3. 区段尾部可用作答时间因题而异。短剩余时间会优先截去较慢反应。拟合前按窗长和一致性报告各题可作答时间及截止未答率。只拟合已作答的常规 DDM 时，结果条件于有效作答。预实验可比较限制到共同可作答时长的敏感性分析，或评估能按各题截止时间处理右删失的模型。截止未答留在缺失和时限诊断中。

## 离线交接包

操作员可在[保存核对与交班](operator-guide.md#用-u-盘交接行为数据)将当前批次按采集机本地日期打包。包内三张 CSV 与 `meta.json` 保留所选快照的原始字节，不重写行为数据。使用 `manifest.json` 核对 `export_version`、`batch_id`、`local_date` 与每场 `session_id`、`session_status`、`snapshot`。每场的 `files_sha256` 涵盖四份文件；`snapshot_sha256` 是该文件摘要对象按键排序、缩进两空格且以 LF 结尾的 UTF-8 JSON 的 SHA-256。同一会话有不同快照时用 `session_id + snapshot_sha256` 区分，不能把两个快照的行相加。若 `snapshot=previous`，先确认是否适合纳入分析。

## 回归验证

在 PsychoPy Studio 的 Python 环境下运行 `python tests/check_behavior_export.py`。它用合成输入验证同一被试重跑、空表、区段关联、秒制 RT、探测和中断记录，并模拟替换文件中途失败，核对摘要能识别混合快照。
