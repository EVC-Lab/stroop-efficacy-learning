"""读取 Markdown 中按屏幕分组的参与者文案。"""

import re
from pathlib import Path


_PAGE = re.compile(r"^## ([^\n]+)\n\n```text\n(.*?)\n```$", re.MULTILINE | re.DOTALL)


def load_instructions(path):
    pages = {}
    for name, body in _PAGE.findall(path.read_text(encoding="utf-8-sig")):
        if name in pages or not body.strip():
            raise ValueError(f"指导语章节重复或内容为空：{name}")
        pages[name] = body
    if not pages:
        raise ValueError(f"指导语文件没有可读取的章节：{path}")
    return pages


_PAGES = load_instructions(Path(__file__).with_name("instructions.md"))


def instruction(name, **values):
    return _PAGES[name].format(**values)
