"""Format verified session summaries for the operator panel."""

from stroop_efficacy.formal_progress import STAGE_LABELS


def performance_lines(entry, stage, *, completed):
    summary = entry.summary
    if summary is None:
        return []

    lines = []
    if entry.snapshot == "previous":
        lines.append("下方指标来自上一份可恢复快照。")
    for phase, stats in summary.trials.items():
        label = "任务作答" if phase == "main" else STAGE_LABELS[phase]
        if not stats.assessed:
            lines.append(f"{label}  暂无可评估作答")
            continue
        line = (
            f"{label}  正确率 {stats.correct / stats.assessed:.1%}"
            f"（{stats.correct}/{stats.assessed}） · 错答 {stats.incorrect} · 超时未答 {stats.unanswered}"
        )
        if stats.median_correct_rt_ms is not None:
            line += f" · 正确反应时中位数 {stats.median_correct_rt_ms:.0f} ms"
        lines.append(line)

    if not summary.trials and stage in ("prac1", "prac2"):
        lines.append("本轮练习暂无可评估作答。")
    elif (
        stage == "main" and not entry.third_completed and "prac3" not in summary.trials
    ):
        lines.append(f"{STAGE_LABELS['prac3']}  暂无可评估作答")
    if summary.points is not None:
        total = (
            completed
            and entry.snapshot == "current"
            and entry.verified_status == "completed"
        )
        points_label = "总积分" if total else "已保存积分"
        lines.append(
            f"{points_label}  {summary.points:g} 分 · 已结算区段 {summary.settled_intervals}"
        )
    return lines
