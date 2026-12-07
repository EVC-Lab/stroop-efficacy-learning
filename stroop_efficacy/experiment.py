"""色词 Stroop 的被试界面、作答、计分和区段流程。"""

import random
import statistics
from contextlib import ExitStack
from datetime import datetime
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from psychopy import visual, core, event
from psychopy import logging as psylog

from .archive import (
    MODES,
    PENDING_FORMAL_PREFIX,
    PRACTICE_STAGES,
    SESSION_OWNER_FIELD,
    STAGED_MODES,
    describe_session,
    new_session_id,
    session_owner_tag,
    participant_code,
    performance_first,
)
from .design import (
    PROBE_QUESTIONS,
    YokeWindow,
    make_main_schedule,
    practice_probes,
    run_settings,
)
from .session_data import (
    EXPORT_VERSION,
    code_version,
    parameter_hash,
    stimulus_counts,
    trial_response_fields,
    write_snapshot,
)
from .timing import TimedInput, open_timed_keyboard, resolve_frame_timing
from .window_input import disable_window_ime


COLOR_KEY_GUIDE = "红色 → D    绿色 → F    蓝色 → J    黄色 → K"

try:  # 老接口优先：event.Mouse 方法齐全（getPressed / getPos），新版 PsychoPy 仍提供
    MouseClass = event.Mouse
except AttributeError:  # 极新版本若移除，再退回 hardware.mouse
    from psychopy.hardware import mouse as mouse_mod

    MouseClass = mouse_mod.Mouse


def mouse_left_pressed(mouse):
    """跨版本判断鼠标左键是否按下。

    PsychoPy 2024.x 的 psychopy.hardware.mouse.Mouse 已经删掉了 getPressed()，
    只剩 getLeftButtonPressed()；老版本则只有 getPressed()。直接写 getPressed()
    会在新版本上抛 AttributeError，把整个实验打断。
    """
    if hasattr(mouse, "getPressed"):
        try:
            return bool(mouse.getPressed()[0])
        except Exception:
            pass
    if hasattr(mouse, "getLeftButtonPressed"):
        return bool(mouse.getLeftButtonPressed())
    return False


class SessionInterrupted(Exception):
    """Return control to the operator after an intentional task exit."""


def open_task_window(settings):
    window = visual.Window(
        size=(1280, 800),
        fullscr=settings["FULLSCR"],
        color=settings["BG_COLOR"],
        units="height",
        allowGUI=False,
        checkTiming=False,
        waitBlanking=True,
    )
    disable_window_ime(window)
    return window


class FeedbackSourceIcons:
    """用同一外框绘制空白键帽或骰子。"""

    def __init__(self, window):
        color = (0.85, 0.85, 0.85)
        outline = dict(lineColor=color, lineWidth=2, fillColor=None, autoLog=False)
        self.frame = visual.Rect(window, width=0.115, height=0.115, **outline)
        key_face = visual.Rect(window, width=0.078, height=0.070, **outline)
        bevels = [
            visual.Line(
                window,
                start=(side * 0.039, -0.025),
                end=(side * 0.0575, -0.0575),
                lineColor=color,
                lineWidth=2,
                autoLog=False,
            )
            for side in (-1, 1)
        ]
        pip = visual.Circle(
            window, radius=0.008, fillColor=color, lineColor=None, autoLog=False
        )
        self.details = {
            "performance": [
                (key_face, (0, 0.010)),
                *((bevel, (0, 0)) for bevel in bevels),
            ],
            "random": [
                (pip, offset)
                for offset in (
                    (-0.029, 0.029),
                    (0.029, 0.029),
                    (0, 0),
                    (-0.029, -0.029),
                    (0.029, -0.029),
                )
            ],
        }

    def draw(self, source, center=(0, -0.075)):
        details = self.details[source]
        self.frame.pos = center
        self.frame.draw()
        x, y = center
        for stim, (dx, dy) in details:
            stim.pos = (x + dx, y + dy)
            stim.draw()


class StroopEfficacyExp:
    def __init__(
        self,
        info,
        keyboard=None,
        *,
        entrypoint,
        mode,
        archive_root=None,
        formal_run=None,
    ):
        if mode not in MODES:
            raise ValueError("无法识别运行模式。")
        if (mode in STAGED_MODES) != (formal_run is not None):
            raise ValueError("参与者采集和内部演练须指定场次和阶段。")
        if formal_run is not None and formal_run.archive_owner is None:
            raise ValueError("参与者采集和内部演练须先核对归档归属。")
        self.outdir = None
        self.formal_run = formal_run
        self.main_confirmed = False
        self.session_id = new_session_id(formal_run.plan if formal_run else None)
        self.probe_start_rng = random.Random(f"{self.session_id}:probe-start")
        self.mode = mode
        self.settings = run_settings(mode)
        entrypoint = Path(entrypoint).resolve()
        from .runtime import bundled_build_info, default_archive_root

        self.build_info = bundled_build_info(required=True)

        self.archive_root = (
            Path(archive_root)
            if archive_root is not None
            else default_archive_root(source_root=entrypoint.parent)
        )
        self.started_at = datetime.now().astimezone().isoformat(timespec="seconds")
        self.finished_at = ""
        self.session_status = "running"
        self.update_info(info)
        self.code_commit, self.script_hash, self.module_hashes = code_version(
            entrypoint
        )

        # 初始化失败时，关闭已接管的资源。成功后由场次启动方正常收尾。
        with ExitStack() as cleanup:
            if keyboard is None:
                keyboard = open_timed_keyboard()
                cleanup.callback(keyboard.stop)
            self.timed_input = TimedInput(keyboard)
            self.win = open_task_window(self.settings)
            cleanup.callback(self.win.close)
            self._initialize_window()

            self.response_keys = [*self.settings["KEYS"].values(), "escape"]
            self.yoke = YokeWindow(self.settings["YOKE_WINDOW"])
            self.total_score = 0.0
            self.rows_trials = []
            self.rows_intervals = []
            self.rows_probes = []
            cleanup.pop_all()

    def _initialize_window(self):
        self.win.setMouseVisible(False)
        f = self.settings["FONT"]
        # PsychoPy 的内置测量提示使用默认字体，这里用任务字体绘制中文提示。
        splash = visual.TextStim(
            self.win,
            "正在测量屏幕刷新率，请稍候。",
            font=f,
            color=(1, 1, 1),
            height=0.04,
            autoDraw=True,
            autoLog=False,
        )
        try:
            measured_hz = self.win.getActualFrameRate(infoMsg="")
        finally:
            splash.autoDraw = False
        self.refresh_hz, self.frame_period = resolve_frame_timing(
            measured_hz, self.win.monitorFramePeriod
        )
        self.timed_input.keyboard.start()
        self.timed_input.keyboard.clearEvents()

        self.fix = visual.TextStim(self.win, "+", font=f, color=(1, 1, 1), height=0.09)
        self.word = visual.TextStim(
            self.win,
            "",
            font=f,
            color=(1, 1, 1),
            height=self.settings["WORD_HEIGHT"],
            bold=True,
        )
        self.square = visual.Rect(self.win, width=0.16, height=0.16, lineColor=None)

        # ---- 区段反馈 ----
        self.fb_score = visual.TextStim(
            self.win, "", font=f, color=(1, 1, 1), height=0.095, pos=(0, 0.115)
        )
        self.feedback_icons = FeedbackSourceIcons(self.win)

        # ---- 练习用的正误反馈 ----
        self.fb_acc = visual.TextStim(
            self.win, "", font=f, color=(1, 1, 1), height=0.075
        )

        # ---- 主观探针（0–100 VAS）----
        self.probe_q = visual.TextStim(
            self.win,
            "",
            font=f,
            color=(1, 1, 1),
            height=0.043,
            wrapWidth=1.18,
            alignText="center",
            pos=(0, 0.22),
        )
        self.probe_line = visual.Line(
            self.win,
            start=(-0.32, -0.04),
            end=(0.32, -0.04),
            lineColor=(1, 1, 1),
            lineWidth=4,
        )
        self.probe_lab_l = visual.TextStim(
            self.win,
            "",
            font=f,
            color=(0.85, 0.85, 0.85),
            height=0.034,
            pos=(-0.32, -0.14),
        )
        self.probe_lab_r = visual.TextStim(
            self.win,
            "",
            font=f,
            color=(0.85, 0.85, 0.85),
            height=0.034,
            pos=(0.32, -0.14),
        )
        self.probe_mark = visual.Circle(
            self.win, radius=0.016, fillColor=(1, 1, 1), lineColor=None, pos=(0, -0.04)
        )
        self.probe_hint = visual.TextStim(
            self.win,
            "选好位置后，按空格确认。",
            font=f,
            color=(0.8, 0.8, 0.8),
            height=0.032,
            pos=(0, -0.30),
        )
        self.probe_num = visual.TextStim(
            self.win, "", font=f, color=(1, 1, 1), height=0.04, pos=(0, 0.10)
        )

    # -------------------------------------------------------------- 被试信息
    def update_info(self, info):
        """更新登记信息和依参与者编号固定的随机数流。"""
        self.subj = participant_code(info.get("被试编号", ""))
        direction = str(info.get("漂移方向", "自动")).strip()
        self.assignment = "auto" if direction.startswith("自动") else "manual"
        first = performance_first(self.subj, direction)
        self.group = "反向" if first else "正向"
        seed = f"{self.subj}-{self.group}"
        self.rng = random.Random(seed)
        self.calibration_rng = random.Random(f"{seed}:calibration")
        self.score_rng = random.Random(f"{seed}:score")
        self.main_schedule = make_main_schedule(
            first, random.Random(f"{seed}:probes"), self.settings
        )

    # ------------------------------------------------------------------ 输出
    def _session_directory(self):
        return self.archive_root / self.mode / self.subj / self.session_id

    def _make_outdir(self):
        directory = self._session_directory()
        directory.mkdir(parents=True, exist_ok=False)
        return directory

    def restore_published_formal_state(self) -> str | None:
        """Restore the verified current state and distinguish a damaged archive."""
        directory = (
            Path(self.outdir) if self.outdir is not None else self._session_directory()
        )
        if not directory.exists():
            return None
        self.outdir = directory
        entry = describe_session(directory, self.subj, self.mode)
        if entry.snapshot != "current" or entry.stage != self.formal_run.stage:
            return "unverified"
        self.main_confirmed |= entry.main_confirmed
        if entry.verified_status == "completed":
            self.session_status = entry.verified_status
            self.finished_at = entry.finished_at
        return entry.verified_status

    def save(self, verbose=False):
        if self.outdir is None and self.formal_run is None:
            self.outdir = self._make_outdir()
        trials = self.rows_trials
        orphan_trials = []
        if self.session_status == "error":
            saved_intervals = {
                (row["阶段"], row["区段"]) for row in self.rows_intervals
            }
            trials = []
            for row in self.rows_trials:
                key = row["阶段"], row["区段"]
                if (
                    row["阶段"] in {"main", "prac3", "calibration"}
                    and key not in saved_intervals
                ):
                    orphan_trials.append(row)
                else:
                    trials.append(row)
        main_rows = [r for r in self.rows_intervals if r["阶段"] == "main"]
        scored_rows = [r for r in main_rows if r["区段得分"] != ""]
        scores = [r["区段得分"] for r in scored_rows]
        main_trials = [r for r in self.rows_trials if r["阶段"] == "main"]
        inks = tuple(self.settings["KEYS"])
        words = tuple(self.settings["WORD"].values())
        package_kind = (
            self.build_info.get("package_kind", "standalone")
            if self.build_info
            else "source"
        )
        meta = dict(
            会话编号=self.session_id,
            导出版本=EXPORT_VERSION,
            RT单位="s",
            参数SHA256=parameter_hash(self.settings),
            被试编号=self.subj,
            运行模式=self.mode,
            会话状态=self.session_status,
            会话开始时间=self.started_at,
            会话结束时间=self.finished_at,
            序列分配方式=self.assignment,
            漂移方向=self.group,
            区段数=len(scored_rows),
            中断区段数=sum(bool(r["中断阶段"]) for r in main_rows),
            完整区段数=sum(r["区段状态"] == "completed" for r in main_rows),
            总分=round(
                sum(scores) if self.session_status == "error" else self.total_score, 1
            ),
            平均每区段得分=(round(statistics.mean(scores), 2) if scores else ""),
            平均每区段试次数=(
                round(statistics.mean([r["试次数"] for r in scored_rows]), 2)
                if scored_rows
                else ""
            ),
            滚动池平均正确数每秒=(round(self.yoke.mean(), 4) if self.yoke.buf else ""),
            正式调度=self.main_schedule.metadata(),
            每对一次得分=self.settings["POINT_PER_CORRECT"],
            窗口长度选项=list(self.settings["WINDOW_CHOICES"]),
            正式刺激呈现计数=stimulus_counts(main_trials, inks, words),
            正式刺激作答计数=stimulus_counts(
                (r for r in main_trials if r["反应键"]), inks, words
            ),
            版本=(
                f"stroop-efficacy-{package_kind}-{self.build_info['bundle_version']}"
                if self.build_info
                else "stroop-efficacy-dev"
            ),
            运行形态=package_kind,
            独立版构建信息=(self.build_info or ""),
            代码版本=self.code_commit,
            脚本SHA256=self.script_hash,
            模块SHA256=self.module_hashes,
            运行参数=self.settings,
            定时键盘后端=self.timed_input.keyboard.getBackend(),
            实测刷新率Hz=self.refresh_hz,
            出题估计帧长s=self.frame_period,
        )
        if self.formal_run is not None:
            if self.formal_run.batch_id is not None:
                meta["批次ID"] = self.formal_run.batch_id
            meta[SESSION_OWNER_FIELD] = session_owner_tag(
                self.formal_run.archive_owner, self.session_id
            )
            stage = self.formal_run.stage
            third_completed = stage == "main" or (
                stage == "prac3"
                and sum(
                    row["阶段"] == "prac3" and row["区段状态"] == "completed"
                    for row in self.rows_intervals
                )
                == len(self.settings["PRAC_WINDOWS"])
                and sum(row["阶段"] == "prac3" for row in self.rows_probes)
                == len(practice_probes(self.settings))
            )
            meta.update(
                计划采集场次=self.formal_run.plan,
                采集阶段=stage,
                第三轮练习完成=third_completed,
                正式任务已确认=self.main_confirmed,
            )
        if package_kind == "studio":
            import platform

            import psychopy
            import psychtoolbox

            meta["运行环境"] = {
                "python": platform.python_version(),
                "psychopy": psychopy.__version__,
                "psychtoolbox": getattr(psychtoolbox, "__version__", "unknown"),
            }
        if orphan_trials:
            meta["异常未关联试次"] = orphan_trials
        tables = (
            ("intervals.csv", self.rows_intervals),
            ("trials.csv", trials),
            ("probes.csv", self.rows_probes),
        )
        if self.outdir is None:
            # Publish a formal attempt only after its first snapshot has been written.
            destination = self._session_directory()
            destination.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(
                prefix=PENDING_FORMAL_PREFIX, dir=destination.parent
            ) as staging:
                write_snapshot(staging, tables, meta)
                Path(staging).rename(destination)
                self.outdir = destination
        else:
            write_snapshot(self.outdir, tables, meta)
        if verbose:
            print("\n数据已保存到：", self.outdir)

    # ------------------------------------------------------------------ 通用界面
    def wait_space(
        self,
        text,
        height=0.042,
        color=(1, 1, 1),
        *,
        pos=(0, 0),
        draw_extra=None,
        keys=("space",),
    ):
        stim = visual.TextStim(
            self.win,
            text,
            font=self.settings["FONT"],
            color=color,
            height=height,
            wrapWidth=1.1,
            alignText="center",
            pos=pos,
        )
        self._clear_response_buffer()
        stim.draw()
        if draw_extra is not None:
            draw_extra()
        onset = float(self.win.flip())
        key = self.timed_input.wait_for_ui_key(onset, keys)
        if key == "escape":
            self.abort()
        return key

    def abort(self):
        if self.session_status == "running":
            self.finish("interrupted")
        raise SessionInterrupted

    def finish(self, status):
        previous = self.session_status, self.finished_at
        self.session_status = status
        self.finished_at = datetime.now().astimezone().isoformat(timespec="seconds")
        try:
            self.save(verbose=True)
        except (Exception, KeyboardInterrupt):
            self.session_status, self.finished_at = previous
            raise

    def check_escape(self):
        if self.timed_input.poll_keys(["escape"]):
            self.abort()

    def _clear_response_buffer(self):
        self.check_escape()
        self.timed_input.keyboard.clearEvents()

    # ------------------------------------------------------------------ 区段反馈
    def _fb_interval(self, score, eff_type, deadline):
        """在固定作答窗结束后显示计分反馈。"""
        if deadline is None or not isfinite(deadline):
            raise ValueError("区段反馈需要有限的作答截止时刻。")
        if score > 0:
            self.fb_score.text = "+%d 分" % score
            self.fb_score.setColor((0.5, 1.0, 0.5))
        else:
            self.fb_score.text = "+0 分"
            self.fb_score.setColor((0.8, 0.8, 0.8))
        self.fb_score.draw()

        self.feedback_icons.draw(eff_type)

        escape_at = self.timed_input.wait_until_or_escape(deadline)
        if escape_at is not None:
            return None, None, escape_at
        onset = float(self.win.flip())
        escape_at = self.timed_input.wait_until_or_escape(
            onset + self.settings["FB_DUR"]
        )
        offset = float(self.win.flip())
        return onset, offset, escape_at

    # ------------------------------------------------------------------ 单试次
    def make_trial_content(self):
        """抽取字色、色词和一致性条件。"""
        ink = self.rng.choice(list(self.settings["KEYS"]))
        if self.rng.random() < self.settings["COND_RATIO"]:
            return ink, self.settings["WORD"][ink], "congruent"
        other_colors = [color for color in self.settings["KEYS"] if color != ink]
        word_color = self.rng.choice(other_colors)
        return ink, self.settings["WORD"][word_color], "incongruent"

    def _present_target(self, ink, word):
        """呈现色块或色词。按键保留在队列中，由实际翻屏时间筛选。"""
        if word:
            self.word.text = word
            self.word.color = self.settings["COLOR_RGB"][ink]
            self.word.draw()
        else:
            self.square.fillColor = self.settings["COLOR_RGB"][ink]
            self.square.draw()
        return float(self.win.flip())

    # ------------------------------------------------------------------ 区段
    def run_interval(self, idx, window, eff_type, phase="main", practice_yoke=None):
        """跑一个区段：注视点 → 自由作答窗口 → 反馈（2.2）。"""
        interval_number = "" if idx is None else idx + 1
        block = (
            self.main_schedule.block_number(idx)
            if phase == "main" and idx is not None
            else ""
        )
        self.fix.draw()
        fixation_on = float(self.win.flip())
        escape_at = self.timed_input.wait_until_or_escape(
            fixation_on + self.rng.choice(self.settings["FIX_CHOICES"])
        )
        interrupt_stage = "注视中" if escape_at is not None else ""

        interval_start = deadline = None
        n_done = 0
        n_answered = 0
        n_correct = 0
        n_congruent = 0
        interrupted_trial = False
        frame_period = self.frame_period
        while escape_at is None:
            ink, word, condition = self.make_trial_content()
            onset = self._present_target(ink, word)
            if interval_start is None:
                interval_start = onset
                deadline = interval_start + window
            response, pressed_at, escape_at = self.timed_input.wait_for_response(
                self.response_keys, onset, deadline
            )
            interrupted_trial = (
                escape_at is not None and not response and escape_at < deadline
            )

            correct_key = self.settings["KEYS"][ink]
            correct = int(response == correct_key)
            n_done += 1
            n_answered += int(bool(response))
            n_correct += correct
            n_congruent += int(condition == "congruent")
            self.rows_trials.append(
                dict(
                    被试=self.subj,
                    组别=self.group,
                    阶段=phase,
                    会话编号=self.session_id,
                    组块=block,
                    试次编号=len(self.rows_trials) + 1,
                    区段=interval_number,
                    区段内序号=n_done,
                    窗口s=window,
                    区段内开始时刻s=round(onset - interval_start, 4),
                    目标翻屏时刻s=onset,
                    作答截止时刻s=deadline,
                    条件=condition,
                    词=word,
                    墨色=ink,
                    正确键=correct_key,
                    正确=("" if interrupted_trial else correct),
                    试次中断=int(interrupted_trial),
                    **trial_response_fields(
                        response, pressed_at, onset, deadline, interrupted_trial
                    ),
                )
            )
            if escape_at is not None:
                interrupt_stage = "作答中"
                break
            if not response:
                break
            # 离截止不足一次刷新时，由反馈直接替换当前刺激。
            if psylog.defaultClock.getTime() + frame_period >= deadline:
                break
            blank_on = float(self.win.flip())
            next_on = blank_on + self.settings["ISI_BETWEEN"]
            # 为下一次刷新预留一帧。尾部留空仍使用同一个区段截止时刻。
            if next_on + frame_period + self.settings["MIN_TRIAL_TIME"] >= deadline:
                break
            escape_at = self.timed_input.wait_until_or_escape(next_on)
            if escape_at is not None:
                interrupt_stage = "题间空屏"
                break
            if (
                psylog.defaultClock.getTime()
                + frame_period
                + self.settings["MIN_TRIAL_TIME"]
                >= deadline
            ):
                break

        # 表现段按本段正确数计分，随机段按历史速率换算。
        points_per_correct = self.settings["POINT_PER_CORRECT"]
        practice = practice_yoke is not None
        history = practice_yoke if practice else self.yoke
        feedback_on = feedback_off = None
        score, source = None, ""
        if escape_at is None and phase == "calibration":
            # 等到固定作答窗结束，下一次翻屏由下一段注视点或确认页触发。
            escape_at = self.timed_input.wait_until_or_escape(deadline)
            if escape_at is not None:
                interrupt_stage = "作答中"
        elif escape_at is None:
            if eff_type == "performance":
                score = n_correct * points_per_correct
                source = "表现"
            else:
                rng = self.rng if practice else self.score_rng
                score = history.sample(window, rng) * points_per_correct
                source = "抽取"
            feedback_on, feedback_off, escape_at = self._fb_interval(
                score, eff_type, deadline
            )
            if escape_at is not None:
                if feedback_on is None or escape_at < feedback_on:
                    interrupt_stage = "反馈前"
                else:
                    interrupt_stage = "反馈中"

        feedback_shown = feedback_on is not None
        # 保留已经发生的反馈翻屏记录，按 Esc 的实际时刻决定积分是否结算。
        score_awarded = feedback_shown and interrupt_stage != "反馈前"
        if score_awarded:
            if eff_type == "performance":
                history.add(n_correct, window)
            if not practice:
                self.total_score += score

        elapsed = ""
        if interval_start is not None:
            window_end = deadline if escape_at is None else min(deadline, escape_at)
            elapsed = round(max(0.0, window_end - interval_start), 6)
        # 正确率排除中断试次。一致比例按所有已呈现试次统计。
        n_evaluable = n_done - int(interrupted_trial)
        row = dict(
            被试=self.subj,
            组别=self.group,
            阶段=phase,
            会话编号=self.session_id,
            组块=block,
            区段=interval_number,
            窗口s=window,
            作答窗用时s=elapsed,
            注视翻屏时刻s=fixation_on,
            区段开始时刻s=interval_start,
            区段截止时刻s=deadline,
            反馈翻屏时刻s=feedback_on,
            反馈结束时刻s=feedback_off,
            反馈延迟s=(round(feedback_on - deadline, 6) if feedback_shown else ""),
            反馈时长s=(round(feedback_off - feedback_on, 6) if feedback_shown else ""),
            中断阶段=interrupt_stage,
            中断时刻s=escape_at,
            区段状态=("interrupted" if interrupt_stage else "completed"),
            反馈中断=int(interrupt_stage == "反馈中"),
            试次数=n_done,
            作答数=n_answered,
            正确数=n_correct,
            截止未答数=n_evaluable - n_answered,
            正确率=(round(n_correct / float(n_evaluable), 3) if n_evaluable else ""),
            一致比例=(round(n_congruent / float(n_done), 3) if n_done else ""),
            效能概率="",
            效能类型=eff_type,
            得分来源=(source if score_awarded else ""),
            区段得分=(round(score, 2) if score_awarded else ""),
            累计得分=round(self.total_score, 2),
        )
        self.rows_intervals.append(row)
        if escape_at is not None:
            self.abort()
        self.check_escape()
        return row

    # ------------------------------------------------------------------ 主观探针
    def run_probe(self, kind, after_interval, *, phase="main"):
        """呈现一道 0–100 滑块。练习与正式任务共用题干、端点和作答操作。"""
        try:
            q, lab_l, lab_r = PROBE_QUESTIONS[kind]
        except KeyError:
            raise ValueError("无法识别滑块类型。") from None
        interval_number = "" if after_interval is None else after_interval + 1
        block = (
            self.main_schedule.block_number(after_interval)
            if phase == "main" and after_interval is not None
            else ""
        )
        self.probe_q.text = q
        self.probe_lab_l.text = lab_l
        self.probe_lab_r.text = lab_r
        self.win.setMouseVisible(True)
        mouse = MouseClass(win=self.win)
        x_lo, x_hi = -0.30, 0.30
        start_rating = self.probe_start_rng.randrange(101)
        x = x_lo + (x_hi - x_lo) * (start_rating / 100)
        moved = False
        self._clear_response_buffer()
        t0 = core.getTime()

        while True:
            self.probe_q.draw()
            self.probe_line.draw()
            self.probe_lab_l.draw()
            self.probe_lab_r.draw()
            self.probe_hint.draw()
            self.probe_mark.pos = (x, -0.04)
            self.probe_mark.draw()
            if self.settings["SHOW_VAS_NUMBER"]:
                self.probe_num.text = "%d" % round((x - x_lo) / (x_hi - x_lo) * 100)
                self.probe_num.draw()
            self.win.flip()

            previous_x = x
            if mouse_left_pressed(mouse):
                mx, my = mouse.getPos()
                if abs(my - (-0.04)) < 0.14:  # 只在量表条附近才算有效拖动
                    x = min(max(mx, x_lo), x_hi)
            keys = {
                key.name
                for key in self.timed_input.poll_keys(
                    ["space", "escape", "left", "right"]
                )
            }
            if "left" in keys:  # 键盘兜底：鼠标失灵也能作答
                x = max(x_lo, x - 0.02)
            if "right" in keys:
                x = min(x_hi, x + 0.02)
            moved = moved or abs(x - previous_x) > 1e-4
            if "escape" in keys:
                self.abort()
            if "space" in keys and moved:
                break

        value = (x - x_lo) / (x_hi - x_lo) * 100.0
        self.win.setMouseVisible(False)
        core.wait(0.2)
        self.rows_probes.append(
            dict(
                被试=self.subj,
                组别=self.group,
                探针类型=kind,
                会话编号=self.session_id,
                阶段=phase,
                组块=block,
                区段=interval_number,
                探测编号=len(self.rows_probes) + 1,
                插入位置=interval_number,
                滑块起点=start_rating,
                评价值=round(value, 2),
                用时s=round(core.getTime() - t0, 3),
                累计得分=round(self.total_score, 2),
            )
        )

    # ------------------------------------------------------------------ 练习
    def _practice_trial(self, ink, word, timeout=None, with_fb=True, phase="prac"):
        """练习用的单试次：注视点 → 色块或色词 → 正误反馈。"""
        timeout = self.settings["PRAC_TIMEOUT"] if timeout is None else timeout
        self.fix.draw()
        self.win.flip()
        core.wait(self.rng.uniform(0.4, 0.7))

        onset = self._present_target(ink, word)
        deadline = onset + timeout
        resp_key, pressed_at, escape_at = self.timed_input.wait_for_response(
            self.response_keys, onset, deadline
        )
        ok = int(resp_key == self.settings["KEYS"][ink])
        interrupted = escape_at is not None and not resp_key and escape_at < deadline

        self.rows_trials.append(
            dict(
                被试=self.subj,
                组别=self.group,
                阶段=phase,
                会话编号=self.session_id,
                组块="",
                试次编号=len(self.rows_trials) + 1,
                区段="",
                区段内序号="",
                窗口s=timeout,
                区段内开始时刻s="",
                目标翻屏时刻s=onset,
                作答截止时刻s=deadline,
                条件=(
                    "mapping"
                    if not word
                    else (
                        "congruent"
                        if word == self.settings["WORD"][ink]
                        else "incongruent"
                    )
                ),
                词=word or "色块",
                墨色=ink,
                正确键=self.settings["KEYS"][ink],
                正确=("" if interrupted else ok),
                试次中断=int(interrupted),
                **trial_response_fields(
                    resp_key, pressed_at, onset, deadline, interrupted
                ),
            )
        )
        if escape_at is not None:
            self.abort()

        if with_fb:
            if not resp_key:
                self.fb_acc.text = "超时"
                self.fb_acc.setColor((0.9, 0.9, 0.9))
            elif ok:
                self.fb_acc.text = "正确"
                self.fb_acc.setColor((0.5, 1.0, 0.5))
            else:
                self.fb_acc.text = "错误"
                self.fb_acc.setColor((1.0, 0.5, 0.5))
            self.fb_acc.draw()
            self.win.flip()
            core.wait(0.6)
            self.check_escape()

        return ok

    def _show_key_practice_instructions(self, instructions):
        self.wait_space(
            f"{instructions}\n\n{COLOR_KEY_GUIDE}\n\n按空格开始练习。",
            height=0.038,
        )

    def practice_mapping(self):
        self._show_key_practice_instructions(
            "看到屏幕中央的色块后，请按下对应颜色的键。"
        )
        seq = []
        while len(seq) < self.settings["N_PRAC1"]:
            seq += list(self.settings["KEYS"])
        seq = seq[: self.settings["N_PRAC1"]]
        self.rng.shuffle(seq)
        for ink in seq:
            self._practice_trial(ink, "", phase="prac1")

    def practice_color_word(self):
        self._show_key_practice_instructions(
            "请按字的颜色选键，忽略字的意思。\n例如，看到用绿色显示的「红」，请按 F。"
        )
        repeats = self.settings["PRAC2_REPEATS_PER_CELL"]
        words = self.settings["WORD"]
        trials = []
        for ink in self.settings["KEYS"]:
            trials.extend([(ink, words[ink])] * repeats)
            distractors = [
                words[color] for color in self.settings["KEYS"] if color != ink
            ]
            trials.extend(
                (ink, word) for word in self.rng.choices(distractors, k=repeats)
            )
        self.rng.shuffle(trials)
        for ink, word in trials:
            self._practice_trial(ink, word, phase="prac2")

    def _prepare_feedback_legend(self):
        points = self.settings["POINT_PER_CORRECT"]
        font = self.settings["FONT"]
        sides = (
            ("performance", "按表现计分", f"每答对一题得 {points} 分", -0.28),
            ("random", "随机计分", "系统随机给分，与本段作答无关", 0.28),
        )
        labels = [
            visual.TextStim(self.win, text, font=font, height=height, pos=(x, y))
            for _, label, detail, x in sides
            for text, height, y in ((label, 0.036, -0.15), (detail, 0.031, -0.22))
        ]
        labels.append(
            visual.TextStim(
                self.win,
                "按 → 或空格查看下一页指导语。",
                font=font,
                height=0.036,
                pos=(0, -0.35),
            )
        )

        def draw():
            for source, _, _, x in sides:
                self.feedback_icons.draw(source, center=(x, -0.045))
            for label in labels:
                label.draw()

        return draw

    def _prepare_slider_guide(self):
        stimuli = []

        def add_text(text, pos, *, height=0.036, color=(1, 1, 1)):
            stimuli.append(
                visual.TextStim(
                    self.win,
                    text,
                    font=self.settings["FONT"],
                    pos=pos,
                    height=height,
                    color=color,
                    wrapWidth=1.18,
                    alignText="center",
                )
            )

        # 预览沿用实际题干和端点，只用示意圆点表示滑块的位置。
        half_track = 0.24
        for kind, y, marker in (("efficacy", 0.235, -0.062), ("reward", 0.04, 0.067)):
            question, left, right = PROBE_QUESTIONS[kind]
            add_text(question, (0, y + 0.052), height=0.036)
            stimuli.extend(
                (
                    visual.Line(
                        self.win,
                        start=(-half_track, y),
                        end=(half_track, y),
                        lineColor=(1, 1, 1),
                        lineWidth=3,
                    ),
                    visual.Circle(
                        self.win,
                        radius=0.012,
                        pos=(marker, y),
                        fillColor=(1, 1, 1),
                        lineColor=None,
                    ),
                )
            )
            for text, x in ((left, -half_track), (right, half_track)):
                add_text(text, (x, y - 0.037), height=0.030, color=(0.85, 0.85, 0.85))

        stimuli.append(
            visual.Line(
                self.win,
                start=(-0.41, 0.145),
                end=(0.41, 0.145),
                lineColor=(-0.32, -0.32, -0.32),
                lineWidth=1,
            )
        )
        add_text(
            "请按你此刻的判断选择位置。\n"
            "用鼠标拖动圆点，也可以按 ← 或 → 调整位置。\n"
            "选好位置后，按空格确认。\n"
            "若圆点正好在你想选的位置，先移开再移回。",
            (0, -0.218),
        )
        add_text("按 ← 查看上一页指导语　　按空格开始练习", (0, -0.385))

        def draw():
            for stimulus in stimuli:
                stimulus.draw()

        return draw

    def _show_continuous_practice_instructions(self):
        scoring = (
            "请在每个区段的规定时间内连续作答。\n"
            "答完一题就继续做下一题。\n"
            "每个区段的作答时间可能不同。\n"
            "区段结束后，屏幕会显示本段得分。\n"
            "得分下方的图标会告诉你这一段是怎么计分的。"
        )
        # 显示第一页前准备图例和滑块预览，翻页时直接复用。
        draw_legend = self._prepare_feedback_legend()
        draw_sliders = self._prepare_slider_guide()
        while True:
            self.wait_space(
                scoring,
                height=0.036,
                pos=(0, 0.22),
                draw_extra=draw_legend,
                keys=("space", "right"),
            )
            key = self.wait_space(
                "有些区段显示积分后，会出现下图中的一道滑块题。",
                height=0.036,
                pos=(0, 0.395),
                draw_extra=draw_sliders,
                keys=("space", "left"),
            )
            if key == "space":
                return

    def practice_free_window(self):
        self._show_continuous_practice_instructions()
        probes = dict(practice_probes(self.settings))
        history = YokeWindow(self.settings["YOKE_WINDOW"])
        windows = self.settings["PRAC_WINDOWS"]
        for i, window in enumerate(windows):
            eff_type = "performance" if i % 2 == 0 else "random"
            self.run_interval(
                i,
                window,
                eff_type,
                phase="prac3",
                practice_yoke=history,
            )
            if i + 1 in probes:
                self.run_probe(probes[i + 1], after_interval=i, phase="prac3")
            # 最后一个区段由调用方随完成状态一起保存。
            if self.formal_run is not None and i + 1 < len(windows):
                self.save()

    # ------------------------------------------------------------------ 休息
    def show_break(self, done, total):
        self.wait_space(
            "现在可以休息，准备好后按空格继续。\n\n"
            f"已完成 {done} / {total} 个区段\n"
            f"已累计获得 {round(self.total_score)} 分",
            height=0.042,
        )

    # ------------------------------------------------------------------ 正式任务
    def _calibrate_score_pool(self):
        self.wait_space(
            "正式任务开始前，请先做一轮简短的连续作答，\n"
            "进入作答状态。\n\n"
            "这一轮不计入总分，屏幕也不会显示积分。\n"
            "请像正式任务一样，认真判断每个字的颜色，\n"
            "尽量又快又准地按键作答。\n\n"
            f"{COLOR_KEY_GUIDE}\n"
            "每个区段开始前会出现「+」。\n"
            "字出现后，请连续作答。\n\n"
            "按空格开始。",
            height=0.036,
        )
        task_rng = self.rng
        self.rng = self.calibration_rng
        try:
            for index, window in enumerate(self.settings["CALIBRATION_WINDOWS"]):
                row = self.run_interval(index, window, "", phase="calibration")
                self.yoke.add(row["正确数"], window)
        finally:
            self.rng = task_rng

    def run_main(self):
        self._calibrate_score_pool()
        schedule = self.main_schedule
        n = len(schedule.windows)
        points = self.settings["POINT_PER_CORRECT"]
        break_every = self.settings["BREAK_EVERY"]
        interval_summary = f"共 {n} 个区段"
        if break_every and n > break_every:
            interval_summary += "，期间会有休息"
        instructions = (
            "准备环节已完成。接下来是正式任务。\n\n"
            "请继续按字的颜色选键，尽量又快又准。\n"
            f"{COLOR_KEY_GUIDE}\n\n"
            "每段结束后，屏幕会显示本段得分。\n"
            "得分下方的图标会告诉你这一段是怎么计分的。\n"
            f"按表现计分时，每答对一题得 {points} 分。\n"
            "随机计分时，积分由系统抽取，与本段作答无关。\n\n"
            "有时会出现一道滑块题，请按你此刻的判断作答。\n\n"
            f"正式任务{interval_summary}。\n"
            "按空格开始正式任务。"
        )
        self.wait_space(instructions, height=0.036)
        if self.formal_run is not None:
            self.main_confirmed = True
            try:
                self.save()
            except (Exception, KeyboardInterrupt):
                self.main_confirmed = False
                raise

        for i, window in enumerate(schedule.windows):
            if break_every and i > 0 and i % break_every == 0:
                self.show_break(i, n)
            self.run_interval(i, window, eff_type=schedule.sources[i])
            if i in schedule.probes:
                self.run_probe(schedule.probes[i], after_interval=i)
            if i % 10 == 0:  # 每 10 区段落盘一次，防崩溃丢数据
                self.save()

    # ------------------------------------------------------------------ 主流程
    def run(self):
        # 主任务的首份快照包含确认状态和短练习数据，由整个目录一并发布。
        if self.formal_run is None or self.formal_run.stage != "main":
            self.save()
        practices = {
            "prac1": self.practice_mapping,
            "prac2": self.practice_color_word,
            "prac3": self.practice_free_window,
        }
        if self.formal_run is None:
            for stage in PRACTICE_STAGES:
                practices[stage]()
        elif self.formal_run.stage in practices:
            practices[self.formal_run.stage]()
            self.finish("completed")
            return
        self.run_main()
        self.finish("completed")
        self.wait_space(
            f"总计获得 {round(self.total_score)} 分\n\n感谢参与！按空格退出。",
            height=0.045,
        )
