"""用户用意。有模型回复时以模型为准，模型没说出结果时才退回关键词。"""

import json
import re

from services.long_memory import is_cancel
from services.task_memory import detect_intent, intent_label, looks_like_product_request

MODEL_INTENTS = (
    ("ask_past", ("问以前",)),
    ("stop", ("先停下",)),
    ("guide_way", ("指路",)),
    ("find_product", ("找东西",)),
    ("read_price", ("看价格",)),
    ("avoid_obstacle", ("看障碍",)),
    ("find_entrance", ("找入口",)),
    ("find_cashier", ("找收银台",)),
)
TASK_INTENTS = {
    "find_product",
    "guide_way",
    "find_entrance",
    "find_cashier",
    "read_price",
    "avoid_obstacle",
}
SPECIAL_LABELS = {
    "ask_past": "问以前",
    "stop": "先停下",
    "": "闲聊",
}
CHAT_RE = re.compile(
    r"天气|气温|下雨|降温|新闻|大事|热点|头条|发生了什么|今天有什么|"
    r"你好|谢谢|再见|聊天|吃了吗|在干嘛|辛苦了"
)
LIVE_INFO_RE = re.compile(r"天气|气温|下雨|降温|新闻|大事|热点|头条|发生了什么|今天有什么")
STALE_RE = re.compile(r"现在|最新|刚刚|实时|今天")
ANSWER_RE = re.compile(r"为什么|什么意思|怎么回事|是什么|怎么办|啥意思|什么原因|什么叫")
KEEP_TASK_RE = re.compile(r"怎么走|帮我找|带我去|往哪|我要找")
SHORT_FOLLOW_RE = re.compile(r"^(那|还有|然后|为什么|怎么|明天|后天|那里|那边).{0,12}$")
DAY_SUMMARY_RE = re.compile(
    r"今天发生了什么|刚才发生了什么|有没有发生什么|发生什么事|"
    r"帮我总结|总结一下|今天怎么样|今天有什么事|刚才有什么事|这一天"
)
NEWS_RE = re.compile(r"新闻|大事|热点|头条")
OBJECT_LOCATION_RE = re.compile(
    r"^(?:请|帮我|告诉我|帮我看看|我想知道)*"
    r"(?P<target>[^，。！？?,\s]{1,12}?)(?:放|摆)?(?:在|到)(?:哪里|哪儿|哪边|哪侧|哪)"
    r"[了呢啊呀吗。！？?]*$"
)


def object_location_target(text: str) -> str:
    match = OBJECT_LOCATION_RE.fullmatch(str(text or "").strip())
    if not match:
        return ""
    target = match.group("target")
    if re.search(r"^(?:我|我们|你|他|她|它|这里|现在|下一步|应该)|怎么|往|走|去|多少|什么|天气|新闻", target):
        return ""
    return target


def is_day_summary(text: str) -> bool:
    """问的是自己这 24 小时，不是新闻。"""
    spoken = str(text or "")
    if NEWS_RE.search(spoken):
        return False
    return bool(DAY_SUMMARY_RE.search(spoken))


def is_answer_question(text: str) -> bool:
    """问原因、意思、怎么回事。怎么走和帮我找仍是任务。"""
    spoken = str(text or "")
    if KEEP_TASK_RE.search(spoken):
        return False
    return bool(ANSWER_RE.search(spoken))


def needs_live_info(text: str, history=None) -> bool:
    """天气、新闻和会过时的事实要联网。讲原因本身不强制查。"""
    if is_day_summary(text):
        return False
    spoken = str(text or "")
    if LIVE_INFO_RE.search(spoken) or STALE_RE.search(spoken):
        return True
    if history and SHORT_FOLLOW_RE.match(spoken.strip()):
        for item in reversed(list(history or [])):
            if not isinstance(item, dict) or item.get("role") != "user":
                continue
            return needs_live_info(str(item.get("text") or ""))
    return False


def live_query(text: str, history=None) -> str:
    spoken = str(text or "").strip()
    if not history or not SHORT_FOLLOW_RE.match(spoken):
        return spoken[:80]
    for item in reversed(list(history or [])):
        if isinstance(item, dict) and item.get("role") == "user":
            previous = str(item.get("text") or "").strip()
            if previous:
                return f"{previous} {spoken}"[:80]
            break
    return spoken[:80]


def understand_speech(text: str, model_text: str = "") -> dict:
    spoken = str(text or "").replace("\n", " ").strip()
    if not spoken:
        return _pack("", "rule", "", "")
    if is_cancel(spoken):
        return _pack("stop", "rule", "", "不找了")
    if is_day_summary(spoken):
        return _pack("", "rule", "", "问今天发生了什么")
    mapped, target, summary, model_kind = _parse_model(model_text)
    if model_kind == "chat":
        return _pack(mapped if mapped in {"ask_past", "stop"} else "", "model", target, summary)
    if mapped:
        return _pack(mapped, "model", target, summary)
    if is_answer_question(spoken):
        return _pack("", "rule", "", "")
    if LIVE_INFO_RE.search(spoken):
        return _pack("", "rule", "", "")
    ruled = detect_intent(spoken)
    if ruled in TASK_INTENTS:
        return _pack(ruled, "rule", "", "")
    if CHAT_RE.search(spoken):
        return _pack("", "rule", "", "")
    target = object_location_target(spoken)
    if target:
        return _pack("find_product", "rule", target, "")
    if not ruled and looks_like_product_request(spoken):
        ruled = "find_product"
    return _pack(ruled, "rule", "", "")


def has_explicit_intent(text: str) -> bool:
    """Skip a remote classification only for complete, unambiguous commands."""
    spoken = str(text or "").strip().rstrip("。！!？?")
    if is_cancel(spoken) or spoken in {"你好", "谢谢", "再见", "你在吗", "在吗"}:
        return True
    if re.fullmatch(r"(?:前面|眼前|这里|路面)(?:有|有没有|是否有)(?:障碍|台阶|危险)(?:吗|么|呢)?", spoken):
        return True
    if ANSWER_RE.search(spoken) or LIVE_INFO_RE.search(spoken) or re.search(r"不是|不想|不要|别|如果|假如|药|刀|烫|漏电|受伤|安全|危险|马路|车辆", spoken):
        return False
    return bool(re.match(r"^(?:请|麻烦)?(?:帮我|给我|我要|我想)?(?:找|寻找|看看|看一下|读一下).{1,20}$", spoken))


def _pack(intent: str, source: str, target: str, summary: str) -> dict:
    kind = "task" if intent in TASK_INTENTS else "chat"
    return {
        "intent": intent,
        "kind": kind,
        "label": SPECIAL_LABELS.get(intent) or intent_label(intent),
        "source": source,
        "target": target,
        "summary": summary,
    }


def _parse_model(model_text: str):
    raw = str(model_text or "").strip()
    if not raw:
        return "", "", "", ""
    data = {}
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        try:
            loaded = json.loads(raw[start : end + 1])
        except json.JSONDecodeError:
            loaded = {}
        if isinstance(loaded, dict):
            data = loaded
    intent_word = str(data.get("intent") or raw)
    target = str(data.get("target") or "").strip()[:24]
    summary = str(data.get("summary") or "").strip()[:40]
    kind_word = str(data.get("kind") or "")
    model_kind = "chat" if kind_word in {"chat", "闲聊"} else ""
    if not model_kind and "其他" in intent_word:
        model_kind = "chat"
    for intent, hints in MODEL_INTENTS:
        if any(hint in intent_word for hint in hints):
            return intent, target, summary, model_kind
    return "", target, summary, model_kind
