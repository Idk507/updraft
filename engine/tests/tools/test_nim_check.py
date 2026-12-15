from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
from updraft.tools import nim_check

BASE = "https://nim.test/v1"
KEY = "nvapi-TEST-KEY-NOT-REAL"
SSE_OK = (
    b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
    b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n'
    b"data: [DONE]\n\n"
)
CONFIG = """
[providers.nim]
base_url = "https://nim.test/v1"
api_key_env = "TEST_NIM_KEY"

[lanes.planner]
provider = "nim"
model = "vendor/vlm"
supports_images = true

[lanes.decide]
provider = "nim"
model = "<small text model, confirm ID>"
supports_images = false
timeout_ms = 400

[lanes.ground]
provider = "nim"
model = "vendor/vlm"
supports_images = true
"""


def sse(status: int = 200, body: bytes = SSE_OK) -> httpx.Response:
    return httpx.Response(status, content=body, headers={"content-type": "text/event-stream"})


@pytest.fixture
def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=BASE, headers={"Authorization": f"Bearer {KEY}"})


def test_test_image_is_a_valid_png_of_the_requested_size() -> None:
    import base64
    import struct

    raw = base64.b64decode(nim_check.make_png_b64(64, 32))
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", raw[16:24])
    assert (width, height) == (64, 32)


def test_image_size_argument_is_parsed_and_validated() -> None:
    assert nim_check.parse_size("640x400") == (640, 400)
    with pytest.raises(SystemExit):
        nim_check.parse_size("big")
    with pytest.raises(SystemExit):
        nim_check.parse_size("4x4")


@respx.mock
async def test_stream_without_a_token_keeps_the_first_raw_event_in_the_note(
    client: httpx.AsyncClient,
) -> None:
    body = b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\ndata: [DONE]\n\n'
    respx.post(f"{BASE}/chat/completions").mock(return_value=sse(body=body))
    result = await nim_check.probe(client, "vendor/vlm", None, wait_s=5)
    assert not result.ok
    assert "role" in result.note


@respx.mock
async def test_probe_reports_first_token_for_a_streaming_reply(client: httpx.AsyncClient) -> None:
    respx.post(f"{BASE}/chat/completions").mock(return_value=sse())
    result = await nim_check.probe(client, "vendor/vlm", None, wait_s=5)
    assert result.ok
    assert result.first_token_ms is not None and result.first_token_ms >= 0
    assert result.total_ms is not None and result.total_ms >= result.first_token_ms


@respx.mock
async def test_probe_records_retired_models_as_http_410(client: httpx.AsyncClient) -> None:
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(410, json={"detail": "gone"}))
    result = await nim_check.probe(client, "old/model", None, wait_s=5)
    assert not result.ok
    assert result.status == 410
    assert "gone" in result.note


@respx.mock
async def test_probe_retries_once_after_a_429(client: httpx.AsyncClient) -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(
        side_effect=[httpx.Response(429, json={}), sse()],
    )
    result = await nim_check.probe_with_retry(client, "vendor/vlm", None, wait_s=5, backoff_s=0, pause_s=0)
    assert result.ok
    assert route.call_count == 2


@respx.mock
async def test_lane_check_skips_placeholder_model_ids(client: httpx.AsyncClient) -> None:
    respx.post(f"{BASE}/chat/completions").mock(return_value=sse())
    spec = {"model": "<small text model, confirm ID>", "supports_images": False}
    row = await nim_check.check_lane(client, "decide", spec, image_b64="x", samples=1, pause_s=0)
    assert row["skipped"] == "placeholder model id"


@respx.mock
async def test_lane_check_reports_budget_and_image_acceptance(client: httpx.AsyncClient) -> None:
    respx.post(f"{BASE}/chat/completions").mock(return_value=sse())
    spec = {"model": "vendor/vlm", "supports_images": True, "timeout_ms": 60000}
    row = await nim_check.check_lane(client, "planner", spec, image_b64="abc", samples=2, pause_s=0)
    assert row["image_accepted"] is True
    assert row["within_budget"] is True
    assert row["text_median_ms"] is not None


@respx.mock
async def test_lane_check_flags_a_model_that_rejects_images(client: httpx.AsyncClient) -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        if b"image_url" in request.content:
            return httpx.Response(400, json={"detail": "images not supported"})
        return sse()

    respx.post(f"{BASE}/chat/completions").mock(side_effect=reply)
    spec = {"model": "vendor/text-only", "supports_images": True}
    row = await nim_check.check_lane(client, "ground", spec, image_b64="abc", samples=1, pause_s=0)
    assert row["image_accepted"] is False


@respx.mock
async def test_scan_lists_catalog_and_probes_only_matching_models(client: httpx.AsyncClient) -> None:
    respx.get(f"{BASE}/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "a/vl-one"}, {"id": "b/other"}]})
    )
    respx.post(f"{BASE}/chat/completions").mock(return_value=sse())
    rows = await nim_check.scan(client, "vl", image_b64="abc", pause_s=0)
    assert [r["model"] for r in rows] == ["a/vl-one"]
    assert rows[0]["text"]["ok"] and rows[0]["image"]["ok"]


@respx.mock
async def test_run_writes_a_report_and_never_contains_the_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "config.toml"
    cfg.write_text(CONFIG, encoding="utf-8")
    monkeypatch.setenv("TEST_NIM_KEY", KEY)
    respx.get(f"{BASE}/models").mock(return_value=httpx.Response(200, json={"data": [{"id": "vendor/vlm"}]}))
    respx.post(f"{BASE}/chat/completions").mock(return_value=sse())

    out = await nim_check.run(
        config=cfg, out_dir=tmp_path / "runs", filter_text="", scan_catalog=False, samples=1, pause_s=0
    )

    written = list((tmp_path / "runs").glob("nim-check-*.json"))
    assert len(written) == 1
    text = written[0].read_text(encoding="utf-8")
    assert KEY not in text
    assert json.loads(text)["lanes"][0]["lane"] == "planner"
    assert out["catalog_size"] == 1


async def test_run_fails_clearly_when_the_key_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "config.toml"
    cfg.write_text(CONFIG, encoding="utf-8")
    monkeypatch.delenv("TEST_NIM_KEY", raising=False)
    with pytest.raises(SystemExit, match="TEST_NIM_KEY"):
        await nim_check.run(
            config=cfg, out_dir=tmp_path, filter_text="", scan_catalog=False, samples=1, pause_s=0
        )
