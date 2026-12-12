"""仅由会话记录和实测环境组装导出内容，不读设备或文件。"""

from statistics import mean

from .archive import SESSION_OWNER_FIELD, session_owner_tag
from .design import practice_probes
from .session_data import EXPORT_VERSION, parameter_hash, stimulus_counts


def _partition_trials(trials, intervals, status):
    """异常时，已呈现但区段未写完的试次只保留在元数据中。"""
    if status != "error":
        return trials, []
    saved = {(row["阶段"], row["区段"]) for row in intervals}
    linked, orphans = [], []
    for row in trials:
        phase = row["阶段"]
        if (
            phase in {"main", "prac3", "calibration"}
            and (phase, row["区段"]) not in saved
        ):
            orphans.append(row)
        else:
            linked.append(row)
    return linked, orphans


def _score_summary(intervals, status, total_score):
    main = [row for row in intervals if row["阶段"] == "main"]
    scored = [row for row in main if row["区段得分"] != ""]
    scores = [row["区段得分"] for row in scored]
    # 异常可能发生在加分之后、追加区段记录之前，只能按已记录的积分重算。
    return dict(
        区段数=len(scored),
        中断区段数=sum(bool(row["中断阶段"]) for row in main),
        完整区段数=sum(row["区段状态"] == "completed" for row in main),
        总分=round(sum(scores) if status == "error" else total_score, 1),
        平均每区段得分=round(mean(scores), 2) if scores else "",
        平均每区段试次数=round(mean(row["试次数"] for row in scored), 2)
        if scored
        else "",
    )


def _formal_metadata(session):
    run = session.formal_run
    if run is None:
        return {}
    fields = {}
    if run.batch_id is not None:
        fields["批次ID"] = run.batch_id
    fields[SESSION_OWNER_FIELD] = session_owner_tag(
        run.archive_owner, session.session_id
    )
    third_completed = run.stage == "main" or (
        run.stage == "prac3"
        and sum(
            row["阶段"] == "prac3" and row["区段状态"] == "completed"
            for row in session.rows_intervals
        )
        == len(session.settings["PRAC_WINDOWS"])
        and sum(row["阶段"] == "prac3" for row in session.rows_probes)
        == len(practice_probes(session.settings))
    )
    fields.update(
        计划采集场次=run.plan,
        采集阶段=run.stage,
        第三轮练习完成=third_completed,
        正式任务已确认=session.main_confirmed,
    )
    return fields


def prepare_snapshot(session, *, keyboard_backend, studio_environment=None):
    """只读会话数据；返回供同步写入的三张表和元数据，表内行沿用原记录。"""
    trials, orphans = _partition_trials(
        session.rows_trials, session.rows_intervals, session.session_status
    )
    tables = (
        ("intervals.csv", session.rows_intervals),
        ("trials.csv", trials),
        ("probes.csv", session.rows_probes),
    )
    # 孤立试次也已实际呈现，刺激计数必须按完整记录而非过滤后的 CSV 计算。
    main_trials = [row for row in session.rows_trials if row["阶段"] == "main"]
    settings = session.settings
    inks = tuple(settings["KEYS"])
    words = tuple(settings["WORD"].values())
    build = session.build_info
    package_kind = build.get("package_kind", "standalone") if build else "source"
    meta = dict(
        会话编号=session.session_id,
        导出版本=EXPORT_VERSION,
        RT单位="s",
        参数SHA256=parameter_hash(settings),
        被试编号=session.subj,
        运行模式=session.mode,
        会话状态=session.session_status,
        会话开始时间=session.started_at,
        会话结束时间=session.finished_at,
        序列分配方式=session.assignment,
        漂移方向=session.group,
        **_score_summary(
            session.rows_intervals, session.session_status, session.total_score
        ),
        滚动池平均正确数每秒=round(session.yoke.mean(), 4) if session.yoke.buf else "",
        正式调度=session.main_schedule.metadata(),
        每对一次得分=settings["POINT_PER_CORRECT"],
        窗口长度选项=list(settings["WINDOW_CHOICES"]),
        正式刺激呈现计数=stimulus_counts(main_trials, inks, words),
        正式刺激作答计数=stimulus_counts(
            (row for row in main_trials if row["反应键"]), inks, words
        ),
        版本=(
            f"stroop-efficacy-{package_kind}-{build['bundle_version']}"
            if build
            else "stroop-efficacy-dev"
        ),
        运行形态=package_kind,
        独立版构建信息=build or "",
        代码版本=session.code_commit,
        脚本SHA256=session.script_hash,
        模块SHA256=session.module_hashes,
        运行参数=settings,
        定时键盘后端=keyboard_backend,
        实测刷新率Hz=session.refresh_hz,
        出题估计帧长s=session.frame_period,
        **_formal_metadata(session),
    )
    if studio_environment is not None:
        meta["运行环境"] = studio_environment
    if orphans:
        meta["异常未关联试次"] = orphans
    return tables, meta
