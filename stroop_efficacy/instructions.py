"""读取并校验 Markdown 中按屏幕分组的参与者文案。"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from string import Formatter


INSTRUCTIONS_RESOURCE = "stroop_efficacy/instructions.md"
PROBE_PAGES = {
    "efficacy": "效能题 · 题干和端点",
    "reward": "获分频率题 · 题干和端点",
}
_PAGE_FIELDS = {
    "按键提示": (),
    "练习一 · 颜色和按键": ("按键提示",),
    "练习二 · 判断字色": ("按键提示",),
    "练习三 · 计分指导语": (),
    "练习三 · 表现计分图例": ("每题积分",),
    "练习三 · 随机计分图例": (),
    "练习三 · 下一页": (),
    "练习三 · 滑块指导语": (),
    "练习三 · 滑块操作": ("确认提示",),
    "练习三 · 上一页或开始": (),
    **dict.fromkeys(PROBE_PAGES.values(), ()),
    "滑块确认提示": (),
    "正式任务 · 准备环节": ("按键提示",),
    "正式任务 · 开始确认": ("按键提示", "每题积分", "总区段", "休息提示"),
    "正式任务 · 有组块间休息时的提示": (),
    "组块间休息": ("已完成区段", "总区段", "累计积分"),
    "任务结束": ("累计积分",),
}
_FIXED_LINES = {
    "练习三 · 表现计分图例": 2,
    "练习三 · 随机计分图例": 2,
    **dict.fromkeys(PROBE_PAGES.values(), 3),
}
_HEADING = re.compile(r"^##[ \t]+(.+?)[ \t]*$", re.MULTILINE)
_CODE_BLOCK = re.compile(r"```text[ \t]*\n((?:(?![ \t]*```)[^\n]*\n)*)```")


@dataclass(frozen=True)
class Instructions:
    pages: dict[str, str]
    sha256: str

    def text(self, name, **values):
        return self.pages[name].format(
            按键提示=self.pages["按键提示"],
            确认提示=self.pages["滑块确认提示"],
            **values,
        )


def _check_fields(name, body):
    try:
        parts = list(Formatter().parse(body))
    except ValueError as exc:
        raise ValueError(f"指导语「{name}」的大括号格式有误。") from exc
    fields = {field for _, field, _, _ in parts if field is not None}
    expected = set(_PAGE_FIELDS.get(name, ()))
    if fields != expected or any(
        spec or conversion for _, _, spec, conversion in parts
    ):
        names = "、".join(sorted(expected)) or "无"
        raise ValueError(
            f"指导语「{name}」的占位符有误。该章节需要的占位符为 {names}。"
        )


def load_instructions(path=None):
    path = Path(__file__).with_name("instructions.md") if path is None else Path(path)
    try:
        raw = path.read_bytes()
        source = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"无法读取 UTF-8 指导语文件 {path}。{exc}") from exc

    chapters = _HEADING.split(source)
    pages = {}
    for name, contents in zip(chapters[1::2], chapters[2::2], strict=True):
        if name in pages:
            raise ValueError(f"指导语章节重复：「{name}」。")
        block = _CODE_BLOCK.fullmatch(contents.strip())
        if block is None:
            raise ValueError(f"指导语「{name}」须包含一个完整的 text 代码块。")
        body = block[1].removesuffix("\n")
        if not body.strip():
            raise ValueError(f"指导语「{name}」的代码块为空。")
        expected_lines = _FIXED_LINES.get(name)
        lines = body.splitlines()
        if expected_lines and (
            len(lines) != expected_lines or any(not line.strip() for line in lines)
        ):
            raise ValueError(f"指导语「{name}」须有 {expected_lines} 行文字。")
        _check_fields(name, body)
        pages[name] = body
    missing = _PAGE_FIELDS.keys() - pages.keys()
    if missing:
        names = "、".join(sorted(missing))
        raise ValueError(f"指导语文件缺少章节：{names}。")
    return Instructions(pages, hashlib.sha256(raw).hexdigest())


def verify_instruction_digest(hashes, actual):
    if hashes.get(INSTRUCTIONS_RESOURCE) != actual:
        raise ValueError("指导语文件的 SHA-256 与构建记录不一致。")
