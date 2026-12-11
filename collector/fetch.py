"""HTTP 가져오기 — 호스트별 최소 간격과 429 재시도. 표준 라이브러리만 쓴다 (stdlib http와 이름이 겹치지 않게 fetch.py)."""
import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request

import os

DEFAULT_UA = "decision-radar-collector/0.1"   # 개인 식별 정보 없는 일반 이름 (HYO-271)
UA = DEFAULT_UA


def user_agent():
    """RADAR_USER_AGENT가 있으면 그 값 — 연락처를 요구하는 출처에 쓴다. 없으면 일반 이름."""
    return (os.environ.get("RADAR_USER_AGENT") or "").strip() or UA


class Fetcher:
    def __init__(self, min_interval=None, default_interval=1.0, retries=2, sleep=time.sleep, now=time.monotonic):
        self.min_interval = dict(min_interval or {})    # host -> 초
        self.default_interval = default_interval
        self.retries = retries
        self._last = {}
        self._sleep = sleep
        self._now = now
        self.log = []                                    # (url, status, 시도 횟수) — run.json에 남긴다
        self.redirects = []                              # (요청 url, 최종 url) — 따라간 리다이렉트. 출처 건강 검사가 도메인 이동을 본다 (HYO-172)

    def _wait(self, host):
        gap = self.min_interval.get(host, self.default_interval)
        last = self._last.get(host)
        if last is not None:
            remaining = gap - (self._now() - last)
            if remaining > 0:
                self._sleep(remaining)
        self._last[host] = self._now()

    def get(self, url, headers=None):
        return self._request(url, headers)

    def _request(self, url, headers=None, data=None):
        host = urllib.parse.urlparse(url).netloc
        attempt = 0
        while True:
            attempt += 1
            self._wait(host)
            req = urllib.request.Request(url, data=data, headers={"User-Agent": user_agent(), **(headers or {})})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    body = r.read()
                    self.log.append((url, r.status, attempt))
                    final = getattr(r, "url", None) or url   # HTTPResponse.url = 따라간 뒤의 최종 주소
                    if final != url:
                        self.redirects.append((url, final))
                    return r.status, body
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt <= self.retries:
                    wait = float(e.headers.get("Retry-After") or 0) or self.min_interval.get(host, 30) * 1.5
                    self._sleep(wait)
                    continue
                self.log.append((url, e.code, attempt))
                return e.code, e.read() if hasattr(e, "read") else b""
            except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as e:
                # 연결 끊김(RemoteDisconnected) · 불완전 응답(IncompleteRead)은 urllib이 URLError로 감싸지 않는다 —
                # 2026-12-03 AWS 수집이 이걸로 재시도 없이 죽었다 (HYO-313)
                if attempt <= self.retries:
                    self._sleep(5)
                    continue
                self.log.append((url, f"error: {type(e).__name__}", attempt))
                return None, b""

    def get_json(self, url, headers=None):
        st, body = self.get(url, headers)
        if st != 200:
            raise FetchError(url, st, body[:300])
        return json.loads(body)

    def post_json(self, url, payload, headers=None):
        """JSON 본문 POST (OSV querybatch). 재시도·간격·log는 get과 같다."""
        st, body = self._request(url, {"Content-Type": "application/json", **(headers or {})}, json.dumps(payload).encode("utf-8"))
        if st != 200:
            raise FetchError(url, st, body[:300])
        return json.loads(body)


class FetchError(Exception):
    def __init__(self, url, status, body):
        super().__init__(f"{status} {url} {body!r}")
        self.url, self.status, self.body = url, status, body
