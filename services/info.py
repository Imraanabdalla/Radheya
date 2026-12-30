"""
Online information services. Every one works without an API key
(keys only upgrade quality): weather (OpenWeather → wttr.in → Open-Meteo), news
(NewsAPI → Google News RSS), Wikipedia, dictionary, currency, web pages, YouTube.

Functions that lead to a website return (url, what to call it); opening it is up to the
caller, because in the web version the browser is on another computer.
"""

from __future__ import annotations

import ast
import html
import json
import math
import operator
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime
from zoneinfo import ZoneInfo, available_timezones

import requests

from config import settings as cfg
from services.web import UA, PageError, read_page
from utils.logger import get_logger
from utils.units import CURRENCIES, convert

log = get_logger("info")
TIMEOUT = 12


# ------------------------------------------------------------------ weather
def _units(units: str = "metric") -> str:
    return "imperial" if str(units or "").strip().lower() in ("imperial", "fahrenheit", "f", "°f") else "metric"


def _temp_value(celsius: float, units: str) -> float:
    return float(celsius) * 9 / 5 + 32 if units == "imperial" else float(celsius)


def _temp(celsius: float, units: str) -> str:
    return f"{_temp_value(celsius, units):.0f}°{'F' if units == 'imperial' else 'C'}"


def _temp_range(low: float, high: float, units: str) -> str:
    return f"{_temp_value(low, units):.0f}–{_temp_value(high, units):.0f}°{'F' if units == 'imperial' else 'C'}"


def _wind(kmh: float, units: str) -> str:
    value = float(kmh) / 1.609344 if units == "imperial" else float(kmh)
    return f"{value:.0f} {'mph' if units == 'imperial' else 'km/h'}"


def weather(city: str = "", days: int = 0, units: str = "metric") -> str:
    units = _units(units)
    city = (city or "").strip()
    if cfg.OPENWEATHER_API_KEY and city and days == 0:
        try:
            r = requests.get("https://api.openweathermap.org/data/2.5/weather",
                             params={"q": city, "appid": cfg.OPENWEATHER_API_KEY, "units": "metric"}, timeout=TIMEOUT)
            if r.ok:
                d = r.json()
                return (f"In {d['name']} it's {d['weather'][0]['description']}, {_temp(d['main']['temp'], units)} "
                        f"(feels like {_temp(d['main']['feels_like'], units)}), humidity {d['main']['humidity']}%, "
                        f"wind {_wind(d['wind']['speed'] * 3.6, units)}.")
        except (requests.RequestException, ValueError, KeyError, IndexError) as e:
            log.info("OpenWeather failed: %s", e.__class__.__name__)       # the message would contain the key
    for service in (_wttr, _open_meteo):
        try:
            text = service(city, days, units)
            if text:
                return text
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as e:
            log.info("%s failed: %s", service.__name__, e)
    return f"I couldn't get the weather{f' for {city}' if city else ''}. Check the city name and your internet connection."


def _wttr(city: str, days: int, units: str = "metric") -> str:
    units = _units(units)
    r = requests.get(f"https://wttr.in/{urllib.parse.quote(city)}", params={"format": "j1"}, headers=UA, timeout=8)
    r.raise_for_status()
    d = r.json()
    d = d.get("data", d)
    area = (d.get("nearest_area") or [{}])[0]
    place = city.title() or (area.get("areaName", [{}])[0].get("value", "your location"))
    if days:
        out = [f"Forecast for {place}:"]
        for day in d.get("weather", [])[: min(3, max(1, days))]:
            desc = day["hourly"][4]["weatherDesc"][0]["value"] if day.get("hourly") else ""
            rain = max(int(h.get("chanceofrain", 0)) for h in day.get("hourly", [{"chanceofrain": 0}]))
            date = datetime.strptime(day["date"], "%Y-%m-%d").strftime("%A")
            out.append(f"- {date}: {desc}, {_temp_range(day['mintempC'], day['maxtempC'], units)}, {rain}% chance of rain")
        return "\n".join(out)
    c = d["current_condition"][0]
    return (f"In {place} it's {c['weatherDesc'][0]['value'].lower()}, {_temp(c['temp_C'], units)} "
            f"(feels like {_temp(c['FeelsLikeC'], units)}), humidity {c['humidity']}%, wind {_wind(c['windspeedKmph'], units)}.")


_WMO = {0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog", 51: "light drizzle",
        53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
        71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers", 82: "heavy showers",
        85: "snow showers", 86: "heavy snow showers", 95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with hail"}


def _open_meteo(city: str, days: int, units: str = "metric") -> str:
    """Backup service (free for non-commercial use). It needs a city; it can't guess where you are."""
    units = _units(units)
    if not city:
        return ""
    found = requests.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": city, "count": 1}, timeout=TIMEOUT).json()
    if not found.get("results"):
        return ""
    where = found["results"][0]
    d = requests.get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": where["latitude"], "longitude": where["longitude"], "timezone": "auto", "forecast_days": 3,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"}, timeout=TIMEOUT).json()
    if days:
        day, out = d["daily"], [f"Forecast for {where['name']}:"]
        for i in range(min(3, max(1, days))):
            out.append(f"- {datetime.fromisoformat(day['time'][i]):%A}: {_WMO.get(day['weather_code'][i], 'mixed')}, "
                       f"{_temp_range(day['temperature_2m_min'][i], day['temperature_2m_max'][i], units)}, "
                       f"{day['precipitation_probability_max'][i] or 0}% chance of rain")
        return "\n".join(out)
    c = d["current"]
    return (f"In {where['name']} it's {_WMO.get(c['weather_code'], 'mixed')}, {_temp(c['temperature_2m'], units)} "
            f"(feels like {_temp(c['apparent_temperature'], units)}), humidity {c['relative_humidity_2m']}%, "
            f"wind {_wind(c['wind_speed_10m'], units)}.")


# --------------------------------------------------------------------- news
def news(topic: str = "", country: str = "in", count: int = 5) -> str:
    count = max(1, min(int(count or 5), 10))
    if cfg.NEWS_API_KEY:
        try:
            if topic:
                r = requests.get("https://newsapi.org/v2/everything", params={
                    "q": topic, "sortBy": "publishedAt", "language": "en", "pageSize": count, "apiKey": cfg.NEWS_API_KEY,
                }, timeout=TIMEOUT)
            else:
                r = requests.get("https://newsapi.org/v2/top-headlines", params={
                    "country": country, "pageSize": count, "apiKey": cfg.NEWS_API_KEY}, timeout=TIMEOUT)
            arts = r.json().get("articles", []) if r.ok else []
            if arts:
                return _format_news(topic, [(a["title"], a["source"]["name"], a.get("url", "")) for a in arts[:count]])
        except (requests.RequestException, ValueError, KeyError):
            pass
    # free fallback: Google News RSS
    cc = (country or "in").upper()
    params = {"hl": f"en-{cc}", "gl": cc, "ceid": f"{cc}:en"}
    url = "https://news.google.com/rss"
    if topic:
        url += "/search"
        params["q"] = topic
    try:
        r = requests.get(url, params=params, headers=UA, timeout=TIMEOUT)
        root = ET.fromstring(r.content)
    except (requests.RequestException, ET.ParseError):
        return "I couldn't fetch the news right now."
    items = []
    for it in root.iter("item"):
        title = it.findtext("title") or ""
        src = it.findtext("source") or ""
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        items.append((html.unescape(title), src, it.findtext("link") or ""))
        if len(items) >= count:
            break
    return _format_news(topic, items) if items else "No news found."


def _format_news(topic, items) -> str:
    head = f"Latest news about {topic}:" if topic else "Top headlines:"
    return head + "\n" + "\n".join(f"{i}. {t} ({s})" for i, (t, s, _u) in enumerate(items, 1))


# ---------------------------------------------------------------- web search
SEARCH_ENGINES = {
    "google": "https://www.google.com/search?q={}",
    "youtube": "https://www.youtube.com/results?search_query={}",
    "bing": "https://www.bing.com/search?q={}",
    "duckduckgo": "https://duckduckgo.com/?q={}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={}",
    "github": "https://github.com/search?q={}",
    "stackoverflow": "https://stackoverflow.com/search?q={}",
    "amazon": "https://www.amazon.in/s?k={}",
    "flipkart": "https://www.flipkart.com/search?q={}",
    "maps": "https://www.google.com/maps/search/{}",
    "images": "https://www.google.com/search?tbm=isch&q={}",
    "scholar": "https://scholar.google.com/scholar?q={}",
}


def web_search(query: str, engine: str = "google") -> tuple[str, str]:
    engine = (engine or "google").lower().replace(" ", "")
    if engine not in SEARCH_ENGINES:
        engine = "google"
    return SEARCH_ENGINES[engine].format(urllib.parse.quote_plus(query)), f"{engine.title()} results for {query}"


def youtube_video(query: str) -> tuple[str, str]:
    """The first video for the query, or the results page if YouTube can't be read."""
    try:
        r = requests.get("https://www.youtube.com/results", params={"search_query": query}, headers=UA, timeout=TIMEOUT)
        m = re.search(r'"videoRenderer":\{"videoId":"([\w-]{11})".{0,6000}?"title":\{"runs":\[\{"text":("(?:[^"\\]|\\.)*")', r.text, re.S)
        if m:
            return f"https://www.youtube.com/watch?v={m.group(1)}", f"{json.loads(m.group(2))} on YouTube"
    except (requests.RequestException, ValueError) as e:
        log.info("YouTube search failed: %s", e)
    return SEARCH_ENGINES["youtube"].format(urllib.parse.quote_plus(query)), f"YouTube results for {query}"


def web_address(text: str) -> str | None:
    """'example.com' → 'https://example.com'. None for anything that isn't a web address (file:, javascript: ...)."""
    text = text.strip()
    if not re.match(r"^[a-z][a-z0-9+.-]*:(?!\d)", text, re.I):
        text = "https://" + text.lstrip("/")
    parts = urllib.parse.urlsplit(text)
    return text if parts.scheme.lower() in ("http", "https") and parts.hostname and " " not in parts.netloc else None


def whatsapp(phone: str, message: str = "", country_code: str = "91") -> tuple[str, str]:
    """Build a wa.me link. Numbers starting with + or 00 keep their country code.
    Other numbers always get the default country code when they start with a
    single trunk 0 or have 10 digits or fewer; longer numbers are kept as they are."""
    digits = re.sub(r"\D", "", phone)
    if not phone.strip().startswith("+"):
        if digits.startswith("00"):
            digits = digits[2:]
        else:
            code = re.sub(r"\D", "", str(country_code or "")).lstrip("0") or "91"
            trunk = digits.startswith("0")
            digits = digits.lstrip("0")
            if trunk or len(digits) <= 10:
                digits = code + digits
    return f"https://wa.me/{digits}?text={urllib.parse.quote(message)}", "WhatsApp with your message"


_PLACE_ZONES = {
    "mumbai": "Asia/Kolkata", "delhi": "Asia/Kolkata", "new delhi": "Asia/Kolkata", "bengaluru": "Asia/Kolkata",
    "bangalore": "Asia/Kolkata", "hyderabad": "Asia/Kolkata", "chennai": "Asia/Kolkata", "kolkata": "Asia/Kolkata",
    "pune": "Asia/Kolkata", "india": "Asia/Kolkata",
    "san francisco": "America/Los_Angeles", "los angeles": "America/Los_Angeles", "seattle": "America/Los_Angeles",
    "new york": "America/New_York", "washington": "America/New_York", "boston": "America/New_York",
    "chicago": "America/Chicago", "toronto": "America/Toronto", "vancouver": "America/Vancouver",
    "mexico city": "America/Mexico_City", "sao paulo": "America/Sao_Paulo",
    "london": "Europe/London", "paris": "Europe/Paris", "berlin": "Europe/Berlin", "madrid": "Europe/Madrid",
    "rome": "Europe/Rome", "amsterdam": "Europe/Amsterdam", "moscow": "Europe/Moscow",
    "dubai": "Asia/Dubai", "singapore": "Asia/Singapore", "hong kong": "Asia/Hong_Kong", "tokyo": "Asia/Tokyo",
    "seoul": "Asia/Seoul", "sydney": "Australia/Sydney", "melbourne": "Australia/Melbourne",
    "auckland": "Pacific/Auckland", "cairo": "Africa/Cairo", "johannesburg": "Africa/Johannesburg",
    "lagos": "Africa/Lagos",
}
_CITY_ZONES: dict[str, str] | None = None


def _zone_for(place: str) -> str | None:
    """Find a time zone for a city, country, alias or IANA name. None when unsure."""
    global _CITY_ZONES
    key = re.sub(r"\s+", " ", (place or "").strip().lower())
    if not key:
        return None
    if key in _PLACE_ZONES:
        return _PLACE_ZONES[key]
    zones = sorted(available_timezones())
    for zone in zones:
        if zone.lower() == key:
            return zone
    if _CITY_ZONES is None:
        _CITY_ZONES = {}
        for zone in zones:
            city = zone.rsplit("/", 1)[-1].replace("_", " ").lower()
            _CITY_ZONES.setdefault(city, zone)
    return _CITY_ZONES.get(key)


def world_time(place: str, now: datetime | None = None) -> str:
    """Current time and weekday in another place. 'now' is the local reference time (for tests)."""
    zone = _zone_for(place)
    if not zone:
        return f"I don't know the time zone for {place or 'that place'}."
    local = now if now is not None else datetime.now().astimezone()
    if local.tzinfo is None:
        local = local.astimezone()
    there = local.astimezone(ZoneInfo(zone))
    day_delta = (there.date() - local.date()).days
    day_note = " It's already tomorrow there." if day_delta > 0 else " It's still yesterday there." if day_delta < 0 else ""
    label = zone.rsplit("/", 1)[-1].replace("_", " ") if "/" in (place or "") else (place or "").strip().title()
    return (f"It's {there.strftime('%I:%M %p').lstrip('0')} on {there.strftime('%A, %d %B %Y')} "
            f"in {label}.{day_note}")


# ----------------------------------------------------------- knowledge APIs
def wikipedia(topic: str, sentences: int = 3) -> str:
    try:
        s = requests.get("https://en.wikipedia.org/w/api.php", params={
            "action": "opensearch", "search": topic, "limit": 1, "format": "json"}, headers=UA, timeout=TIMEOUT).json()
        if not s[1]:
            return f"Wikipedia has no article for {topic}."
        title = s[1][0]
        d = requests.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(title, safe='')}",
                         headers=UA, timeout=TIMEOUT).json()
        extract = d.get("extract")
        if not isinstance(extract, str) or not extract.strip():
            return f"Wikipedia has no summary for {title}."
        parts = re.split(r"(?<=[.!?])\s+", extract)
        return f"{title}: " + " ".join(parts[: max(1, sentences)])
    except (requests.RequestException, ValueError, IndexError, KeyError):
        return "I couldn't reach Wikipedia."


def define(word: str) -> str:
    try:
        r = requests.get(f"https://api.dictionaryapi.dev/api/v2/entries/en/{urllib.parse.quote(word)}", timeout=TIMEOUT)
        if r.status_code == 404:
            return f"I couldn't find a definition for {word}."
        entry = r.json()[0]
        out = [f"{entry['word']}" + (f" ({entry['phonetic']})" if entry.get("phonetic") else "")]
        for m in entry["meanings"][:3]:
            d = m["definitions"][0]
            out.append(f"- {m['partOfSpeech']}: {d['definition']}" + (f" e.g. \"{d['example']}\"" if d.get("example") else ""))
        return "\n".join(out)
    except (requests.RequestException, ValueError, KeyError, IndexError):
        return "The dictionary service isn't reachable."


def convert_currency(amount: float, from_cur: str, to_cur: str) -> str:
    f, t = (CURRENCIES.get(c.strip().lower(), c.strip().upper()) for c in (from_cur, to_cur))
    if not (re.fullmatch(r"[A-Z]{3}", f) and re.fullmatch(r"[A-Z]{3}", t)):
        return f"I don't know the currency '{from_cur if not re.fullmatch(r'[A-Z]{3}', f) else to_cur}'. Use a code such as USD or INR."
    try:
        d = requests.get(f"https://open.er-api.com/v6/latest/{f}", timeout=TIMEOUT).json()
        rate = d["rates"][t]
    except (requests.RequestException, ValueError, KeyError):
        return f"I couldn't get the {f} to {t} exchange rate."
    return f"{amount:,.2f} {f} = {amount * rate:,.2f} {t} (rate {rate:.4f}, updated {d.get('time_last_update_utc', '')[:16]})"


def convert_units(value: float, from_unit: str, to_unit: str) -> str:
    result = convert(float(value), from_unit, to_unit)
    if result is None:
        return f"I can't convert {from_unit} to {to_unit}."
    return f"{value:g} {from_unit} = {float(f'{result:.6g}'):,g} {to_unit}"


# ----------------------------------------------------------------- web page
def fetch_page(url: str, max_chars: int = 8000) -> str:
    title, text, final = read_page(url)
    if not text:
        raise PageError("That page has no text I can read. It may only work in a browser.")
    return f"Title: {title or '-'}\nURL: {final}\n\n{text[:max_chars]}"


# --------------------------------------------------------------- calculator
def _power(a, b):
    if isinstance(a, int) and isinstance(b, int) and b > 0 and b * max(1, abs(a).bit_length()) > MAX_BITS:
        raise OverflowError
    return operator.pow(a, b)


def _factorial(n):
    if n != int(n) or n < 0:
        raise ValueError("factorials need a whole number")
    if n > 1000:
        raise OverflowError
    return math.factorial(int(n))


def _multiply(a, b):
    if isinstance(a, int) and isinstance(b, int) and a.bit_length() + b.bit_length() > MAX_BITS:
        raise OverflowError
    return a * b


MAX_BITS = 13_000                 # about 4000 digits: instant to work out
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: _multiply, ast.Div: operator.truediv,
        ast.Pow: _power, ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv,
        ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {k: getattr(math, k) for k in ("sqrt", "cbrt", "sin", "cos", "tan", "log", "log10", "log2", "exp",
                                         "ceil", "floor", "radians", "degrees", "asin", "acos", "atan")}
_FUNCS.update({"abs": abs, "round": round, "factorial": _factorial})
_NAMES = {"pi": math.pi, "e": math.e}


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.left), _eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Name) and node.id in _NAMES:
        return _NAMES[node.id]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
        return _FUNCS[node.func.id](*[_eval(a) for a in node.args])
    raise SyntaxError("unsupported expression")


_N = r"(\d+(?:\.\d+)?)"


def spoken_math_to_expr(text: str) -> str:
    """'15% of 2,400', '2 to the power of 10', 'square root of 144', '5x3' → a Python expression."""
    t = " " + text.lower().replace("?", " ").replace("=", " ") + " "
    t = re.sub(r"\b(?:what is|what's|whats|calculate|compute|evaluate|solve|how much is|equals)\b", " ", t)
    t = re.sub(r"\d{1,3}(?:,\d{2,3})+(?![\d,])", lambda m: m.group().replace(",", ""), t)            # 1,00,000
    t = t.replace("×", "*").replace("÷", "/").replace("−", "-").replace("^", "**").replace("π", "pi")
    percent = rf"{_N}\s*(?:%|percent)"
    for pattern, new in (
        (rf"{percent}\s+of\s+{_N}", r"(\1/100*\2)"),
        (rf"{percent}\s+off\s+{_N}", r"(\2*(1-\1/100))"),
        (rf"{_N}\s*(?:\+|plus)\s*{percent}(?!\s*\d)", r"(\1*(1+\2/100))"),
        (rf"{_N}\s*(?:-|minus)\s*{percent}(?!\s*\d)", r"(\1*(1-\2/100))"),
        (r"\b(?:the )?square root of\b", " sqrt "), (r"\b(?:the )?cube root of\b", " cbrt "),
        (r"\b(?:the )?factorial of\b", " factorial "), (rf"{_N}\s*(?:!|factorial\b)", r"factorial(\1)"),
        (r"\b(?:raised )?to the power(?: of)?\b|\braised to\b|\bpower\b", "**"),
        (r"\bsquared\b", "**2"), (r"\bcubed\b", "**3"),
        (r"\b(?:times|multiplied by|into)\b|(?<=[\d)\s])x(?=[\s\d(])", "*"),
        (r"\b(?:divided by|over|by)\b", "/"), (r"\bplus\b", "+"), (r"\bminus\b", "-"), (r"\bmod(?:ulo)?\b", "%"),
        (rf"\b(sqrt|cbrt|factorial|sin|cos|tan|log|log10|exp)\s+{_N}", r"\1(\2)"),
    ):
        t = re.sub(pattern, new, t)
    return re.sub(r"\s+", " ", t).strip()


def _format_number(val) -> str:
    if isinstance(val, float):
        val = float(f"{val:.12g}")                    # 0.1 + 0.2 is 0.3
        if val.is_integer() and abs(val) < 1e15:
            val = int(val)
    if isinstance(val, int):
        if abs(val) < 10 ** 24:
            return f"{val:,}"
        digits = str(abs(val))
        return f"about {'-' if val < 0 else ''}{digits[0]}.{digits[1:5]} × 10^{len(digits) - 1}"
    return f"{val:,}" if 1e-4 <= abs(val) < 1e15 else f"{val:g}"


def calculate(expression: str) -> str:
    shown = re.sub(r"^\s*(?:what is|what's|calculate|compute|evaluate|solve|how much is)\s+|[\s?=]+$", "", expression, flags=re.I)
    try:
        if len(expression) > 300:
            raise SyntaxError
        val = _eval(ast.parse(spoken_math_to_expr(expression), mode="eval"))
        if isinstance(val, complex):
            return f"{shown} has no real answer."
        if isinstance(val, float) and not math.isfinite(val):
            raise OverflowError
        return f"{shown} = {_format_number(val)}"
    except ZeroDivisionError:
        return "You can't divide by zero."
    except OverflowError:
        return "That number is too big for me to work out."
    except (SyntaxError, ValueError, TypeError, RecursionError, MemoryError):
        return f"I couldn't calculate '{shown}'."
