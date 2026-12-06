"""眼镜闲聊的最近几轮。只接上一句，不记照片，也不写进 24 小时记要。"""

from collections import OrderedDict
import time
from typing import List, Optional

MAX_TURNS = 5
MAX_SESSIONS = 512
TURN_TTL_S = 10 * 60


class ChatTurnStore:
    def __init__(self):
        self._rows: OrderedDict = OrderedDict()

    def recent(self, session_id: str, now: Optional[float] = None, exclude_turn: Optional[int] = None) -> List[dict]:
        row = self._fresh(session_id, now)
        if not row:
            return []
        return [dict(item) for item in row["turns"] if exclude_turn is None or item.get("turn") != exclude_turn]

    def begin(self, session_id: str, user: str, turn: int) -> None:
        sid = str(session_id or "").strip()
        row = self._fresh(sid, None) or {"updated": time.time(), "turns": []}
        row["turns"].append({"role": "user", "text": str(user).strip()[:120], "turn": turn})
        row["turns"] = row["turns"][-MAX_TURNS * 2:]
        row["updated"] = time.time()
        self._rows[sid] = row
        self._rows.move_to_end(sid)
        self._sweep(row["updated"])

    def complete(self, session_id: str, assistant: str, turn: int) -> None:
        row = self._fresh(session_id, None)
        if not row:
            return
        for index, item in enumerate(row["turns"]):
            if item.get("turn") == turn and item["role"] == "user":
                row["turns"].insert(index + 1, {"role": "assistant", "text": str(assistant)[:200], "turn": turn})
                row["turns"] = row["turns"][-MAX_TURNS * 2:]
                row["updated"] = time.time()
                return

    def append(self, session_id: str, user: str, assistant: str, now: Optional[float] = None) -> None:
        sid = str(session_id or "").strip()
        spoken = str(user or "").strip()[:80]
        reply = str(assistant or "").strip()[:72]
        if not sid or not spoken or not reply:
            return
        clock = time.time() if now is None else float(now)
        row = self._fresh(sid, clock) or {"updated": clock, "turns": []}
        row["turns"].append({"role": "user", "text": spoken})
        row["turns"].append({"role": "assistant", "text": reply})
        row["turns"] = row["turns"][-MAX_TURNS * 2 :]
        row["updated"] = clock
        self._rows[sid] = row
        self._rows.move_to_end(sid)
        self._sweep(clock)

    def _sweep(self, now: float) -> None:
        expired = [k for k, v in self._rows.items() if now - float(v.get("updated") or 0) > TURN_TTL_S]
        for k in expired:
            self._rows.pop(k, None)
        while len(self._rows) > MAX_SESSIONS:
            self._rows.popitem(last=False)

    def _fresh(self, session_id: str, now: Optional[float]):
        sid = str(session_id or "").strip()
        row = self._rows.get(sid)
        if not row:
            return None
        clock = time.time() if now is None else float(now)
        if clock - float(row.get("updated") or 0) > TURN_TTL_S:
            self._rows.pop(sid, None)
            return None
        return row
