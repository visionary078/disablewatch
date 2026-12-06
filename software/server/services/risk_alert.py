"""Local warning policy; no extra inference or promises of safe passage."""
import re

HAZARDS = re.compile(r"台阶|楼梯|车辆|汽车|玻璃门|窄通道|包袋|坑洞|障碍|明火|浓烟|积水")
MOVE = re.compile(r"往[左右前后]|稍向[左右]|继续向前|可以.*(?:走|通行)|安全通过|直接前进")


def apply_risk_alert(parsed):
    result = dict(parsed or {})
    speech = str(result.get("speech") or result.get("action") or "")
    raw = result.get("obstacles") or []
    if not isinstance(raw, list):
        raw = [raw]
    obstacles = [str(x)[:12] for x in raw if str(x) not in {"无", "没有"}]
    description = "。".join(str(result.get(key) or "") for key in ("scene", "anchor", "speech"))
    positive = "。".join(part for part in re.split(r"[。！？]", description) if not re.search(r"没有|没看到|未发现|未见|无障碍", part))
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
