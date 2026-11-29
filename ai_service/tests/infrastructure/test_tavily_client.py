import asyncio
import json

import httpx

from app.infrastructure.cache.memory_cache_service import MemoryCacheService
from app.infrastructure.runtime.schema import SearchPolicy
from app.infrastructure.search.tavily_client import TavilyClient


def _policy(**overrides):
    values = {"depth": "advanced", "max_results": 5, "cache_ttl_seconds": 21600, "preferred_domains": ()}
    values.update(overrides)
    return SearchPolicy(**values)


def _result(url, title="t"):
    return {"url": url, "title": title, "content": "snippet"}


def _client(handler, policy=None, cache=None):
    return TavilyClient(api_key="test-key", policy=policy or _policy(), cache=cache,
                        transport=httpx.MockTransport(handler))


def test_tavily_sends_advanced_depth_and_max_results():
    sent = {}

    def handler(request):
        sent.update(json.loads(request.content))
        return httpx.Response(200, json={"results": [_result("https://a.com/x")]})

    outcome = asyncio.run(_client(handler).search("x", 5))
    assert sent["search_depth"] == "advanced"
    assert sent["max_results"] == 5
    assert outcome.status == "ok"
    assert outcome.query == "x"
    assert [s.domain for s in outcome.sources] == ["a.com"]


def test_tavily_failure_returns_failed_status():
    def unavailable(request):
        return httpx.Response(503, text="down")

    def timeout(request):
        raise httpx.TimeoutException("slow", request=request)

    assert asyncio.run(_client(unavailable).search("x", 5)).status == "failed"
    assert asyncio.run(_client(timeout).search("x", 5)).status == "failed"


def test_tavily_failure_is_not_cached():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(503, text="down")

    client = _client(handler, cache=MemoryCacheService())

    async def run():
        await client.search("x", 5)
        return await client.search("x", 5)

    assert asyncio.run(run()).status == "failed"
    assert len(calls) == 2


def test_tavily_without_key_is_unconfigured():
    def handler(request):  # pragma: no cover - ต้องไม่ถูกเรียก
        raise AssertionError("must not call Tavily without a key")

    client = TavilyClient(api_key="", policy=_policy(), transport=httpx.MockTransport(handler))
    assert asyncio.run(client.search("x", 5)).status == "unconfigured"


def test_tavily_empty_results_is_empty():
    def handler(request):
        return httpx.Response(200, json={"results": []})

    outcome = asyncio.run(_client(handler).search("x", 5))
    assert outcome.status == "empty"
    assert outcome.sources == []


def test_tavily_orders_preferred_domains_first():
    def handler(request):
        return httpx.Response(200, json={"results": [_result("https://a.com/1"), _result("https://www.sony.com/2"),
                                                     _result("https://b.com/3")]})

    outcome = asyncio.run(_client(handler, policy=_policy(preferred_domains=("sony.com",))).search("x", 5))
    assert [s.domain for s in outcome.sources] == ["sony.com", "a.com", "b.com"]


def test_tavily_caches_by_normalized_query():
    calls = []

    def handler(request):
        calls.append(json.loads(request.content)["query"])
        return httpx.Response(200, json={"results": [_result("https://a.com/1")]})

    client = _client(handler, cache=MemoryCacheService())

    async def run():
        first = await client.search("  Sony A7 IV ", 5)
        second = await client.search("sony a7 iv", 5)
        return first, second

    first, second = asyncio.run(run())
    assert len(calls) == 1
    assert first.status == second.status == "ok"
    assert [s.url for s in second.sources] == ["https://a.com/1"]


def test_tavily_never_logs_api_key(monkeypatch):
    from app.infrastructure.search import tavily_client

    logged = []

    class Recorder:
        def __getattr__(self, name):
            return lambda message, *args, **kwargs: logged.append(str(message) % args if args else str(message))

    # logger ของ service ปิด propagate จึงต้องแทนที่ตัว logger เพื่อตรวจข้อความที่ถูกเขียน
    monkeypatch.setattr(tavily_client, "logger", Recorder())

    def unavailable(request):
        return httpx.Response(503, text="echo test-key")

    def broken(request):
        raise httpx.ConnectError("failed with test-key", request=request)

    asyncio.run(_client(unavailable).search("x", 5))
    asyncio.run(_client(broken).search("x", 5))
    assert logged
    assert all("test-key" not in line for line in logged)


# ---------- codex-fix: แถวผลค้นที่ผิดรูปต้องเป็นความล้มเหลวที่กู้ได้ ไม่ใช่ exception ----------

def _json_client(body):
    return _client(lambda request: httpx.Response(200, json=body))


def test_tavily_null_or_non_list_results_is_failed():
    for body in ({"results": None}, {"results": "oops"}, ["not", "an", "object"], {"results": [None]}):
        assert asyncio.run(_json_client(body).search("x", 5)).status == "failed", body


def test_tavily_rows_with_null_fields_are_failed_when_none_valid():
    rows = [{"url": "https://a.com/x", "title": "t", "content": None},
            {"url": None, "title": "t", "content": "c"}, {"url": "https://b.com", "title": 3, "content": "c"}]
    assert asyncio.run(_json_client({"results": rows}).search("x", 5)).status == "failed"


def test_tavily_skips_malformed_rows_when_others_are_valid():
    rows = [{"url": "https://a.com/x", "title": "t", "content": None}, _result("https://b.com/y"), "junk"]
    outcome = asyncio.run(_json_client({"results": rows}).search("x", 5))
    assert outcome.status == "ok" and [s.url for s in outcome.sources] == ["https://b.com/y"]


def test_tavily_empty_results_stays_empty():
    assert asyncio.run(_json_client({"results": []}).search("x", 5)).status == "empty"
    assert asyncio.run(_json_client({}).search("x", 5)).status == "empty"


def test_tavily_non_json_body_is_failed():
    client = _client(lambda request: httpx.Response(200, text="<html>"))
    assert asyncio.run(client.search("x", 5)).status == "failed"
