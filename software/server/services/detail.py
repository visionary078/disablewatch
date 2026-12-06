"""用户问到眼前这个东西的一项，才说那一项。问什么都行，认不出就告诉下一步。

保质期、价格、颜色只是问法的例子。软件看的是：有没有看到、读没读到、读到的像不像所问的那一项。
"""

import re
from typing import Any, Dict

from services.utterance import is_answer_question, object_location_target

FAMILIES = (
    ("保质期", re.compile(r"保质期|生产日期|到期|有效期")),
    ("价格", re.compile(r"多少钱|价格|价签|售价")),
    ("牌子", re.compile(r"牌子|品牌|什么牌")),
    ("配料", re.compile(r"配料|成分")),
    ("颜色", re.compile(r"什么色|颜色")),
    ("标签", re.compile(r"标签|上面写|写着什么|净含量|规格")),
)
NOT_DETAIL = re.compile(
    r"障碍|台阶|安全|危险|能不能走|路面|"
    r"天气|新闻|你好|谢谢|再见|怎么走|往左|往右|往哪|帮我找|找一下|在哪里|哪里有|看到了吗|找到了没|找到没"
)
QUESTION = re.compile(r"什么|哪|多少|是不是|有没有|怎么")
UNREADABLE = {"", "无", "没有", "看不清", "无法识别", "不清楚", "未知", "模糊"}
KNOWN_DIRECTIONS = {"左侧", "左前方", "正前方", "右前方", "右侧"}
FILLER = re.compile(r"^(请|帮我|帮忙|看看|看一下|问一下|告诉我|这个|那个|它|这包|这瓶)")


def detail_topic(text: str) -> str:
    spoken = str(text or "").strip()
    if not spoken:
        return ""
    if is_answer_question(spoken) and re.search(r"为什么|什么意思|怎么回事|什么原因|什么叫", spoken):
        return ""
    for name, pattern in FAMILIES:
        if pattern.search(spoken):
            return name
    if is_answer_question(spoken) or NOT_DETAIL.search(spoken) or object_location_target(spoken):
        return ""
    if re.search(r"找|买|拿", spoken) and not QUESTION.search(spoken):
        return ""
    pair = re.search(r"([\u4e00-\u9fff]{1,4})不\1", spoken)
    if pair:
        return pair.group(0)[:8]
    if re.search(r"(是|有|能).{0,6}吗$", spoken):
        pass
    elif not QUESTION.search(spoken):
        return ""
    cleaned = FILLER.sub("", spoken)
    cleaned = re.sub(r"(到哪天|呢|吗|啊|呀).*$", "", cleaned)
    cleaned = re.sub(r"[，,。？?！!\s]", "", cleaned).strip("的是")
    return cleaned[:8]


def detail_speech(topic: str, parsed: Dict[str, Any]) -> str:
    """每种认不出的结果都留下下一步，不把话停在「不知道」。"""
    asked = topic or "这项"
    data = parsed or {}
    reading = str(data.get("text_reading") or "").strip()
    direction = str(data.get("direction") or "")
    anchor = str(data.get("anchor") or "").strip()
    seen = direction in KNOWN_DIRECTIONS or bool(anchor)
    risk = str(data.get("risk_level") or "").lower()
    unsure = str(data.get("confidence") or "").lower() == "low"
    prefix = "注意。先停一下。" if risk == "high" else ""
    if not seen:
        body = f"还没看到要看的那一面。把那一面转到正前方，再问我{asked}。"
    elif reading in UNREADABLE:
        step = "只把要看的那一个留在正前方，再问我一次。" if unsure else "离近一点，或转一下，再问我一次。"
        body = f"{asked}没看清。{step}"
    elif not _answers(asked, reading):
        body = _mismatch(asked, reading)
    else:
        fact = reading[:40].strip("。 ")
        body = f"{fact}。" if asked in fact else f"{asked}是{fact}。"
    return prefix + body


def _mismatch(topic: str, reading: str) -> str:
    if _expects(topic) == "date":
        return f"这行不像{topic}。对准那一处再问我一次。"
    fact = reading[:24].strip("。 ")
    if fact:
        return f"看到的是{fact}。对准那一处再问我一次。"
    return f"{topic}没看清。对准那一处再问我一次。"


def _expects(topic: str) -> str:
    if re.search(r"期|日期", topic):
        return "date"
    if re.search(r"价|钱|多少", topic):
        return "number"
    if re.search(r"色", topic):
        return "color"
    if re.search(r"是不是|有没有|吗$", topic) or re.search(r"([\u4e00-\u9fff]{1,4})不\1", topic):
        return "yesno"
    return "text"


def _answers(topic: str, reading: str) -> bool:
    kind = _expects(topic)
    if kind == "date":
        return bool(re.search(r"\d|年|月|日", reading))
    if kind == "number":
        return bool(re.search(r"\d|元|角|分", reading))
    if kind == "color":
        return bool(reading) and not re.search(r"\d|年|月", reading)
    if kind == "yesno":
        return bool(re.search(r"是|不是|有|没有|对|不", reading))
    return len(reading) >= 2
