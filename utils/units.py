"""Units and currency names for quick offline conversions."""

from __future__ import annotations

_CODES = ("USD EUR GBP INR JPY CNY AUD CAD CHF SGD AED SAR QAR KWD OMR BHD NZD HKD KRW THB MYR IDR PHP VND PKR BDT LKR "
          "NPR ZAR RUB TRY BRL MXN SEK NOK DKK PLN CZK HUF ILS EGP NGN KES TWD").split()
CURRENCIES = {c.lower(): c for c in _CODES} | {
    "rupee": "INR", "rupees": "INR", "rs": "INR", "₹": "INR", "dollar": "USD", "dollars": "USD", "$": "USD",
    "us dollar": "USD", "us dollars": "USD", "euro": "EUR", "euros": "EUR", "€": "EUR", "pound": "GBP", "pounds": "GBP",
    "£": "GBP", "british pounds": "GBP", "yen": "JPY", "yuan": "CNY", "dirham": "AED", "dirhams": "AED", "riyal": "SAR",
    "riyals": "SAR", "canadian dollars": "CAD", "australian dollars": "AUD", "singapore dollars": "SGD",
}

# unit -> (kind, size in the base unit)
_UNITS: dict[str, tuple[str, float]] = {}
for _kind, _table in {
    "length": {"mm millimeter millimetre": 0.001, "cm centimeter centimetre": 0.01, "m meter metre": 1.0,
               "km kilometer kilometre": 1000.0, "inch inches in": 0.0254, "foot feet ft": 0.3048, "yard yd": 0.9144,
               "mile mi": 1609.344},
    "weight": {"mg milligram": 0.001, "g gram gm": 1.0, "kg kilo kilogram kgs": 1000.0, "tonne ton": 1e6,
               "ounce oz": 28.349523125, "pound lb lbs": 453.59237},
    "volume": {"ml milliliter millilitre": 0.001, "l liter litre": 1.0, "gallon gal": 3.785411784, "cup": 0.2365882365,
               "tablespoon tbsp": 0.01478676478, "teaspoon tsp": 0.00492892159},
    "area": {"sqm": 1.0, "sqft": 0.09290304, "acre": 4046.8564224, "hectare": 10000.0},
    "speed": {"kmph kph km/h kmh": 1.0, "mph": 1.609344, "m/s mps": 3.6, "knot knots": 1.852},
    "time": {"s sec second": 1.0, "min minute": 60.0, "h hr hrs hour": 3600.0,
             "d day": 86400.0, "w wk wks week": 604800.0},
    "data": {"kb": 1.0, "mb": 1024.0, "gb": 1024.0 ** 2, "tb": 1024.0 ** 3},
    "temperature": {"c celsius °c centigrade": 0.0, "f fahrenheit °f": 0.0, "k kelvin": 0.0},
}.items():
    for _names, _size in _table.items():
        for _n in _names.split():
            _UNITS[_n] = (_kind, _size)
            if len(_n) > 2 and not _n.endswith(("s", "°c", "°f")):
                _UNITS[_n + "s"] = (_kind, _size)


def _unit(name: str) -> tuple[str, float] | None:
    n = name.strip().lower().rstrip(".").replace("degrees ", "").replace("degree ", "")
    n = {"square feet": "sqft", "square foot": "sqft", "sq ft": "sqft", "square meters": "sqm", "square metres": "sqm",
         "sq m": "sqm", "miles per hour": "mph", "kilometers per hour": "kmph", "kilometres per hour": "kmph",
         "meter per second": "m/s", "meters per second": "m/s", "metre per second": "m/s", "metres per second": "m/s"}.get(n, n)
    return _UNITS.get(n)


def convert(value: float, source: str, target: str) -> float | None:
    """10, 'lbs', 'kg' → 4.53…  None when the units are unknown or don't belong together."""
    a, b = _unit(source), _unit(target)
    if not a or not b or a[0] != b[0]:
        return None
    if a[0] == "temperature":
        def _scale(name: str) -> str:
            n = name.strip().lower().replace("°", "")
            return n.removeprefix("degrees ").removeprefix("degree ")[0]

        s, t = _scale(source), _scale(target)
        celsius = {"c": value, "f": (value - 32) * 5 / 9, "k": value - 273.15}[s]
        return {"c": celsius, "f": celsius * 9 / 5 + 32, "k": celsius + 273.15}[t]
    return value * a[1] / b[1]
