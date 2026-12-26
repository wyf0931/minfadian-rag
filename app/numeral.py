"""中文数字 ↔ 整数，以及条号直达识别。

条号识别分两套（务必区分，避免把正文里的普通数字当条号）：

- ``extract_all_article_nos``：**严格**只认「第X条」，用于回答正文的 G-04 白名单校验。
- ``extract_article_no``：**查询侧**宽松识别，供 ``search_articles`` 走条号直达：
  ``第510条`` / ``510条`` / ``五百一十条`` / ``第五百一十条`` / 纯数字 ``510``（需整句约束，
  避免把「510元」「510万」误判为条号）。
"""
from __future__ import annotations

import re

_CN_DIGIT = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNIT = {"十": 10, "百": 100, "千": 1000, "万": 10000}

_CN_NUM = "零〇一二两三四五六七八九十百千万"
# 阿拉伯数字或中文数字
_NUM = r"(?:[0-9]+|[" + _CN_NUM + r"]+)"

# 条号后紧跟这些量词/单位时，几乎不可能是条号（"510元""510万""510人"…）。
_UNIT_AFTER = ("元", "万", "块", "年", "月", "日", "人", "次", "％", "%",
               "米", "岁", "天", "个", "号", "楼")

# 句首/句尾允许出现的中英文标点（纯数字条号查询常见："510？"）
_PAD = r"[\s\u3000，。、；：？！“”‘’（）()\[\]【】《》…—\-·,.;:?!\"']*"
_LEAD = r"(?:请问|问一下|查一下|看看|告诉我)?"
_TAIL = r"(?:条|说了什么|是什么|的内容|内容|规定|讲了什么)?"


def cn_to_int(s: str) -> int | None:
    """把中文数字（如"五百一十"）或阿拉伯数字（"510"）转成 int。失败返回 None。"""
    s = s.strip()
    if not s:
        return None
    if s.isdigit():
        try:
            return int(s)
        except ValueError:
            return None
    total = 0
    section = 0
    number = 0
    seen = False
    for ch in s:
        if ch in _CN_DIGIT:
            number = _CN_DIGIT[ch]
            seen = True
        elif ch in _CN_UNIT:
            unit = _CN_UNIT[ch]
            seen = True
            if unit == 10000:
                section = (section + number) * unit
                total += section
                section = 0
            else:
                if number == 0:
                    number = 1
                section += number * unit
            number = 0
        else:
            return None
    if not seen:
        return None
    return total + section + number


# 严格：第X条（回答侧白名单校验唯一依据）
_ARTICLE_RE = re.compile(r"第\s*(" + _NUM + r")\s*条")
# 宽松：X条，且前面不是「第」/数字/中文数字，避免与严格式重复命中
_BARE_ARTICLE_RE = re.compile(r"(?<![第0-9" + _CN_NUM + r"])\s*(" + _NUM + r")\s*条")
# 整句仅一个数字（可带「条/内容」等尾缀）
_NUM_ONLY_RE = re.compile(
    r"^" + _PAD + _LEAD + r"\s*(" + _NUM + r")\s*" + _TAIL + _PAD + r"$"
)


def _is_unit_followed(text: str, end: int) -> bool:
    """数字后面紧跟计量单位 → 不是条号。"""
    rest = text[end:].lstrip(" ")
    return any(rest.startswith(u) for u in _UNIT_AFTER)


def extract_article_no(text: str) -> int | None:
    """查询侧条号识别：支持「第510条/510条/五百一十条/纯数字510」。

    返回条号（可能越界，由调用方判断范围）；识别不到返回 ``None``。
    """
    if not text:
        return None
    m = _ARTICLE_RE.search(text)
    if m:
        return cn_to_int(m.group(1))
    m = _BARE_ARTICLE_RE.search(text)
    if m and not _is_unit_followed(text, m.end()):
        return cn_to_int(m.group(1))
    m = _NUM_ONLY_RE.match(text)
    if m:
        return cn_to_int(m.group(1))
    return None


def iter_article_mentions(text: str) -> list[tuple[int, int, int]]:
    """提取文本中所有「第X条」出现位置：(条号, 起始下标, 结束下标)。

    与 ``extract_all_article_nos`` 同口径（仅严格式），但保留位置信息，供
    Grounding 区分"模型自己的引用"与"被引条文里的交叉引用"。
    """
    out: list[tuple[int, int, int]] = []
    for m in _ARTICLE_RE.finditer(text):
        n = cn_to_int(m.group(1))
        if n is not None:
            out.append((n, m.start(), m.end()))
    return out


def extract_all_article_nos(text: str) -> list[int]:
    """提取文本中所有「第X条」的条号（去重、保序）。仅严格式，用于回答侧校验。"""
    out: list[int] = []
    for m in _ARTICLE_RE.finditer(text):
        n = cn_to_int(m.group(1))
        if n is not None and n not in out:
            out.append(n)
    return out
