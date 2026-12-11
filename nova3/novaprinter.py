# VERSION: 1.56
# qBittorrent nova3 compatible novaprinter with streaming flush & safe field coercion.

import re
import sys
import urllib.parse
from typing import NotRequired, TypedDict, get_type_hints

SearchResults = TypedDict('SearchResults', {
    'link': str,
    'name': str,
    'size': float | int | str,
    'seeds': int | str,
    'leech': int | str,
    'engine_url': str,
    'desc_link': NotRequired[str],
    'pub_date': NotRequired[int | str],
})

_unescapedFields = tuple(field for field in get_type_hints(SearchResults) if field not in {'name'})


def _safe_int(value: object, default: int = -1) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return round(value)
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "")
        if not cleaned:
            return default
        try:
            return int(float(cleaned))
        except ValueError:
            return default
    return default


def prettyPrinter(dictionary: SearchResults) -> None:
    delimiter = "|"

    for key in _unescapedFields:
        value = str(dictionary.get(key, '')).replace("\r", "").replace("\n", " ")
        if delimiter in value and key not in {'link', 'desc_link'}:
            value = value.replace(delimiter, "%7C")
        elif delimiter in value:
            raise ValueError(f'found unexpected delimiter character ({delimiter}) in value. Key: "{key}". Value: "{value}".')

    name = str(dictionary.get("name", "")).replace("\r", "").replace("\n", " ")
    outtext = delimiter.join((
        str(dictionary.get("link", "")).strip(),
        urllib.parse.quote(name),
        str(anySizeToBytes(dictionary.get("size", -1))),
        str(_safe_int(dictionary.get("seeds", -1), -1)),
        str(_safe_int(dictionary.get("leech", -1), -1)),
        str(dictionary.get("engine_url", "")).strip(),
        str(dictionary.get("desc_link", "")).strip(),
        str(_safe_int(dictionary.get("pub_date", -1), -1)),
    ))

    sys.stdout.buffer.write((outtext + "\n").encode("utf-8", errors="replace"))
    sys.stdout.buffer.flush()


_sizeUnitRegex: re.Pattern[str] = re.compile(r"^(?P<size>\d*\.?\d+) *(?P<unit>[a-z]+)?", re.IGNORECASE)


def anySizeToBytes(size_string: float | int | str) -> int:
    """
    Convert a string like '1 KB' to '1024' (bytes)
    """
    if isinstance(size_string, int):
        return size_string
    if isinstance(size_string, float):
        return round(size_string)

    cleaned = str(size_string).strip().replace(",", "")
    match = _sizeUnitRegex.match(cleaned)
    if match is None:
        return -1

    size = float(match.group('size'))
    unit = match.group('unit')

    if unit is not None:
        units_exponents = {'T': 40, 'G': 30, 'M': 20, 'K': 10}
        exponent = units_exponents.get(unit[0].upper(), 0)
        size *= 2**exponent

    return round(size)
