"""Performance totals computed from one verified session snapshot."""

import csv
import math
from collections import defaultdict
from dataclasses import dataclass
from io import StringIO
from statistics import median


PHASES = ("prac1", "prac2", "prac3", "main")


@dataclass(frozen=True)
class TrialSummary:
    assessed: int
    correct: int
    unanswered: int
    median_correct_rt_ms: float | None

    @property
    def incorrect(self):
        return self.assessed - self.correct - self.unanswered


@dataclass(frozen=True)
class SessionSummary:
    trials: dict[str, TrialSummary]
    points: float | None
    settled_intervals: int


def _rows(data):
    return csv.DictReader(StringIO(data.decode("utf-8-sig"), newline=""))


def _finite_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _summarize_trials(rows):
    assessed = correct = unanswered = 0
    correct_rts = []
    for row in rows:
        status = row["response_status"]
        if status == "timeout":
            assessed += 1
            unanswered += 1
        elif status == "responded" and row["correct"] in ("0", "1"):
            assessed += 1
            if row["correct"] == "1":
                correct += 1
                rt = _finite_number(row["rt_s"])
                if rt is not None and rt >= 0:
                    correct_rts.append(rt)
    return TrialSummary(
        assessed,
        correct,
        unanswered,
        median(correct_rts) * 1000 if correct_rts else None,
    )


def summarize_session(files):
    trials_by_phase = defaultdict(list)
    for row in _rows(files["trials.csv"]):
        if row["phase"] in PHASES:
            trials_by_phase[row["phase"]].append(row)
    trials = {
        phase: _summarize_trials(trials_by_phase[phase])
        for phase in PHASES
        if phase in trials_by_phase
    }
    scores = [
        score
        for row in _rows(files["intervals.csv"])
        if row["phase"] == "main"
        and (score := _finite_number(row["interval_points"])) is not None
    ]
    return SessionSummary(trials, sum(scores) if scores else None, len(scores))
