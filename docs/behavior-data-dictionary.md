# 行为数据字典 / Behavioral data dictionary

导出版本 6。三张 CSV 使用带 BOM 的 UTF-8 编码。空单元格表示无记录或不适用，`0` 是有意义的值。所有时间列以秒为单位。绝对时间戳使用 PsychoPy 日志时钟，同一会话内可相减。

Export version 6. The three CSVs use UTF-8 with a BOM. Blank cells indicate missing or inapplicable values. Zero is a recorded value. All times are in seconds. Absolute timestamps use the PsychoPy logging clock and can be differenced within a session.

## 通用字段 / Shared columns

| Column | 中文含义 | Definition |
| --- | --- | --- |
| `participant_code` | 批内参与者编号。演练和快跑使用各自的测试编号 | Participant code within a batch, or test code for a rehearsal or quick run |
| `sequence_group` | 序列组。正向为 A，反向为 B | Sequence group. `正向` = A, `反向` = B |
| `session_id` | 唯一会话编号，每次重跑重新生成。对应元数据的 `会话编号` | Unique ID for each attempt. Matches `会话编号` in `meta.json` |
| `phase` | 阶段。`prac1` 为按键，`prac2` 为字色，`prac3` 为连续作答，`calibration` 为正式任务确认前的短练习，`main` 为正式任务 | Phase. `prac1` = key mapping, `prac2` = ink color, `prac3` = continuous-response practice, `calibration` = short practice before main-task confirmation, `main` = main task |
| `interval_index` | 阶段内区段号，从 1 开始。独立练习试次留空 | 1-based interval number within a phase. Blank for standalone practice trials |
| `block_index` | 正式任务组块号，从 1 开始。练习留空 | 1-based block number in the main task. Blank in practice |
| `response_window_s` | 计划作答窗，单位秒。独立练习记录单题时限 | Scheduled response window in seconds, or the trial time limit in standalone practice. Present in trials and intervals |
| `cumulative_points` | 截至本行时的正式任务累计积分。练习积分不累加 | Running total of main-task points at the time of the record. Present in intervals and probes |

按 `session_id + phase + interval_index` 将试次和探测关联到区段。参与者的跨场次关联须同时使用批次 ID 和 `participant_code`。可参阅[行为数据导出与分析](behavior-analysis.md)。

Join trials and probes to intervals on `session_id + phase + interval_index`. Use the batch ID and `participant_code` together to link sessions for a participant. See the [analysis guide](behavior-analysis.md).

## `trials.csv`

每次实际呈现的题一行，包含 `prac1` 和 `prac2` 的独立练习。会话异常结束时，已呈现但缺少对应区段记录的 `main`、`prac3` 和 `calibration` 试次保存在 `meta.json` 的 `异常未关联试次`。

One row per presented trial, including standalone `prac1` and `prac2` practice. If the session ends with an error, presented trials in `main`, `prac3`, or `calibration` without a saved interval are stored under `异常未关联试次` in `meta.json`.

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
