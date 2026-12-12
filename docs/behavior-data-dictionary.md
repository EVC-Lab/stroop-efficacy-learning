# 行为数据字典 / Behavioral data dictionary

导出版本 7。三张 CSV 使用带 BOM 的 UTF-8 编码。空单元格表示无记录或不适用，`0` 是有意义的值。所有时间列以秒为单位。绝对时间戳使用 PsychoPy 日志时钟，同一会话内可相减。

Export version 7. The three CSVs use UTF-8 with a BOM. Blank cells indicate missing or inapplicable values. Zero is a recorded value. All times are in seconds. Absolute timestamps use the PsychoPy logging clock and can be differenced within a session.

## 通用字段 / Shared columns

| Column | 中文含义 | Definition |
| --- | --- | --- |
| `participant_code` | 批内参与者编号。演练和快跑使用各自的测试编号 | Participant code within a batch, or test code for a rehearsal or quick run |
| `sequence_group` | 序列组。正向为 A，反向为 B | Sequence group. `正向` = A, `反向` = B |
| `session_id` | 唯一会话编号，每次重跑重新生成。对应元数据的 `session_id` | Unique ID for each attempt. Matches `session_id` in `meta.json` |
| `phase` | 阶段。`prac1` 为按键，`prac2` 为字色，`prac3` 为连续作答，`calibration` 为正式任务确认前的短练习，`main` 为正式任务 | Phase. `prac1` = key mapping, `prac2` = ink color, `prac3` = continuous-response practice, `calibration` = short practice before main-task confirmation, `main` = main task |
| `interval_index` | 阶段内区段号，从 1 开始。独立练习试次留空 | 1-based interval number within a phase. Blank for standalone practice trials |
| `block_index` | 正式任务组块号，从 1 开始。练习留空 | 1-based block number in the main task. Blank in practice |
| `response_window_s` | 计划作答窗，单位秒。独立练习记录单题时限 | Scheduled response window in seconds, or the trial time limit in standalone practice. Present in trials and intervals |
| `cumulative_points` | 截至本行时的正式任务累计积分。练习积分不累加 | Running total of main-task points at the time of the record. Present in intervals and probes |

按 `session_id + phase + interval_index` 将试次和探测关联到区段。参与者的跨场次关联须同时使用批次 ID 和 `participant_code`。可参阅[行为数据导出与分析](behavior-analysis.md)。

Join trials and probes to intervals on `session_id + phase + interval_index`. Use the batch ID and `participant_code` together to link sessions for a participant. See the [analysis guide](behavior-analysis.md).

## `trials.csv`

每次实际呈现的题一行，包含 `prac1` 和 `prac2` 的独立练习。会话异常结束时，已呈现但缺少对应区段记录的 `main`、`prac3` 和 `calibration` 试次保存在 `meta.json` 的 `orphan_trials`。

One row per presented trial, including standalone `prac1` and `prac2` practice. If the session ends with an error, presented trials in `main`, `prac3`, or `calibration` without a saved interval are stored under `orphan_trials` in `meta.json`.

| Column | 中文含义 | Definition |
| --- | --- | --- |
| `trial_index` | 会话内试次号，从 1 开始 | 1-based trial number within the session |
| `trial_index_in_interval` | 区段内试次号，从 1 开始。独立练习留空 | 1-based trial number within the interval. Blank in standalone practice |
| `trial_onset_in_interval_s` | 目标翻屏相对区段开始的时刻，单位秒。独立练习留空 | Target onset relative to interval onset, in seconds. Blank in standalone practice |
| `trial_onset_s` | 目标翻屏的时刻 | Timestamp of the target flip |
| `response_deadline_s` | 本题原定作答截止时刻 | Scheduled response deadline timestamp |
| `key_press_time_s` | 有效按键时刻，未答留空 | Timestamp of the valid keypress. Blank without a response |
| `condition` | 刺激条件。`congruent` 为一致，`incongruent` 为不一致，`mapping` 为按键练习 | Stimulus condition. `congruent`, `incongruent`, or `mapping` for key practice |
| `word` | 呈现的色词。色块练习记录为 `色块` | Displayed color word. Color patches are recorded as `色块` |
| `ink_color` | 刺激墨色。`red`、`green`、`blue` 或 `yellow` | Ink color. `red`, `green`, `blue`, or `yellow` |
| `correct_key` | 墨色对应的正确键 | Correct response key for the ink color |
| `response_key` | 有效作答键，未答留空 | Valid response key. Blank without a response |
| `correct` | 正确为 1，答错或截止未答为 0，中断未答留空 | 1 for correct, 0 for incorrect or timed out, blank for interrupted trials without a response |
| `trial_interrupted` | 试次中断标记，0 或 1 | Trial interruption flag, 0 or 1 |
| `rt_s` | 有效按键时刻减目标翻屏时刻，单位秒。未答留空 | Valid keypress time minus target onset, in seconds. Blank without a response |
| `too_fast` | RT 小于 0.25 秒记 1，否则记 0。未答留空 | 1 if RT is below 0.25 s, 0 otherwise. Blank without a response |
| `response_status` | `responded` 为有效按键，`timeout` 为截止未答，`interrupted` 为作答中断 | `responded` = valid keypress, `timeout` = deadline without a response, `interrupted` = response interrupted |
| `available_response_time_s` | 本题目标翻屏至原定截止的时长，单位秒 | Time from target flip to the scheduled deadline, in seconds |

## `intervals.csv`

每个完成或记录了中断的区段一行。短练习（`phase=calibration`）的四个反馈时间字段留空，`feedback_interrupted` 为 0。

One row per completed or recorded interrupted interval. For `phase=calibration`, the four feedback timing fields are blank and `feedback_interrupted` is 0.

| Column | 中文含义 | Definition |
| --- | --- | --- |
| `response_window_elapsed_s` | 从区段开始到作答截止或提前中断的时长。作答未开始时留空 | Time from interval onset to the deadline or earlier interruption. Blank before response window onset |
| `fixation_onset_s` | 注视翻屏时刻 | Timestamp of the fixation flip |
| `interval_onset_s` | 区段作答窗开始时刻，作答窗未开始时留空 | Response window onset timestamp. Blank before onset |
| `interval_deadline_s` | 区段原定作答截止时刻，作答窗未开始时留空 | Scheduled response deadline timestamp. Blank before response window onset |
| `feedback_onset_s` | 反馈翻屏时刻，未翻屏时留空 | Feedback flip timestamp. Blank if the flip did not occur |
| `feedback_offset_s` | 反馈结束时刻，未翻屏时留空 | Feedback offset timestamp. Blank if the feedback flip did not occur |
| `feedback_delay_s` | 从作答截止到反馈翻屏的时长，未翻屏时留空 | Delay from the response deadline to the feedback flip. Blank if the flip did not occur |
| `feedback_duration_s` | 从反馈翻屏到反馈结束的时长，未翻屏时留空 | Time from feedback flip to offset. Blank if the flip did not occur |
| `interruption_stage` | 退出阶段。注视中、作答中、题间空屏、反馈前、反馈中。未退出时留空 | Where the interruption occurred. `注视中` = fixation, `作答中` = response, `题间空屏` = blank between trials, `反馈前` = before feedback, `反馈中` = during feedback. Blank if uninterrupted |
| `interruption_time_s` | 退出按键时刻，未退出时留空 | Interruption keypress timestamp. Blank if uninterrupted |
| `feedback_interrupted` | 在反馈中退出记 1，否则记 0 | 1 if interrupted during feedback, 0 otherwise |
| `trial_count` | 已呈现试次数，含中断题 | Presented trials, including interrupted trials |
| `correct_count` | 答对的试次数 | Correct responses |
| `accuracy` | 答对数除以未被中断的试次数，含截止未答。分母为 0 时留空 | Proportion correct across noninterrupted trials, including timeouts. Blank with a zero denominator |
| `congruent_proportion` | 一致试次数除以实际呈现数。分母为 0 时留空 | Proportion congruent among all presented trials. Blank with a zero denominator |
| `efficacy_probability` | 预设的表现计分概率。逐段数值尚未确认，当前留空 | Programmed probability of performance-based scoring. Currently blank while the original values are unconfirmed |
| `scheduled_source` | 预定积分来源。`performance` 为表现计分，`random` 为随机抽取，短练习留空 | Scheduled source. `performance` = performance-based, `random` = randomly sampled. Blank in `calibration` |
| `reward_source` | 实际积分来源。表现或抽取，未结算留空 | Actual source. `表现` = performance-based, `抽取` = randomly sampled. Blank if no points were settled |
| `interval_points` | 本段结算积分。未结算留空，已结算 0 分保留 | Points settled for the interval. Blank if unsettled. Settled zero is recorded as 0 |
| `interval_status` | 区段完整或中断。反馈期间中断的区段可能已结算 | `completed` or `interrupted`. An interval interrupted during feedback can have settled points |
| `response_count` | 有效作答次数 | Number of valid responses |
| `timeout_count` | 普通截止未答次数 | Number of trials that reached the deadline without a response |

## `probes.csv`

每道已确认的滑块题一行。One row per confirmed slider response.

| Column | 中文含义 | Definition |
| --- | --- | --- |
| `probe_index` | 会话内探测编号，从 1 开始 | 1-based probe number within the session |
| `probe_type` | 滑块题型。`efficacy` 为效能，`reward` 为获分频率 | `efficacy` = perceived dependence on performance, `reward` = perceived reward frequency |
| `after_interval_index` | 题目出现前的区段号，与本行 `interval_index` 相同 | Interval preceding the probe. Equals `interval_index` in this row |
| `slider_start` | 滑块首次显示的位置，0–100 整数 | Initial slider position, an integer from 0 to 100 |
| `rating` | 已确认的 0–100 滑块评分 | Confirmed slider rating from 0 to 100 |
| `probe_duration_s` | 程序记录的本题总用时，含确认后的短暂停顿 | Recorded probe duration, including the brief pause after confirmation |

## `meta.json` 数据字典 / Metadata dictionary

`meta.json` 使用无 BOM 的 UTF-8，固定键名用英文 `snake_case`。未标为 optional 的路径在适用的父对象存在时写入。除明确规定的空字符串或字段缺省外，不新增缺失值编码。路径中的 `*` 表示由配置确定的颜色 ID 或三张 CSV 的文件主名，`[]` 表示数组元素。不自动迁移旧版快照。

`meta.json` is UTF-8 without a BOM. The version-7 reader accepts only v7 snapshots. An optional key may be omitted. `*` denotes a configured color ID or one of the three CSV filename stems, and `[]` denotes an array element.

### 会话与计分 / Session and scoring

| JSON key path | Type | 中文含义 / English definition |
| --- | --- | --- |
| `export_version` | integer | 导出格式版本，当前为 `7`。 / Export schema version; currently `7`. |
| `session_id` | string | 每次运行唯一，重跑会更新。 / Unique attempt ID, regenerated on reruns. |
| `participant_code` | string | 批内参与者或测试编号，不含姓名。 / Batch-local participant or synthetic code. |
| `run_mode` | enum | `formal` 参与者采集、`rehearsal` 内部演练、`quick` 快跑。 / Participant collection, rehearsal, or quick run. |
| `session_status` | enum | `running` 未完成、`completed` 流程完成、`interrupted` 主动退出、`error` 异常结束。 / Incomplete, completed, interrupted, or error. |
| `started_at` | string | 带本地时区偏移的 ISO 8601 开始时间。 / Start time, ISO 8601 with offset. |
| `finished_at` | string | 同上；尚未结束为 `""`。 / End time in the same format, or `""` while unfinished. |
| `sequence_assignment` | enum | `auto` 自动分配、`manual` 手动选择。 / Automatically assigned or manually selected. |
| `sequence_group` | enum | `A` 对应 CSV 的「正向」，`B` 对应「反向」；与 `main_schedule.sequence` 相同。 / Sequence A or B; CSV labels are unchanged. |
| `rt_unit` | enum | 固定 `s`，反应时用秒。 / Reaction times are in seconds. |
| `scored_interval_count` | integer | 已有结算积分的正式区段数，含已结算零分。 / Main intervals with settled points, including valid zeroes. |
| `interrupted_interval_count` | integer | 记录了中断阶段的正式区段数。 / Main intervals with a recorded interruption stage. |
| `completed_interval_count` | integer | 状态为 `completed` 的正式区段数。 / Main intervals marked completed. |
| `total_points` | number | 会话总分；异常结束按已落记录的正式区段积分重算。 / Total points; recomputed from recorded main interval points after an error. |
| `mean_points_per_scored_interval` | number or `""` | 每个已结算正式区段的平均积分；无已结算区段为 `""`。 / Mean points across scored main intervals, blank if none. |
| `mean_trials_per_scored_interval` | number or `""` | 已结算正式区段的平均试次数；无区段为 `""`。 / Mean trial count across scored main intervals, blank if none. |
| `yoke_mean_correct_per_s` | number or `""` | 当前滚动匹配池每秒答对数的均值；池为空时为 `""`。 / Mean correct responses per second in the current matching pool, blank if empty. |
| `points_per_correct` | number | 表现计分中每答对一题的积分。 / Points per correct trial under performance-based scoring. |
| `response_window_options_s` | number[] | 本次运行的正式作答窗选项，单位秒。 / Available main response window durations in seconds. |
| `main_stimulus_presented_counts.*.*` | integer | 墨色 ID → 字义颜色 ID → 呈现次数，含异常未关联试次及零计数。键为 `red`、`green`、`blue`、`yellow`，具体中文字见 `settings.word`。 / Counts by ink color ID and word color ID, including orphans and zeroes. |
| `main_stimulus_responded_counts.*.*` | integer | 口径相同，只计有反应键的试次。 / Same dimensions, restricted to trials with a response key. |

### 分阶段存档 / Staged archives

| JSON key path | Type | 中文含义 / English definition |
| --- | --- | --- |
| `batch_id` | string, optional | 适用时记录所属采集批次；内部演练不一定有批次。 / Collection batch ID when applicable. |
| `plan_index` | integer, optional | 同一批内参与者的计划采集场次，始于 1。 / One-based planned session index for the participant. |
| `stage` | enum, optional | `prac1`、`prac2`、`prac3` 或 `main`。 / Recorded collection stage. |
| `third_practice_completed` | boolean, optional | 第三轮练习达到完成条件，或正式任务已满足该前置条件。 / Third practice completed or already required and satisfied for main. |
| `main_confirmed` | boolean, optional | 是否已通过正式任务确认页。 / Whether the participant confirmed the main-task start. |
| `session_owner_tag` | string, optional | 配套场次归属校验值，用于归档一致性检查，不用于跨批配对。 / Session ownership consistency tag, not a cross-batch linkage key. |

### 正式调度 / Main schedule

| JSON key path | Type | 中文含义 / English definition |
| --- | --- | --- |
| `main_schedule.version` | string | 调度版本。 / Schedule version. |
| `main_schedule.source_commit` | string | 来源资料的 Git 提交。 / Git commit of the schedule source. |
| `main_schedule.sequence` | enum | `A` 或 `B`。 / Source sequence. |
| `main_schedule.efficacy_probability_source` | enum | `unavailable` 表示未取得作者的逐段概率。 / Author-provided interval-level probabilities were unavailable. |
| `main_schedule.response_windows_s` | number[] | 按区段顺序的作答窗秒数。 / Response window durations in interval order. |
| `main_schedule.scheduled_sources` | enum[] | 按区段顺序的预定积分来源，`performance` 或 `random`。 / Planned reward source per interval; not the actual source. |
| `main_schedule.block_end_intervals` | integer[] | 各正式组块最后一段的一基区段号。 / One-based final interval of each main block. |
| `main_schedule.probes[].after_interval_index` | integer | 探测出现在该一基区段结束后。 / Probe follows this one-based interval. |
| `main_schedule.probes[].probe_type` | enum | `efficacy` 效能，`reward` 积分预期。 / Efficacy or reward-expectation probe. |

### 版本、环境与文件核对 / Provenance and file verification

| JSON key path | Type | 中文含义 / English definition |
| --- | --- | --- |
| `app_version` | string | 实际运行的源码版或发行包版本标签。 / Application version label. |
| `package_kind` | enum | `source` 源码、`standalone` 完整包、`studio` 轻量包。 / Source, standalone bundle, or Studio package. |
| `code_commit` | string | 源码提交或状态标识，例如 `unknown` 或带 `-dirty`。 / Source revision or provenance status. |
| `entrypoint_sha256` | string | 入口脚本 SHA-256。 / Entrypoint SHA-256. |
| `module_sha256[].path` | string | 仓库相对路径，也包括指导语文件。 / Repository-relative path, including instructions. |
| `module_sha256[].sha256` | string | 对应源码或资源的 SHA-256。 / Digest of that source or resource. |
| `settings_sha256` | string | 对 `settings` 使用排序键、紧凑分隔符和 UTF-8 JSON 计算。 / SHA-256 of sorted, compact UTF-8 settings JSON. |
| `keyboard_backend` | string | 本次使用的定时键盘后端。 / Timed keyboard backend in use. |
| `refresh_hz` | number | 程序测得或使用的刷新率，Hz。 / Refresh rate in Hz used by the program. |
| `frame_period_s` | number | 程序估计的帧长，秒。 / Estimated frame period in seconds. |
| `runtime_environment.python` | string, optional | 轻量版实际 Python 版本。 / Actual Python version observed in Studio. |
| `runtime_environment.psychopy` | string, optional | 轻量版实际 PsychoPy 版本。 / Actual PsychoPy version. |
| `runtime_environment.psychtoolbox` | string, optional | 轻量版实际 Psychtoolbox 版本。 / Actual Psychtoolbox version. |
| `build_info` | object or `""` | 发行包构建清单；源码运行时为 `""`。 / Package build manifest, blank for source runs. |
| `build_info.schema_version` | integer | 构建清单版本；源码运行时整个 `build_info` 为 `""`。 / Build manifest schema version; the entire object is blank for source runs. |
| `build_info.bundle_version` | string | 发布包版本。 / Bundled release version. |
| `build_info.source_commit` | string | 构建所用提交。 / Build source commit. |
| `build_info.entrypoint_sha256` | string | 构建清单中的入口摘要。 / Entrypoint digest declared by the build. |
| `build_info.module_sha256[].path` | string | 构建清单中的相对路径。 / Build manifest file path. |
| `build_info.module_sha256[].sha256` | string | 构建清单中的文件 SHA-256。 / Build manifest file digest. |
| `build_info.python_version` | string | 构建 Python 版本。 / Build Python version. |
| `build_info.psychopy_version` | string | 构建时 PsychoPy 版本。 / Build PsychoPy version. |
| `build_info.pyinstaller_version` | string, optional | 完整包构建使用的 PyInstaller 版本。 / PyInstaller version for the standalone bundle. |
| `build_info.package_kind` | enum, optional | 轻量包构建明确记为 `studio`；顶层 `package_kind` 区分所有形态。 / Studio build marker; use the top-level key for all variants. |
| `build_info.target_platform` | string | 构建目标操作系统标识。 / Build target platform identifier. |
| `build_info.target_machine` | string | 构建目标架构标识。 / Build target machine architecture. |
| `build_info.built_at` | string | 带 UTC 偏移的 ISO 8601 构建时间。 / ISO 8601 build time with UTC offset. |
| `tables.*.row_count` | integer | CSV 数据行数，不含表头；键 `intervals`、`trials`、`probes` 分别对应同名 `.csv`。 / CSV record count without the header; keys are the three filename stems. |
| `tables.*.sha256` | string | 对应 CSV 原始字节的 SHA-256，包括 BOM。 / SHA-256 of the full CSV bytes, including the BOM. |

### 任务配置 / Task settings

| JSON key path | Type | 中文含义 / English definition |
| --- | --- | --- |
| `settings.fullscr` | boolean | 全屏开关。 / Fullscreen flag. |
| `settings.bg_color` | number[] | PsychoPy 背景 RGB（−1 至 1）。 / Background RGB on PsychoPy's −1 to 1 scale. |
| `settings.font` | string | 字体名称。 / Font name. |
| `settings.debug_fast` | boolean | 是否使用快跑配置。 / Quick-run settings enabled. |
| `settings.keys.*` | string | 按颜色 ID 查反应键。 / Response key by color ID. |
| `settings.color_rgb.*` | number[] | 按颜色 ID 查 PsychoPy RGB。 / PsychoPy RGB values by color ID. |
| `settings.word.*` | string | 按颜色 ID 查真实中文呈现词。 / Actual Chinese stimulus word by color ID. |
| `settings.word_height` | number | 字体高度，按视窗 height 单位。 / Text height in PsychoPy height units. |
| `settings.cond_ratio` | number | 单个试次抽中一致条件的概率。 / Probability of a congruent trial. |
| `settings.fix_choices` | number[] | 注视窗候选秒数。 / Fixation duration choices in seconds. |
| `settings.window_choices` | number[] | 作答窗候选秒数。 / Response window options in seconds. |
| `settings.fb_dur` | number | 设定反馈时长，秒。 / Configured feedback duration in seconds. |
| `settings.isi_between` | number | 设定题间空屏时长，秒。 / Configured blank between trials in seconds. |
| `settings.min_trial_time` | number | 决定是否呈现下一题的时间阈值，秒。 / Minimum remaining time to present another trial, in seconds. |
| `settings.n_intervals` | integer | 正式调度区段数。 / Main schedule interval count. |
| `settings.break_every` | integer | 组块休息配置，`0` 表示禁用。 / Block break configuration; zero disables breaks. |
| `settings.point_per_correct` | number | 表现计分的每题积分。 / Points per correct trial. |
| `settings.yoke_window` | integer | 计分匹配滚动池的长度。 / Rolling matching-pool size. |
| `settings.calibration_windows` | number[] | 短练习各区段窗长，秒。 / Calibration interval durations in seconds. |
| `settings.show_vas_number` | boolean | 是否显示滑块数值。 / Show numeric slider labels. |
| `settings.n_prac1` | integer | 第一轮练习试次数。 / First-practice trial count. |
| `settings.prac2_repeats_per_cell` | integer | 第二轮练习每条件格重复次数。 / Second-practice repeats per cell. |
| `settings.prac_timeout` | number | 独立练习单题作答上限，秒。 / Individual practice response timeout in seconds. |
| `settings.prac_windows` | number[] | 第三轮练习各区段窗长，秒。 / Third-practice response window durations in seconds. |
| `settings.prac_probes` | [integer, enum][] | 每项为［一基前置区段号，`efficacy` 或 `reward`］。 / Pairs of preceding one-based interval index and probe type. |

### 异常未关联试次 / Orphan trials

| JSON key path | Type | 中文含义 / English definition |
| --- | --- | --- |
| `orphan_trials[].*` | object fields, optional | 异常时才写。每条记录的键见上方 `trials.csv` 字段表，JSON 保留数值类型和时刻精度，空值仍为 `""`；`sequence_group` 用 `A`/`B`，`word` 仍为原始中文。 / Same named fields as `trials.csv`, with native numeric types, unrounded timestamps and blank strings; sequence is `A`/`B` and stimulus text is unchanged. |
