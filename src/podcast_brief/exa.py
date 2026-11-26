"""Exa hosted MCP over plain HTTP JSON-RPC, authenticated with EXA_API_KEY (required).
EXA_MCP_URL points the client at another endpoint that speaks the same protocol, such as a local proxy."""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .parse import ExaError, parse_sse, split_fetch_results, tool_text

MCP_URL = "https://mcp.exa.ai/mcp"
FETCH_MAX_CHARS = 400_000  # ~120k chars for a 90-minute episode; 3-hour shows need more


class MissingKey(ExaError):
    """EXA_API_KEY is not set. Keyless calls hit Exa's free daily cap, so runs refuse to start."""


class RateLimited(ExaError):
    """Still rate limited after all retries."""


@dataclass
class Exa:
    api_key: str | None = field(default_factory=lambda: os.environ.get("EXA_API_KEY") or None)
    url: str = field(default_factory=lambda: os.environ.get("EXA_MCP_URL") or MCP_URL)
    retries: int = 5
    timeout: float = 120
    max_wait: float = 120  # longest sleep; a longer Retry-After (the daily quota) aborts instead
    calls: int = 0
    rate_limited: int = 0
    retried: int = 0
    _id: int = 0

    def __post_init__(self) -> None:
        if not self.api_key:
            raise MissingKey("EXA_API_KEY is not set; run with `uv run --env-file .env podcast-brief …`")

    def call(self, tool: str, arguments: dict) -> str:
        self._id += 1
        payload = json.dumps({"jsonrpc": "2.0", "id": self._id, "method": "tools/call",
                              "params": {"name": tool, "arguments": arguments}}).encode()
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "User-Agent": "podcast-brief/0.1"}  # Cloudflare rejects urllib's default agent (error 1010)
        headers["Authorization"] = f"Bearer {self.api_key}"  # the form Exa's 429 message prescribes
        delay = 2.0
        for attempt in range(self.retries + 1):
            self.calls += 1
            req = urllib.request.Request(self.url, data=payload, headers=headers, method="POST")
            limited = False
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return tool_text(parse_sse(resp.read().decode()))
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    self.rate_limited += 1
                    limited = True
                    wait = _retry_after(e.headers.get("Retry-After"), delay)
                    if wait > self.max_wait:  # the daily quota, not the per-second one: waiting won't help
                        raise RateLimited(f"Exa rate limit; retry after {wait / 3600:.1f}h") from e
                elif e.code >= 500:
                    wait = delay
                else:
                    raise ExaError(f"HTTP {e.code}: {e.read()[:300]!r}") from e
                err: Exception = e
            except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as e:
                wait, err = delay, e
            if attempt == self.retries:
                cls = RateLimited if limited else ExaError
                raise cls(f"{tool} failed after {attempt + 1} attempts: {err}") from err
            self.retried += 1
            wait = min(wait, self.max_wait)
            print(f"exa: {err}; retrying in {wait:.0f}s", file=sys.stderr)
            time.sleep(wait)
            delay *= 2
        raise AssertionError("unreachable")

    def fetch(self, url: str, max_chars: int = FETCH_MAX_CHARS) -> str:
        return self.call("web_fetch_exa", {"urls": [url], "maxCharacters": max_chars})

    def fetch_many(self, urls: list[str], max_chars: int) -> tuple[dict[str, str], dict[str, str]]:
        """One call for several pages (the rate limit counts calls): ({url: text}, {url: Exa error tag}).
        URLs in neither dict (call failed, reply not split as expected) are left to single fetches."""
        try:
            return split_fetch_results(self.call("web_fetch_exa", {"urls": urls, "maxCharacters": max_chars}))
        except RateLimited:
            raise
        except ExaError as e:
            print(f"exa: batch fetch failed ({e}); fetching one by one", file=sys.stderr)
            return {}, {}

    def search(self, query: str, objective: str, num_results: int = 10) -> str:
        return self.call("web_search_exa", {"query": query, "objective": objective, "numResults": num_results})


def _retry_after(value: str | None, default: float) -> float:
    try:
        return max(float(value), 1.0) if value else default
    except ValueError:
        return default
