"""Assemble export data without reading devices or files."""

from statistics import mean

from .archive import SESSION_OWNER_FIELD, session_owner_tag
from .design import practice_probes
from .session_data import export_orphan_trial, parameter_hash, stimulus_counts


def _partition_trials(trials, intervals, status):
    """Keep presented trials without a saved interval in error metadata."""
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
    # An exception may occur after scoring but before the interval is recorded.
    return dict(
        scored_interval_count=len(scored),
        interrupted_interval_count=sum(bool(row["中断阶段"]) for row in main),
        completed_interval_count=sum(row["区段状态"] == "completed" for row in main),
        total_points=round(sum(scores) if status == "error" else total_score, 1),
        mean_points_per_scored_interval=round(mean(scores), 2) if scores else "",
        mean_trials_per_scored_interval=round(mean(row["试次数"] for row in scored), 2)
        if scored
        else "",
    )


def _formal_metadata(session):
    run = session.formal_run
    if run is None:
        return {}
    fields = {}
    if run.batch_id is not None:
        fields["batch_id"] = run.batch_id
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
        plan_index=run.plan,
        stage=run.stage,
        third_practice_completed=third_completed,
        main_confirmed=session.main_confirmed,
    )
    return fields


def _module_digests(hashes):
    return [dict(path=path, sha256=digest) for path, digest in sorted(hashes.items())]


def _build_metadata(build):
    if not build:
        return ""
    info = dict(build)
    if "module_sha256" in info:
        info["module_sha256"] = _module_digests(info["module_sha256"])
    return info


def prepare_snapshot(session, *, keyboard_backend, studio_environment=None):
    """Return the three unmodified runtime tables and their export metadata."""
    trials, orphans = _partition_trials(
        session.rows_trials, session.rows_intervals, session.session_status
    )
    tables = (
        ("intervals.csv", session.rows_intervals),
        ("trials.csv", trials),
        ("probes.csv", session.rows_probes),
    )
    # Count all presented stimuli, including trials kept only in metadata.
    main_trials = [row for row in session.rows_trials if row["阶段"] == "main"]
    settings = session.settings
    inks = tuple(settings["KEYS"])
    words = settings["WORD"]
    exported_settings = {key.lower(): value for key, value in settings.items()}
    build = session.build_info
    package_kind = build.get("package_kind", "standalone") if build else "source"
    meta = dict(
        session_id=session.session_id,
        rt_unit="s",
        settings_sha256=parameter_hash(exported_settings),
        participant_code=session.subj,
        run_mode=session.mode,
        session_status=session.session_status,
        started_at=session.started_at,
        finished_at=session.finished_at,
        sequence_assignment=session.assignment,
        sequence_group=session.main_schedule.sequence,
        **_score_summary(
            session.rows_intervals, session.session_status, session.total_score
        ),
        yoke_mean_correct_per_s=round(session.yoke.mean(), 4)
        if session.yoke.buf
        else "",
        main_schedule=session.main_schedule.metadata(),
        points_per_correct=settings["POINT_PER_CORRECT"],
        response_window_options_s=list(settings["WINDOW_CHOICES"]),
        main_stimulus_presented_counts=stimulus_counts(main_trials, inks, words),
        main_stimulus_responded_counts=stimulus_counts(
            (row for row in main_trials if row["反应键"]), inks, words
        ),
        app_version=(
            f"stroop-efficacy-{package_kind}-{build['bundle_version']}"
            if build
            else "stroop-efficacy-dev"
        ),
        package_kind=package_kind,
        build_info=_build_metadata(build),
        code_commit=session.code_commit,
        entrypoint_sha256=session.script_hash,
        module_sha256=_module_digests(session.module_hashes),
        settings=exported_settings,
        keyboard_backend=keyboard_backend,
        refresh_hz=session.refresh_hz,
        frame_period_s=session.frame_period,
        **_formal_metadata(session),
    )
    if studio_environment is not None:
        meta["runtime_environment"] = studio_environment
    if orphans:
        meta["orphan_trials"] = [
            export_orphan_trial(row, session.main_schedule.sequence) for row in orphans
        ]
    return tables, meta
