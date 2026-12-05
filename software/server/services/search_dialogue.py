"""寻找对话语料与状态规则：看见候选不等于用户已经找到。"""

import re

from services.reference import place_clause
from services.sensing import KNOWN_DIRECTIONS, LOCATE_INTENTS, object_found

# 同一人设贯穿开始、候选、纠正、完成和取消；可变事实只来自当前画面。
SEARCH_LINES = {
    "start": "帮你找{goal}。",
    "retry": "好，还没找到，我们继续找{goal}。",
    "missing": "还没看到{goal}，我继续帮你看。",
    "candidate": "看到{observation}{place}。是你要找的吗？",
    "confirmed": "好，{goal}找到了，这次寻找结束。我继续帮你看眼前。",
    "cancel": "好，这个不找了。",
}


def search_feedback(text, previous):
    """只在有寻找上下文时解释确认/纠正；问句不能当确认。"""
    if not previous or not previous.main_task or previous.intent not in LOCATE_INTENTS:
        return ""
    value = re.sub(r"[^\w\u4e00-\u9fff]", "", str(text or ""))
    goal = re.sub(r"^(?:我的|那个|这个)", "", previous.target or "")
    named = r"(?:我的|那个|这个)?" + re.escape(goal) if goal else r"(?!)"
    if re.fullmatch(r"(?:我)?(?:还是|仍然|还)?(?:没有|没)(?:有)?(?:找到|拿到)(?:" + named + r")?(?:呢|啊|呀)?", value):
        return "retry"
    if goal and re.fullmatch(named + r"(?:还是|仍然|还)?(?:没有|没)找到", value):
        return "retry"
    if re.fullmatch(r"(?:呃|嗯|唉)?(?:我)?(?:还是|仍然|还)?(?:没有|没|未)(?:有)?找到(?:呢|啊|呀)?", value):
        return "retry"
    if re.fullmatch(r"(?:不对|不是|不是这个|不是我要的|这不是我的|这不是我要的|找错了)(?:啊|呀|呢)?", value):
        return "reject"
    if goal and re.fullmatch(r"(?:这)?不是" + named, value):
        return "reject"
    if re.fullmatch(r"(?:你)?(?:找到(?:了)?(?:吗|没)|看到了吗|在哪(?:里)?|在哪里呢|有找到吗)", value):
        return "check"
    if re.fullmatch(r"(?:好|嗯|对)?(?:我)?(?:已经)?(?:拿到|找到了|拿到了|找到它了|找到这个了)(?:了|啊|啦)?", value):
        return "confirm"
    if getattr(previous, "candidate", False) and re.fullmatch(
        r"(?:对|是的|对的|就是这个|是这个|对就是这个|对是这个|是我要的|是我的|对是我的)", value
    ):
        return "confirm"
    if goal and getattr(previous, "candidate", False) and re.fullmatch(r"(?:对)?(?:这)?就是" + named, value):
        return "confirm"
    return ""


def has_candidate(parsed, intent):
    if not isinstance(parsed, dict) or intent not in LOCATE_INTENTS:
        return False
    if object_found(parsed, intent):
        return True
    return (parsed.get("candidate_visible") is True and bool(parsed.get("candidate_name"))
            and parsed.get("direction") in KNOWN_DIRECTIONS
            and parsed.get("confidence") in {"medium", "high"})


def candidate_speech(parsed, goal):
    name = str(parsed.get("candidate_name") or "").strip()
    # 没有具体观察名称时不拿用户的愿望填充图像证据。
    observation = name or ("疑似" + re.sub(r"^(?:我的|那个|这个)", "", goal))
    place = place_clause(parsed)
    line = SEARCH_LINES["candidate"].format(observation=observation, place=place)
    if name and parsed.get("target_visible") is not True:
        line = line.replace("。是你要找的吗？", f"。还不能确认是{goal}，是你要找的吗？")
    if parsed.get("risk_level") == "high":
        line = "注意，先停一下。" + line
    return line
