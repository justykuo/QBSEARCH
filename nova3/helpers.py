# VERSION: 1.61
# qBittorrent nova3 compatible helpers with timeout control and compatibility aliases.

import datetime
import gzip
import html
import http.cookiejar
import io
import logging
import os
import socket
import ssl
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Any, Optional, cast

import socks

_logger = logging.getLogger(__name__)


def _getBrowserUserAgent() -> str:
    """
    Disguise as browser to circumvent website blocking
    """
    baseDate = datetime.date(2026, 10, 13)
    baseVersion = 158
    nowDate = datetime.datetime.now(datetime.UTC).date()
    nowVersion = baseVersion + ((nowDate - baseDate).days // 15)
    return f"Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:{nowVersion}.0) Gecko/20100101 Firefox/{nowVersion}.0"


_headers: dict[str, str] = {'User-Agent': _getBrowserUserAgent()}
headers: dict[str, str] = _headers
_original_socket = socket.socket


def _get_timeout() -> float:
    raw = os.environ.get("QBT_SEARCH_TIMEOUT", "15")
    try:
        val = float(raw)
        return val if val > 0 else 15.0
    except ValueError:
        return 15.0


def enable_socks_proxy(enable: bool) -> None:
    if enable:
        socksURL = os.environ.get("qbt_socks_proxy")
        if socksURL is not None:
            parts = urllib.parse.urlsplit(socksURL)
            resolveHostname = (parts.scheme == "socks4a") or (parts.scheme == "socks5h")
            if (parts.scheme == "socks4") or (parts.scheme == "socks4a"):
                socks.setdefaultproxy(socks.PROXY_TYPE_SOCKS4, parts.hostname, parts.port, resolveHostname)
                socket.socket = cast(type[socket.socket], socks.socksocket)  # type: ignore[misc]
            elif (parts.scheme == "socks5") or (parts.scheme == "socks5h"):
                socks.setdefaultproxy(socks.PROXY_TYPE_SOCKS5, parts.hostname, parts.port, resolveHostname, parts.username, parts.password)
                socket.socket = cast(type[socket.socket], socks.socksocket)  # type: ignore[misc]
    else:
        socket.socket = _original_socket  # type: ignore[misc]


htmlentitydecode = html.unescape


def _decode_gzip(data: bytes) -> bytes:
    if data[:2] == b'\x1f\x8b':
        with io.BytesIO(data) as compressedStream, gzip.GzipFile(fileobj=compressedStream) as gzipper:
            return gzipper.read()
    return data


def retrieve_url(
    url: str,
    custom_headers: Mapping[str, str] = {},
    request_data: Optional[Any] = None,
    ssl_context: Optional[ssl.SSLContext] = None,
    unescape_html_entities: bool = True,
) -> str:
    """
    Return the content of the url page as a string
    """
    request = urllib.request.Request(url, request_data, {**_headers, **custom_headers})
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        urllib.request.HTTPSHandler(context=ssl_context),
    )

    try:
        with opener.open(request, timeout=_get_timeout()) as response:
            contentType = response.getheader('Content-Type', '')
            data: bytes = response.read()
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        _logger.warning(f"Retrieve URL error. Reason: '{exc}'. URL: '{url}'.")
        return ""

    try:
        data = _decode_gzip(data)
    except OSError:
        pass

    charset = 'utf-8'
    try:
        charset_part = contentType.split('charset=', 1)[1].split(';', 1)[0].strip().strip('"\'')
        if charset_part:
            charset = charset_part
    except IndexError:
        pass

    try:
        dataStr = data.decode(charset, 'replace')
    except LookupError:
        dataStr = data.decode('utf-8', 'replace')

    if unescape_html_entities:
        dataStr = html.unescape(dataStr)

    return dataStr


def download_file(
    url: str,
    referer: Optional[str] = None,
    ssl_context: Optional[ssl.SSLContext] = None,
) -> str:
    """
    Download file at url and write it to a file, return both the path to the file and the url
    """
    request = urllib.request.Request(url, headers=_headers)
    if referer is not None:
        request.add_header('referer', referer)

    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        urllib.request.HTTPSHandler(context=ssl_context),
    )
    with opener.open(request, timeout=_get_timeout()) as response:
        data = response.read()

    try:
        data = _decode_gzip(data)
    except OSError:
        pass

    fileHandle, path = tempfile.mkstemp(suffix=".torrent")
    with os.fdopen(fileHandle, "wb") as file:
        file.write(data)

    return f"{path} {url}"
