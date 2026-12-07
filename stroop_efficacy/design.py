"""实验参数、效能和作答窗调度，以及随机计分的历史匹配。"""

from __future__ import annotations

from bisect import bisect_right
from collections import deque
from dataclasses import dataclass
from fractions import Fraction
from itertools import accumulate
from math import floor

from .study2_schedule import (
    RANDOM_FIRST_BLOCKS,
    SCHEDULE_VERSION,
    SOURCE_COMMIT,
    WINDOW_BLOCK,
)


# 两类滑块的题干和端点。练习与正式任务共用这一份文本，改动只在此处发生。
PROBE_QUESTIONS = {
    "efficacy": (
        "你觉得目前的得分在多大程度上取决于你的作答表现？",
        "完全不取决于作答表现",
        "完全取决于作答表现",
    ),
    "reward": (
        "你觉得自己目前获得积分的频率有多高？",
        "从不获得积分",
        "每段都获得积分",
    ),
}


# 练习滑块的题型顺序：先问效能，再问获奖频率。正式任务按调度交替，不依此顺序。
PRAC_PROBE_ORDER = ("efficacy", "reward")

CALIBRATION_WINDOWS = (2.0, 3.0, 4.0, 3.0, 2.0, 4.0, 3.0, 4.0, 2.0, 3.0)


def rgb255(r, g, b, alpha=None):
    """按 0–255 的直觉填色，内部换算成 PsychoPy 的 rgb（-1…1）。"""

    def conv(v):
        return max(-1.0, min(1.0, v / 127.5 - 1.0))

    out = (conv(r), conv(g), conv(b))
    return out if alpha is None else out + (alpha,)


# ==============================================================================
#  一、参数区
# ==============================================================================
CFG = {
    # ---------- 屏幕与文字 ----------
    "FULLSCR": True,  # 正式实验全屏；调试可改 False
    "BG_COLOR": rgb255(0, 0, 0),  # 纯黑背景
    "FONT": "Microsoft YaHei",  # 中文必须用中文字体（macOS 改 'PingFang SC'）
    "DEBUG_FAST": False,  # True = 缩短时长/区段数，仅用于跑通流程
    # ---------- 刺激材料与按键（沿用研究一的色词与映射）----------
    "KEYS": {"red": "d", "green": "f", "blue": "j", "yellow": "k"},
    "COLOR_RGB": {
        "red": (1.0, -1.0, -1.0),
        "green": (-1.0, 1.0, -1.0),
        "blue": (-1.0, -1.0, 1.0),
        "yellow": (1.0, 1.0, -1.0),
    },
    "WORD": {"red": "红", "green": "绿", "blue": "蓝", "yellow": "黄"},
    "WORD_HEIGHT": 0.11,
    "COND_RATIO": 0.50,  # 每题独立抽取一致或不一致
    # ---------- 时间参数（秒，2.2）----------
    "FIX_CHOICES": (1.0, 1.5, 2.0),  # 注视点随机 1000/1500/2000ms
    "WINDOW_CHOICES": (2.0, 3.0, 4.0),  # 正式顺序从 Study 2 日志重放
    "FB_DUR": 1.5,  # 区段反馈 1500ms
    "ISI_BETWEEN": 0.25,  # 题间空屏，以作者分析脚本的参数作开发基线
    "MIN_TRIAL_TIME": 0.35,  # 剩余可呈现时间不足时留空到截止
    # ---------- 区段构成（2.2）----------
    "N_INTERVALS": len(WINDOW_BLOCK) * len(RANDOM_FIRST_BLOCKS),
    "BREAK_EVERY": len(WINDOW_BLOCK),  # 本项目在观察到的组块边界休息；0=不休息
    # ---------- 连续计分与 yoking（2.2）----------
    "POINT_PER_CORRECT": 10,  # 每答对一次 +10 分
    "YOKE_WINDOW": 10,  # 保存最近十个已结算的表现段，初始值来自短练习。
    "CALIBRATION_WINDOWS": CALIBRATION_WINDOWS,
    # ---------- 主观探针（2.2）----------
    "SHOW_VAS_NUMBER": False,  # 量表上是否显示 0–100 数字（原文不显示）
    # ---------- 练习（原文未细写，按实验1的结构压缩）----------
    "N_PRAC1": 12,  # 四色按键各练 3 题
    "PRAC2_REPEATS_PER_CELL": 2,  # 每种墨色 × 一致性各 2 题
    "PRAC_TIMEOUT": 2.0,  # 练习单试次的作答上限
    "PRAC_WINDOWS": (2.0, 2.0, 3.0, 4.0, 4.0, 3.0),
    # 先体验两类计分，再练效能题。第二道题之后还有一个区段。
    "PRAC_PROBES": ((2, "efficacy"), (5, "reward")),
}


def run_settings(mode):
    """为一次登记生成独立的参数，快跑使用缩短的时长和区段数。"""
    settings = dict(CFG, DEBUG_FAST=mode == "quick")
    if settings["DEBUG_FAST"]:
        settings.update(
            N_INTERVALS=12,
            FULLSCR=False,
            BREAK_EVERY=0,
            FIX_CHOICES=(0.3,),
            WINDOW_CHOICES=(1.0,),
            FB_DUR=0.5,
            PRAC_WINDOWS=tuple(window / 2 for window in settings["PRAC_WINDOWS"]),
            CALIBRATION_WINDOWS=tuple(
                window / 2 for window in settings["CALIBRATION_WINDOWS"]
            ),
            PRAC_TIMEOUT=1.2,
        )
    return settings


# ==============================================================================
#  二、纯逻辑函数（与界面无关，方便校验）
# ==============================================================================
def practice_probes(settings=CFG):
    """返回第三轮练习各段反馈之后计划呈现的滑块，格式为 (区段号, 类型)。

    存档的 ``运行参数`` 经 JSON 往返后是列表，所以同时接受 list 和 tuple。
    计划须在练习区段内按顺序先效能后奖赏各一次。
    """
    plan = settings.get("PRAC_PROBES")
    if not isinstance(plan, (list, tuple)):
        raise ValueError("练习滑块的计划格式无法识别。")
    probes = []
    for item in plan:
        if (
            not isinstance(item, (list, tuple))
            or len(item) != 2
            or type(item[0]) is not int
            or not isinstance(item[1], str)
            or item[1] not in PROBE_QUESTIONS
        ):
            raise ValueError("练习滑块的计划格式无法识别。")
        probes.append((item[0], item[1]))

    windows = settings.get("PRAC_WINDOWS")
    positions = [interval for interval, _ in probes]
    if (
        not isinstance(windows, (list, tuple))
        or not probes
        or positions != sorted(set(positions))
        or positions[0] < 1
        or positions[-1] > len(windows)
        or tuple(kind for _, kind in probes) != PRAC_PROBE_ORDER
    ):
        raise ValueError("练习滑块须在练习区段内按顺序先效能后奖赏各练一次。")
    return tuple(probes)


@dataclass(frozen=True)
class MainSchedule:
    version: str
    sequence: str
    windows: tuple[float, ...]
    sources: tuple[str, ...]
    probes: dict[int, str]
    block_ends: tuple[int, ...]

    def block_number(self, interval_index):
        """返回正式调度中从 1 起算的组块编号。"""
        if not 0 <= interval_index < len(self.windows):
            raise ValueError("区段下标超出正式调度。")
        return bisect_right(self.block_ends, interval_index) + 1

    def metadata(self):
        """保留开跑前的完整调度，区段位置以 1 为起点。"""
        return dict(
            版本=self.version,
            来源提交=SOURCE_COMMIT,
            来源序列=self.sequence,
            效能概率来源="未取得作者逐段概率",
            窗长s=self.windows,
            计分来源=self.sources,
            组块末段=self.block_ends,
            探测题=[dict(区段=i + 1, 类型=kind) for i, kind in self.probes.items()],
        )


def make_main_schedule(performance_first, probe_rng, settings=CFG):
    """重放正式窗长和来源。探测题采用公开日志中的配额与交替规则。"""
    n = settings["N_INTERVALS"]
    flags = "".join(RANDOM_FIRST_BLOCKS)
    windows = WINDOW_BLOCK * len(RANDOM_FIRST_BLOCKS)
    fast = settings["DEBUG_FAST"]
    if n < 1 or n > len(flags) or (not fast and n != len(flags)):
        raise ValueError("正式调度须包含完整的 Study 2 区段，快跑可截短。")

    sequence = "B" if performance_first else "A"
    performance_flag = "0" if performance_first else "1"
    sources = tuple(
        "performance" if flag == performance_flag else "random" for flag in flags[:n]
    )
    kinds = (
        ("efficacy", "reward")
        if probe_rng.randrange(2) == 0
        else ("reward", "efficacy")
    )
    if fast:
        windows = (settings["WINDOW_CHOICES"][0],) * n
        gaps = [probe_rng.randint(2, 3) for _ in range(n // 2)]
        block_ends = (n,)
    else:
        gaps = [3, 4, 5] * 24
        probe_rng.shuffle(gaps)
        block_ends = tuple(range(len(WINDOW_BLOCK), n + 1, len(WINDOW_BLOCK)))
    probes = {
        end - 1: kinds[i % 2] for i, end in enumerate(accumulate(gaps)) if end <= n
    }
    version = SCHEDULE_VERSION + "-fast" if fast else SCHEDULE_VERSION
    return MainSchedule(version, sequence, windows, sources, probes, block_ends)


class YokeWindow:
    """按时间顺序保留区段的每秒正确题数。"""

    def __init__(self, n=None):
        self.buf = deque(maxlen=CFG["YOKE_WINDOW"] if n is None else n)

    def add(self, correct_count, window):
        self.buf.append(Fraction(correct_count) / Fraction(str(window)))

    def sample(self, window, rng):
        """抽取一种速率，换算为当前窗长下的整数题数，半题进一。"""
        rate = rng.choice(list(self.buf))
        return floor(rate * Fraction(str(window)) + Fraction(1, 2))

    def mean(self):
        return float(sum(self.buf) / len(self.buf))
