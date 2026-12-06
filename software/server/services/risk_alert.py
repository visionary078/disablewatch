"""Local warning policy; no extra inference or promises of safe passage."""
import re

HAZARD_TERMS = ("台阶", "楼梯", "车辆", "汽车", "玻璃门", "窄通道", "包袋", "坑洞", "障碍", "明火", "浓烟", "积水")
HAZARD_PATTERN = "|".join(re.escape(term) for term in sorted(HAZARD_TERMS, key=len, reverse=True))
HAZARDS = re.compile(HAZARD_PATTERN)
NEGATED_HAZARDS = re.compile(
    r"(?:没有(?:看到|看见|见到|发现|检测到)?|没(?:有|看到|看见|见到|发现|检测到)|"
    r"未(?:发现|见|见到|看到|检测到)|无|并无|不存在)"
    r"\s*(?:任何|明显|可见|具体)?\s*(?:" + HAZARD_PATTERN + r")"
    r"(?:\s*(?:、|和|及|与)\s*(?:" + HAZARD_PATTERN + r"))*"
)
MOVE = re.compile(r"往[左右前后]|稍向[左右]|继续向前|可以.*(?:走|通行)|安全通过|直接前进")


def _positive_hazards_text(value):
    return NEGATED_HAZARDS.sub("", str(value or ""))


def apply_risk_alert(parsed):
    result = dict(parsed or {})
    speech = str(result.get("speech") or result.get("action") or "")
    raw = result.get("obstacles") or []
    if not isinstance(raw, list):
        raw = [raw]
    obstacles = []
    for item in raw:
        label = str(item or "").strip()
        if label in {"无", "没有"}:
            continue
        positive_label = _positive_hazards_text(label).strip(" ，,、和及与；;。")
        if not positive_label or (NEGATED_HAZARDS.search(label) and not HAZARDS.search(positive_label)):
            continue
        obstacles.append(positive_label[:12])
    description = "。".join(str(result.get(key) or "") for key in ("scene", "anchor", "speech"))
    positive = _positive_hazards_text(description)
    for hazard in HAZARDS.findall(positive):
        if hazard not in obstacles:
            obstacles.append(hazard)
    uncertain = result.get("confidence") == "low"
    danger = result.get("risk_level") == "high" or bool(HAZARDS.search(" ".join(obstacles)))
    if danger:
        warning = "注意，先停下。"
        if obstacles:
            warning += "画面里" + ("可能有" if uncertain else "有") + "、".join(obstacles[:2]) + "。"
        warning += "先用手杖确认。"
        result.update(risk_level="high", obstacles=obstacles, speech=warning, action=warning,
                      target_visible=False, target_match="absent", candidate_description="")
    elif uncertain or MOVE.search(speech):
        warning = "还没看清，先停下，用手杖确认。" if uncertain else "请先停下，用手杖确认周围。"
        result.update(speech=warning, action=warning, direction="未确定",
                      target_visible=False, target_match="absent", candidate_description="")
    return result
