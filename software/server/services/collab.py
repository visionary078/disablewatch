"""两个模型怎么接同一会话。第一句看图，忙的时候新的一句交给模型二。"""

CONFLICT_LINE = "注意，左右对不上，先停一下，用盲杖探一下。"


def select_route(primary_busy: bool, secondary_busy: bool, spoken: str, preferred: str = "model1") -> str:
    if not str(spoken or "").strip():
        return "drop" if primary_busy or secondary_busy else "model1"
    if primary_busy and secondary_busy:
        return "drop"
    if primary_busy:
        return "model2"
    if secondary_busy:
        return "model1"
    return preferred


def route_name(primary_busy: bool, spoken: str) -> str:
    if primary_busy and str(spoken or "").strip():
        return "model2"
    if primary_busy:
        return "drop"
    return "model1"


def speak_this_turn(route: str, turn: int, other_turn: int, conflict: bool) -> bool:
    """晚到、又不打架的那句不再念。打架时这一句改口让人停。"""
    if conflict:
        return True
    if turn and other_turn > turn:
        return False
    return True
