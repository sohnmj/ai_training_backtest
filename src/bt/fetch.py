"""파일 캐시와 천천히 보내는 요청."""
import http.client
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

_last = 0.0  # 마지막 요청 시각
BACKOFF = (5, 10, 20, 40)


def cached(path: Path, get: Callable[[], bytes]) -> bytes:
    if path.exists():
        return path.read_bytes()
    body = get()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")  # 중간에 끊겨도 반쪽 파일이 캐시로 남지 않게
    tmp.write_bytes(body)
    tmp.replace(path)
    return body


def _send(request, timeout):
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def request(url, data=None, headers=None, check=lambda body: None, gap=1.0) -> bytes:
    """check가 ValueError를 내면 잘못된 응답으로 보고 다시 시도한다."""
    global _last
    for wait in (*BACKOFF, None):
        left = gap - (time.monotonic() - _last)
        if left > 0:
            time.sleep(left)
        try:
            _last = time.monotonic()
            body = _send(urllib.request.Request(url, data, headers or {}), 60)
            check(body)
            return body
        except (OSError, http.client.HTTPException, ValueError) as error:
            if wait is None:
                raise RuntimeError(f"{len(BACKOFF)}번 다시 시도했지만 실패: {url} {error}") from error
            time.sleep(wait)
