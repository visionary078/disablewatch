"""公开网页检索。不依赖小米的搜索插件，也不需要单独的密钥。"""

from __future__ import annotations

import html as html_lib
import re
import urllib.parse
import urllib.request
from typing import List

_SNIPPET_RE = re.compile(
    r'class="result__snippet"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")
_WEATHER_RE = re.compile(r"天气|气温|下雨|降温")
_KNOWN_PLACE_RE = re.compile(r"北京|上海|广州|深圳|杭州|成都|重庆|武汉|南京|天津|西安|苏州")
_PLACE_FILLER_RE = re.compile(r"今天|明天|后天|昨天|请问|帮我|查一下|查询|看一下|看看|一下|现在|最近|这几天|请问一下")
_CITY_SUFFIX_RE = re.compile(r"([\u4e00-\u9fff]{2,4}市)")
_SKY = {
    "clear": "晴",
    "sunny": "晴",
    "partly cloudy": "多云",
    "mostly cloudy": "多云",
    "cloudy": "阴",
    "overcast": "阴",
    "rain": "下雨",
    "light rain": "小雨",
    "moderate rain": "中雨",
    "heavy rain": "大雨",
    "patchy rain possible": "可能有雨",
    "patchy rain nearby": "附近有雨",
    "light drizzle": "小雨",
    "drizzle": "毛毛雨",
    "thunderstorm": "雷雨",
    "fog": "有雾",
    "mist": "有雾",
    "haze": "有霾",
    "snow": "下雪",
    "light snow": "小雪",
}
_ZH_RE = re.compile(r"[\u4e00-\u9fff]+")


def search_snippets(query: str, limit: int = 3) -> List[str]:
    text = str(query or "").strip()
    if not text:
        return []
    if _WEATHER_RE.search(text):
        # 没点名城市时，服务器所在地的天气不是使用者那边的天气。
        place = _extract_place(text)
        if not place:
            return []
        line = weather_line(place)
        return [line] if line else []
    found = snippets_from_html(_fetch(text, "https://html.duckduckgo.com/html/"), limit)
    if found:
        return found
    return []


def weather_line(place: str) -> str:
    name = str(place or "").strip()
    if not name:
        return ""
    url = "https://wttr.in/" + urllib.parse.quote(name) + "?m&format=%C|%t"
    request = urllib.request.Request(url, headers={"User-Agent": "curl"})
    try:
        with urllib.request.urlopen(request, timeout=4) as response:
            body = response.read().decode("utf-8", "replace")
    except Exception:
        return ""
    return weather_line_from_text(name, body)


def weather_line_from_text(place: str, body: str) -> str:
    raw = _SPACE_RE.sub(" ", str(body or "")).strip()
    if not raw or "Unknown" in raw:
        return ""
    if "|" in raw:
        condition, _, temp = raw.partition("|")
    else:
        match = re.search(r"([+-]?\d+\s*°?\s*[CF]?)$", raw)
        if not match:
            return ""
        condition = raw[: match.start()].strip()
        temp = match.group(1)
    condition = condition.strip()
    number = re.search(r"-?\d+", temp)
    if not number:
        return ""
    sky = _SKY.get(condition.lower(), "")
    if not sky and _ZH_RE.search(condition):
        sky = condition
    if not sky:
        return ""
    return f"{place}现在{sky}，大约{number.group(0)}度。"


def _fetch(query: str, base: str) -> str:
    url = base + "?" + urllib.parse.urlencode({"q": str(query or "")[:80]})
    request = urllib.request.Request(url, headers={"User-Agent": "see-next-step"})
    try:
        with urllib.request.urlopen(request, timeout=4) as response:
            return response.read().decode("utf-8", "replace")
    except Exception:
        return ""


def _extract_place(text: str) -> str:
    known = _KNOWN_PLACE_RE.search(text)
    if known:
        return known.group(0)
    cleaned = _PLACE_FILLER_RE.sub(" ", str(text or ""))
    suffix = _CITY_SUFFIX_RE.search(cleaned)
    return suffix.group(1) if suffix else ""


def snippets_from_html(html: str, limit: int = 3) -> List[str]:
    found: List[str] = []
    for raw in _SNIPPET_RE.findall(str(html or "")):
        line = html_lib.unescape(_TAG_RE.sub("", raw))
        line = _SPACE_RE.sub(" ", line).strip()
        if len(line) < 8 or line in found:
            continue
        found.append(line[:80])
        if len(found) >= max(1, int(limit)):
            break
    return found
