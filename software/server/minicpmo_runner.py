import json
import re
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional

from model_api import (
    ModelConfigurationError,
    ModelGateway,
    load_model_gateway,
)
from prompts import (
    ALLOWED_CONFIDENCE_LEVELS,
    ALLOWED_DIRECTIONS,
    ALLOWED_RISK_LEVELS,
    build_accessibility_prompt,
)
from services.detail import detail_speech
from services.search_dialogue import SEARCH_LINES, candidate_speech, has_candidate
from services.fusion import direction_from_text, is_uncertain_speech
from services.reference import ROW_LEVELS, choose_reference, clean_anchor, limit_form, place_clause
from services.task_memory import detect_intent, is_thing_name, speech_goal, _product_target
from services.utterance import live_query, needs_live_info
from services.web_search import search_snippets


def prior_user_lines(history) -> bool:
    for item in history or []:
        if isinstance(item, dict) and item.get("role") == "user" and str(item.get("text") or "").strip():
            return True
    return False


ALLOWED_DISTANCE_BANDS = {"半臂", "一臂", "一臂内", "较近", "较远", "无法判断"}
DISTANCE_BAND_HINTS = {
    "半臂": "刚好半臂。",
    "一臂": "一臂远。",
    "一臂内": "一臂远。",
    "较近": "较近。",
    "较远": "较远。",
}

ALLOWED_INTENTS = {
    "find_entrance",
    "find_product",
    "read_price",
    "find_cashier",
    "avoid_obstacle",
    "general_help",
}
ALLOWED_PROXIMITY = {"较近", "较远", "已接近", "无法判断"}
PRECISE_DISTANCE_PATTERN = re.compile(
    r"(?:约|大约|距离|还有|向前|向左|向右)?\s*[零一二两三四五六七八九十百\d.]+\s*(?:米|厘米|cm|步|度)",
    re.IGNORECASE,
)


@dataclass
class InferenceResult:
    answer: str
    latency_ms: int
    parsed: Optional[Dict[str, Any]] = None
    raw_answer: str = ""
    status: str = "ok"
    error: str = ""
    load_time_ms: int = 0
    profile: str = ""
    model: str = ""
    usage: Dict[str, Any] = field(default_factory=dict)


class MiniCPMOAccessibilityRunner:
    """Accessibility business runner backed exclusively by remote model APIs.

    The historical class name is kept so existing imports continue to work.
    It no longer imports or loads MiniCPM, torch, transformers, CUDA, or NPU.
    """

    def __init__(
        self,
        model_path: str = "",
        device: str = "remote-api",
        dtype: str = "",
        init_audio: bool = False,
        init_tts: bool = False,
        mock: bool = False,
        backend: str = "api",
        api_url: str = "",
        api_key: str = "",
        api_key_env: str = "MODEL_API_KEY",
        model_name: str = "",
        config_path: str = "",
        profile: str = "",
        timeout: Optional[int] = None,
    ) -> None:
        # model_path/dtype/init_* are accepted only for source compatibility.
        del model_path, dtype, init_audio, init_tts
        if backend not in {"api", "openai_compatible", "mock"}:
            raise ModelConfigurationError(
                "当前独立版只支持远程 API。请使用 --backend api，"
                "或把本地模型部署为 OpenAI 兼容接口后再连接。"
            )
        self.device = "remote-api"
        self.mock = mock or backend == "mock"
        self.backend = "mock" if self.mock else "api"
        self.config_path = config_path
        self.requested_profile = profile
        self.api_url_override = api_url
        self.api_key = api_key
        self.api_key_env = api_key_env
        self.model_name_override = model_name
        self.timeout = timeout
        self.gateway: Optional[ModelGateway] = None
        self.load_time_ms = 0
        self.last_error = ""
        self.last_profile = ""
        self.last_model = ""

    def load(self) -> None:
        if self.mock or self.gateway is not None:
            return
        started = time.perf_counter()
        try:
            self.gateway = load_model_gateway(
                config_path=self.config_path,
                default_profile=self.requested_profile,
                api_url=self.api_url_override,
                api_key=self.api_key,
                api_key_env=self.api_key_env,
                model=self.model_name_override,
                timeout=self.timeout,
            )
            self.load_time_ms = int((time.perf_counter() - started) * 1000)
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            self.gateway = None
            raise RuntimeError(f"模型 API 配置加载失败：{self.last_error}") from exc

    @property
    def default_profile(self) -> str:
        if self.mock:
            return "mock"
        if self.gateway is None:
            self.load()
        return self.gateway.default_profile if self.gateway else ""

    def available_profiles(self) -> Dict[str, Dict[str, Any]]:
        if self.mock:
            return {"mock": {"name": "mock", "label": "Mock 演示", "model": "mock"}}
        if self.gateway is None:
            self.load()
        return self.gateway.public_profiles() if self.gateway else {}

    def classify_utterance(self, text: str) -> str:
        spoken = str(text or "").strip()
        if not spoken or self.mock:
            return ""
        if self.gateway is None:
            try:
                self.load()
            except Exception:
                return ""
        if self.gateway is None:
            return ""
        prompt = (
            "根据用户这句话判断用意。只输出一行 JSON，不要解释。\n"
            '{"kind":"task|chat","intent":"找东西|指路|看价格|看障碍|问以前|先停下|其他",'
            '"target":"短目标或空","summary":"一句口语","safety_related":false}\n'
            "task 只用于找东西、指路、看价格、看障碍。问好、解释、为什么、什么意思、天气、新闻、今天发生的事是 chat。\n"
            "指路是问往哪边走、出入口或收银台在哪一侧，不是过马路。\n"
            "涉及移动、交通、障碍、药品、火电、受伤等人身安全建议时，safety_related 必须为 true；普通闲聊为 false。\n"
            f"用户说：{spoken[:80]}"
        )
        try:
            reply = self.gateway.complete_text(prompt, timeout=6)
        except Exception:
            return ""
        return str(reply.text or "").strip()

    def chat_reply(self, text: str, history=None, notes: str = "") -> str:
        spoken = str(text or "").strip()
        if not spoken:
            return "我在听。你要找东西，或者问往哪边走，直接说就行。"
        live = needs_live_info(spoken, history)
        note = str(notes or "").strip()
        snippets: List[str] = []
        if note:
            snippets = [note[:80]]
        elif live and (self.mock or not self._search_ready()):
            snippets = search_snippets(live_query(spoken, history))
        if not self.mock and self.gateway is None:
            try:
                self.load()
            except Exception:
                self.gateway = None
        if self.mock or self.gateway is None:
            if snippets:
                return f"我查过了。{snippets[0]}"
            if live and not prior_user_lines(history):
                return "我没查到最新的消息。你要找东西或问路，直接说就行。"
            return "我在听。你要找东西，或者问往哪边走，直接说就行。"
        if live and not snippets and not self._search_ready() and not prior_user_lines(history):
            return "我没查到最新的消息。你要找东西或问路，直接说就行。"
        prior = []
        for item in history or []:
            if not isinstance(item, dict):
                continue
            line = str(item.get("text") or "").strip()[:72]
            if not line:
                continue
            role = "助手" if item.get("role") == "assistant" else "用户"
            prior.append(f"{role}：{line}")
        prior_block = ""
        if prior:
            prior_block = "刚才的对话，只用来接上一句，不要复述：\n" + "\n".join(prior[-10:]) + "\n"
        evidence = ""
        if snippets:
            evidence = "这次查到的话，只能根据这些说，不要另编：\n" + "\n".join(
                f"- {line}" for line in snippets
            ) + "\n"
        elif live:
            evidence = "这次没有查到新的结果。不要编天气、新闻或刚发生的事。可以接着上一句说没查到。\n"
        prompt = (
            "你是视障使用者身边的人，正在答疑。不要像播报，也不要像填表。\n"
            f"今天是 {date.today().isoformat()}。\n"
            "问原因、什么意思、怎么回事，用两句口语答，一句只讲一个原因，讲完就停。\n"
            "天气、新闻、现在、今天、最新，只根据查到的话回答。这24小时自己的记要不在这里。\n"
            "顺着上一句答。用户纠正你时，先承认，再改这一点，不要重新开场。\n"
            "不要念网址，不要编画面，不要说正在找，不要说米、厘米、毫米或步数，不要建议过马路。\n"
            "查不到就说没查到，不要编。\n"
            f"{evidence}{prior_block}用户说：{spoken[:80]}"
        )
        try:
            reply = self.gateway.complete_chat(prompt, web_search=live and self._search_ready(), timeout=20)
        except Exception:
            if live:
                return "我没查到最新的消息。你要找东西或问路，直接说就行。"
            return "我在听。你要找东西，或者问往哪边走，直接说就行。"
        cleaned = _speakable_chat(str(reply.text or ""))
        if cleaned:
            return cleaned
        if live:
            return "我没查到最新的消息。你要找东西或问路，直接说就行。"
        return "我在听。你要找东西，或者问往哪边走，直接说就行。"

    def _search_ready(self) -> bool:
        profile_of = getattr(self.gateway, "_text_profile", None)
        if profile_of is None:
            return False
        try:
            profile = profile_of()
        except Exception:
            return False
        return "mimo" in str(getattr(profile, "model", "") or "").lower()

    def reply_from_notes(self, question: str, memories: List[str]) -> str:
        """只根据检索到的记要回答。没有记要就不编。"""
        lines = [str(item).strip() for item in memories or [] if str(item).strip()][:8]
        if not lines:
            return "这24小时里还没记下这件事。"
        if self.mock or self.gateway is None:
            return ("根据这24小时的记要，" + "；".join(lines[:3]) + "。")[:120]
        prompt = (
            "你是手机记要助手。只能使用下面这些24小时内的记要。\n"
            "记要里没有的，直接说没记下。不要编，不要查新闻，不要找东西。\n"
            "用两句短话。\n\n"
            + "\n".join(f"- {line[:80]}" for line in lines)
            + f"\n\n用户问：{str(question or '').strip()[:120]}"
        )
        try:
            reply = self.gateway.complete_chat(prompt, web_search=False, timeout=20)
        except Exception:
            return "记要暂时问不了。请再说一次。"
        cleaned = _speakable_chat(str(reply.text or ""))
        return cleaned or "这24小时里还没记下这件事。"

    def infer_image(
        self,
        image_path: str,
        question: str,
        json_output: bool = True,
        model_profile: str = "",
        model_override: str = "",
        mode: str = "precise",
        distance_band: str = "",
        extra_prompt: str = "",
    ) -> InferenceResult:
        if self.mock:
            parsed = normalize_result(_mock_vision_result(question, extra_prompt))
            parsed["speech"] = ""
            parsed["action"] = ""
            parsed = apply_distance_band(parsed, distance_band)
            answer = json.dumps(parsed, ensure_ascii=False)
            return InferenceResult(
                answer=answer,
                raw_answer=answer,
                parsed=parsed,
                latency_ms=0,
                profile="mock",
                model="mock",
            )

        if self.gateway is None:
            self.load()

        started = time.perf_counter()
        try:
            prompt = build_accessibility_prompt(
                question,
                json_output=json_output,
                mode=mode,
                extra_prompt=extra_prompt,
            )
            remote = self.gateway.complete(
                image_path=image_path,
                prompt=prompt,
                profile_name=model_profile,
                model_override=model_override,
                max_tokens=320 if mode == "watch" else (512 if mode == "live" else 0),
            )
            self.last_profile = remote.profile
            self.last_model = remote.model
            raw_answer = remote.text
            parsed_raw = try_parse_json(raw_answer)
            parsed = normalize_result(parsed_raw) if parsed_raw else None
            if mode == "watch" and parsed and any(term in str(parsed.get("speech") or "") for term in ("一句不超过", "字段说明", "填写实际观察")):
                parsed.update(speech="画面不清楚，先停下确认。", action="画面不清楚，先停下确认。",
                              direction="未确定", confidence="low", risk_level="high", target_visible=False)
            if parsed:
                parsed = apply_distance_band(parsed, distance_band)
            answer = json.dumps(parsed, ensure_ascii=False) if parsed else raw_answer
            return InferenceResult(
                answer=answer,
                raw_answer=raw_answer,
                parsed=parsed,
                latency_ms=int((time.perf_counter() - started) * 1000),
                status="ok" if parsed else "unparsed",
                load_time_ms=self.load_time_ms,
                profile=remote.profile,
                model=remote.model,
                usage=remote.usage,
            )
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            self.last_error = error
            return InferenceResult(
                answer="远程模型调用失败，请检查 API 地址、密钥、模型名称或网络连接。",
                latency_ms=int((time.perf_counter() - started) * 1000),
                status="error",
                error=error,
                load_time_ms=self.load_time_ms,
                profile=model_profile or self.requested_profile,
                model=model_override,
            )

    def status(self) -> Dict[str, Any]:
        profiles: Dict[str, Dict[str, Any]] = {}
        default_profile = "mock"
        loaded = self.mock
        if not self.mock:
            try:
                profiles = self.available_profiles()
                default_profile = self.default_profile
                loaded = self.gateway is not None
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
        return {
            "backend": self.backend,
            "device": self.device,
            "loaded": loaded,
            "mock": self.mock,
            "default_profile": default_profile,
            "profiles": profiles,
            "last_profile": self.last_profile,
            "last_model": self.last_model,
            "load_time_ms": self.load_time_ms,
            "last_error": self.last_error,
            "local_model_required": False,
        }


def try_parse_json(text: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(text, str):
        return None
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        cleaned = cleaned[start : end + 1]
    try:
        value = json.loads(cleaned)
        return value if isinstance(value, dict) else None
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


def normalize_result(value: Dict[str, Any]) -> Dict[str, Any]:
    intent = str(value.get("intent") or "general_help")
    if intent not in ALLOWED_INTENTS:
        intent = "general_help"

    direction = str(value.get("direction") or "未确定")
    if direction not in ALLOWED_DIRECTIONS:
        direction = "未确定"
    if direction == "未确定":
        hinted = direction_from_text(str(value.get("speech") or value.get("action") or ""))
        if hinted != "未确定":
            direction = hinted

    risk_level = str(value.get("risk_level") or "medium").lower()
    if risk_level not in ALLOWED_RISK_LEVELS:
        risk_level = "medium"

    confidence = str(value.get("confidence") or "low").lower()
    if confidence not in ALLOWED_CONFIDENCE_LEVELS:
        confidence = "low"

    proximity = str(value.get("proximity") or "无法判断")
    if proximity not in ALLOWED_PROXIMITY:
        proximity = "无法判断"

    obstacles = value.get("obstacles") or []
    if not isinstance(obstacles, list):
        obstacles = [obstacles]
    obstacles = [str(item).strip() for item in obstacles if str(item).strip()]

    action = sanitize_guidance(str(value.get("action") or value.get("action_hint") or ""))
    speech = sanitize_guidance(str(value.get("speech") or value.get("spoken_response") or action))
    if is_uncertain_speech(speech) or not speech or direction == "未确定" and (
        "未能确认" in speech or "不确定方向" in speech or "重新拍摄" in speech
    ):
        scene = str(value.get("scene") or "").strip()
        if direction != "未确定":
            if scene and not scene.startswith("未确定"):
                speech = f"{direction}是{scene}。"
            else:
                speech = f"看到的位置在{direction}。"
        elif scene and not scene.startswith("未确定"):
            speech = f"看到{scene}。"
        else:
            speech = "继续观察周围。"
        action = speech

    if risk_level == "high":
        warning = "注意，当前画面可能存在较高风险。"
        if not speech.startswith("注意"):
            speech = f"{warning}{speech}"
        if not action.startswith("注意"):
            action = f"{warning}{action}"

    anchor = clean_anchor(value.get("anchor"))
    level = _choice(value.get("level"), ALLOWED_LEVELS)
    slot = _choice(value.get("slot"), ALLOWED_SLOTS)
    place_index = _place_index(value.get("place_index"))
    reference_form = limit_form(
        {
            "reference_form": value.get("reference_form"),
            "anchor": anchor,
            "level": level,
            "slot": slot,
            "place_index": place_index,
        }
    )
    kind = choose_reference(
        {
            "reference_form": reference_form,
            "anchor": anchor,
            "level": level,
            "slot": slot,
            "place_index": place_index,
        }
    )
    if kind == "surface" and level in ROW_LEVELS:
        level = "靠近你这一侧"
    if kind != "rowed":
        place_index = 0

    return {
        "intent": intent,
        "scene": str(value.get("scene") or "未确定场景").strip(),
        "target": str(value.get("target") or "未确定目标").strip(),
        "direction": direction,
        "proximity": proximity,
        "text_reading": str(value.get("text_reading") or "").strip(),
        "obstacles": obstacles,
        "risk_level": risk_level,
        "confidence": confidence,
        "action": action or speech or "继续观察周围。",
        "speech": speech or "继续观察周围。",
        "task_decision": str(value.get("task_decision") or "").strip(),
        "main_task": str(value.get("main_task") or "").strip(),
        "anchor": anchor,
        "reference_form": reference_form,
        "level": level,
        "slot": slot,
        "place_index": place_index,
        "target_visible": _as_optional_bool(value.get("target_visible")),
        "candidate_visible": _as_optional_bool(value.get("candidate_visible")),
        "candidate_name": sanitize_guidance(str(value.get("candidate_name") or "").strip())[:24],
    }


ALLOWED_LEVELS = {"手高这一层", "再高一层", "再矮一层", "最上面", "最下面", "靠近你这一侧", "靠里"}
ALLOWED_SLOTS = {"最左", "靠左", "中间", "靠右", "最右"}


def _as_optional_bool(value: Any):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "是", "有", "看到"}:
        return True
    if text in {"false", "0", "no", "否", "没有", "没看到"}:
        return False
    return None


def _choice(value: Any, allowed: set) -> str:
    text = str(value or "").strip()
    return text if text in allowed else ""


def _place_index(value: Any) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return 0
    if 1 <= number <= 6:
        return number
    return 0


def compose_find_speech(
    goal: str,
    *,
    direction: str = "",
    anchor: str = "",
    level: str = "",
    slot: str = "",
    place_index: int = 0,
    reference_form: str = "",
    risk_level: str = "",
    seen: bool = True,
    fresh: bool = False,
) -> str:
    """用模型认出的参照物说位置。形状不在允许范围内就只说身体方向。"""
    prefix = "注意。先停一下。" if risk_level == "high" else ""
    place = place_clause(
        {
            "direction": direction,
            "anchor": anchor,
            "level": level,
            "slot": slot,
            "place_index": place_index,
            "reference_form": reference_form,
        }
    )
    name = str(goal or "").strip()
    if name and not is_thing_name(name):
        return f"{prefix}这句不是在找东西。"
    name = name or "它"
    if not seen:
        if fresh:
            return prefix + SEARCH_LINES["start"].format(goal=name)
        if place:
            return f"{prefix}还没看到{name}。眼前是{place}。"
        return prefix + SEARCH_LINES["missing"].format(goal=name)
    if place:
        spoken = f"{name}{place}" if place.startswith("在你") else f"{name}，{place}"
        return f"{prefix}{spoken}。"
    if fresh:
        return f"{prefix}帮你找{name}。"
    return f"{prefix}还在看{name}。"


def compose_steer_speech(parsed: Dict[str, Any]) -> str:
    """问路和避障只说下一步：先停、往哪边让、再向前。"""
    data = parsed or {}
    direction = str(data.get("direction") or "")
    risk = str(data.get("risk_level") or "low").lower()
    raw = data.get("obstacles") or []
    if isinstance(raw, str):
        raw = [raw]
    obstacle = ""
    if isinstance(raw, list):
        for item in raw:
            name = str(item or "").strip()
            if name and name not in {"无", "没有"}:
                obstacle = name[:8]
                break
    if direction in {"左侧", "左前方"}:
        turn = "稍向左。"
    elif direction in {"右侧", "右前方"}:
        turn = "稍向右。"
    elif direction == "正前方":
        turn = "继续向前。"
    else:
        turn = ""
    if risk == "high" or (obstacle and not turn):
        head = "先停一下。"
        if obstacle:
            head += f"面前有{obstacle}。"
        return head + (turn or "用盲杖探一下再走。")
    if obstacle:
        head = f"注意{obstacle}。"
        if turn == "继续向前。":
            return head + "慢一点，继续向前。"
        return head + (turn or "先停一下。")
    if turn == "继续向前。":
        return "继续向前。先用盲杖确认。"
    if turn:
        return turn
    return "先停一下，我还没看清往哪边让。"


SEARCH_INTENTS = {"find_product", "find_entrance", "find_cashier"}


def _mock_vision_result(question: str, extra_prompt: str = "") -> Dict[str, Any]:
    intent = detect_intent(question) or detect_intent(extra_prompt) or "general_help"
    goal = speech_goal(
        _product_target(question) if intent == "find_product" else "",
        question,
        intent,
    )
    if "当前要找的东西" in (extra_prompt or ""):
        match = re.search(r"当前要找的东西：([^\n]+)", extra_prompt)
        if match and match.group(1).strip() not in {"无", ""}:
            goal = match.group(1).strip()[:12]
            intent = intent if intent in SEARCH_INTENTS else "find_product"
    if intent == "guide_way":
        return {
            "intent": "guide_way",
            "scene": "通道",
            "target": "往哪边走",
            "direction": "右前方",
            "proximity": "较近",
            "text_reading": "",
            "obstacles": ["展示架"],
            "risk_level": "medium",
            "confidence": "medium",
            "anchor": "",
        }
    if intent == "find_product" and goal:
        return {
            "intent": "find_product",
            "scene": "货架区域",
            "target": goal,
            "direction": "正前方",
            "proximity": "较近",
            "text_reading": "",
            "obstacles": ["货架"],
            "risk_level": "medium",
            "confidence": "medium",
            "anchor": "货架",
            "reference_form": "排",
            "level": "手高这一层",
            "slot": "中间",
            "place_index": 0,
        }
    return {
        "intent": "find_entrance",
        "scene": "便利店入口区域",
        "target": "入口",
        "direction": "右前方",
        "proximity": "无法判断",
        "text_reading": "",
        "obstacles": ["展示架"],
        "risk_level": "medium",
        "confidence": "medium",
        "anchor": "",
    }


def humanize_search_speech(
    parsed: Dict[str, Any],
    *,
    intent: str = "",
    target: str = "",
    main_task: str = "",
    detail: str = "",
    fresh: bool = False,
) -> Dict[str, Any]:
    result = dict(parsed or {})
    used_intent = str(intent or result.get("intent") or "")
    if detail:
        speech = sanitize_guidance(detail_speech(detail, result))
        result["speech"] = speech
        result["action"] = speech
        if result.get("distance_band"):
            result = apply_distance_band(result, str(result.get("distance_band") or ""))
        return result
    goal = speech_goal(
        target or str(result.get("target") or ""),
        main_task or str(result.get("main_task") or ""),
        used_intent,
    )
    speech = str(result.get("speech") or "").strip()
    if used_intent in {"guide_way", "avoid_obstacle"}:
        speech = sanitize_guidance(compose_steer_speech(result))
        result["speech"] = speech
        result["action"] = speech
        result["intent"] = used_intent
        if result.get("distance_band"):
            result = apply_distance_band(result, str(result.get("distance_band") or ""))
        return result
    should_help = bool(goal) and (
        used_intent in SEARCH_INTENTS or "找" in str(main_task or result.get("main_task") or "")
    )
    if should_help:
        direction = str(result.get("direction") or "未确定")
        visible = result.get("target_visible", None)
        if visible is False:
            seen = False
            if not has_candidate(result, used_intent):
                direction = "未确定"
                result["direction"] = "未确定"
        elif visible is True:
            seen = direction in {"左侧", "左前方", "正前方", "右前方", "右侧"}
        else:
            seen = direction != "未确定" or bool(result.get("anchor"))
        speech = compose_find_speech(
            goal,
            direction=direction,
            anchor=str(result.get("anchor") or ""),
            level=str(result.get("level") or ""),
            slot=str(result.get("slot") or ""),
            place_index=int(result.get("place_index") or 0),
            reference_form=str(result.get("reference_form") or ""),
            risk_level=str(result.get("risk_level") or ""),
            seen=seen,
            fresh=fresh,
        )
    result["speech"] = speech or result.get("speech") or "继续观察周围。"
    if should_help:
        result["action"] = result["speech"]
    if should_help and result.get("target") in {"", "未确定目标"}:
        result["target"] = goal
    if main_task and not result.get("main_task"):
        result["main_task"] = main_task
    if should_help and has_candidate(result, used_intent):
        result["speech"] = sanitize_guidance(candidate_speech(result, goal))
        result["action"] = result["speech"]
    if result.get("distance_band"):
        result = apply_distance_band(result, str(result.get("distance_band") or ""))
    return result


def apply_distance_band(parsed: Dict[str, Any], distance_band: str) -> Dict[str, Any]:
    band = str(distance_band or "").strip()
    if band not in ALLOWED_DISTANCE_BANDS:
        band = "无法判断"
    result = dict(parsed)
    result["distance_band"] = band
    hint = DISTANCE_BAND_HINTS.get(band, "")
    speech = str(result.get("speech") or "")
    if hint and not any(token in speech for token in ("刚好半臂", "半臂", "一臂", "较近", "较远")):
        result["speech"] = sanitize_guidance(f"{speech}{hint}")
    if band == "一臂内":
        result["distance_band"] = "一臂"
    return result


def _speakable_chat(text: str) -> str:
    cleaned = re.sub(r"https?://\S+", "", str(text or ""))
    cleaned = re.sub(r"正在帮你找[^。]*。?", "", cleaned)
    cleaned = re.sub(r"\s+", "", cleaned).strip()
    sentences = [part for part in re.split(r"(?<=[。！？])", cleaned) if part.strip()]
    cleaned = "".join(sentences[:2]) if sentences else cleaned
    return cleaned[:72]


def sanitize_chat(text: str) -> str:
    """闲聊可以留着气温的「度」，只去掉米和步。"""
    cleaned = re.sub(
        r"(?:约|大约|距离|还有|向前|向左|向右)?\s*[零一二两三四五六七八九十百\d.]+\s*(?:米|厘米|毫米|cm|步)",
        "",
        str(text or ""),
        flags=re.IGNORECASE,
    )
    return cleaned.strip() or "我在听。你要找东西，或者问往哪边走，直接说就行。"


def sanitize_guidance(text: str) -> str:
    cleaned = PRECISE_DISTANCE_PATTERN.sub("无法准确判断的距离", text.strip())
    replacements = {
        "可以直接前进": "请保持谨慎并使用辅助工具确认后再移动",
        "可以继续前进": "未发现明显障碍，但请使用辅助工具确认后再移动",
        "伸出右手": "接近后请重新拍摄确认目标位置",
        "伸出左手": "接近后请重新拍摄确认目标位置",
    }
    for unsafe, safe in replacements.items():
        cleaned = cleaned.replace(unsafe, safe)
    return cleaned
