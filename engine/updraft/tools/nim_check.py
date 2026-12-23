"""/nim-check: verify NVIDIA NIM access and measure time to first token on this machine.

    uv run python -m updraft.tools.nim_check              # configured lanes
    uv run python -m updraft.tools.nim_check --scan vl    # also probe catalog models matching "vl"

Reads `engine/config.toml` (falls back to `config.example.toml`), takes the key from the environment
variable named by `providers.nim.api_key_env` (never printed or written) and writes
`bench/runs/nim-check-<date>.json`.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import datetime as dt
import json
import os
import statistics
import struct
import sys
import time
import tomllib
import zlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx

TEXT_PROMPT = (
    "The user said: 'click the Send button'. Is the user addressing the assistant? Answer yes or no."
)
IMAGE_PROMPT = "Answer with one word: what colour is the bar at the top of this screenshot?"


@dataclass
class ProbeResult:
    ok: bool
    status: int
    note: str = ""
    first_event_ms: float | None = None
    first_token_ms: float | None = None
    total_ms: float | None = None


def make_png_b64(width: int = 1280, height: int = 800) -> str:
    """A synthetic screenshot-like PNG (blue title bar, grey sidebar, text-like lines), stdlib only."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw = bytearray()
    for y in range(height):
        raw.append(0)
        row = bytearray(b"\xff" * (width * 3))
        if y < 48:
            row[:] = bytes((0x1F, 0x4E, 0xA8)) * width
        else:
            for x in range(min(180, width)):
                row[x * 3 : x * 3 + 3] = b"\xe6\xe6\xe6"
            if y > 100 and y % 24 < 3:
                for x in range(220, max(220, width - 180)):
                    if (x // 7) % 3:
                        row[x * 3 : x * 3 + 3] = b"\x30\x30\x30"
        raw += row
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
        + chunk(b"IEND", b"")
    )
    return base64.b64encode(png).decode()


async def probe(client: httpx.AsyncClient, model: str, image_b64: str | None, wait_s: float) -> ProbeResult:
    content: Any
    if image_b64:
        content = [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_b64}"}},
            {"type": "text", "text": IMAGE_PROMPT},
        ]
    else:
        content = TEXT_PROMPT
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": 8,
        "stream": True,
    }
    t0 = time.perf_counter()
    first_event: float | None = None
    first_token: float | None = None
    first_raw = ""
    try:
        async with client.stream(
            "POST", "/chat/completions", json=payload, timeout=httpx.Timeout(wait_s, connect=10)
        ) as resp:
            if resp.status_code != 200:
                body = (await resp.aread())[:160].decode(errors="replace").replace("\n", " ")
                return ProbeResult(False, resp.status_code, body)
            async for line in resp.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                first_raw = first_raw or data[:120]
                now = (time.perf_counter() - t0) * 1000
                if first_event is None:
                    first_event = now
                try:
                    obj = json.loads(data)
                except ValueError:
                    continue
                if first_token is None:
                    for choice in obj.get("choices", []):
                        delta = choice.get("delta") or {}
                        if delta.get("content") or delta.get("reasoning_content") or delta.get("reasoning"):
                            first_token = now
                            break
    except httpx.TimeoutException:
        return ProbeResult(False, 0, f"timeout >{wait_s:.0f}s")
    except httpx.HTTPError as exc:
        return ProbeResult(False, 0, f"{type(exc).__name__}: {str(exc)[:80]}")
    total = (time.perf_counter() - t0) * 1000
    if first_token is None:
        note = f"stream ended without a token; first event: {first_raw}" if first_raw else "empty stream"
        return ProbeResult(False, 200, note, first_event, None, total)
    return ProbeResult(True, 200, "", first_event, first_token, total)


async def probe_with_retry(
    client: httpx.AsyncClient,
    model: str,
    image_b64: str | None,
    wait_s: float,
    backoff_s: float = 10.0,
    pause_s: float = 0.8,
) -> ProbeResult:
    result = await probe(client, model, image_b64, wait_s)
    if result.status == 429:
        await asyncio.sleep(backoff_s)
        result = await probe(client, model, image_b64, wait_s)
    await asyncio.sleep(pause_s)
    return result


def _median(results: list[ProbeResult]) -> float | None:
    values = [r.first_token_ms for r in results if r.ok and r.first_token_ms is not None]
    return statistics.median(values) if values else None


async def check_lane(
    client: httpx.AsyncClient,
    lane: str,
    spec: dict[str, Any],
    image_b64: str,
    samples: int,
    pause_s: float,
) -> dict[str, Any]:
    model = str(spec.get("model", ""))
    if model.startswith("<") or not model:
        return {"lane": lane, "model": model, "skipped": "placeholder model id"}
    if spec.get("provider", "nim") != "nim":
        return {"lane": lane, "model": model, "skipped": "provider is not nim"}
    text = [await probe_with_retry(client, model, None, 20, pause_s=pause_s) for _ in range(samples)]
    image: list[ProbeResult] = []
    if spec.get("supports_images"):
        image = [
            await probe_with_retry(client, model, image_b64, 60, pause_s=pause_s) for _ in range(samples)
        ]
    text_median = _median(text)
    budget = spec.get("timeout_ms")
    return {
        "lane": lane,
        "model": model,
        "text": [asdict(r) for r in text],
        "image": [asdict(r) for r in image],
        "text_median_ms": text_median,
        "image_median_ms": _median(image),
        "image_accepted": (any(r.ok for r in image) if image else None),
        "budget_ms": budget,
        "within_budget": (text_median is not None and text_median <= budget) if budget else None,
    }


async def list_catalog(client: httpx.AsyncClient) -> list[str]:
    resp = await client.get("/models", timeout=30)
    resp.raise_for_status()
    return sorted(str(m["id"]) for m in resp.json().get("data", []))


async def scan(
    client: httpx.AsyncClient, filter_text: str, image_b64: str, pause_s: float
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for model in await list_catalog(client):
        if filter_text.lower() not in model.lower():
            continue
        text = await probe_with_retry(client, model, None, 20, pause_s=pause_s)
        image = await probe_with_retry(client, model, image_b64, 60, pause_s=pause_s) if text.ok else None
        rows.append({"model": model, "text": asdict(text), "image": asdict(image) if image else None})
    return rows


def parse_size(text: str) -> tuple[int, int]:
    width, _, height = text.lower().partition("x")
    if not (width.isdigit() and height.isdigit()) or int(width) < 16 or int(height) < 16:
        raise SystemExit(f"--image-size must look like 1280x800, got {text!r}")
    return int(width), int(height)


def _write_report(report: dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"nim-check-{dt.datetime.now(dt.UTC).date().isoformat()}.json"
    path.write_text(json.dumps(report, indent=1), encoding="utf-8")
    return path


def load_config(path: Path) -> dict[str, Any]:
    with path.open("rb") as fh:
        return tomllib.load(fh)


async def run(
    *,
    config: Path,
    out_dir: Path,
    filter_text: str,
    scan_catalog: bool,
    samples: int,
    pause_s: float,
    image_size: tuple[int, int] = (1280, 800),
) -> dict[str, Any]:
    cfg = load_config(config)
    nim = cfg["providers"]["nim"]
    key_env = str(nim["api_key_env"])
    key = os.environ.get(key_env, "")
    if not key:
        raise SystemExit(f'{key_env} is not set. Run: setx {key_env} "nvapi-..." and open a new terminal.')
    image = make_png_b64(*image_size)
    report: dict[str, Any] = {
        "date": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "base_url": nim["base_url"],
        "config": config.name,
    }
    async with httpx.AsyncClient(
        base_url=nim["base_url"], headers={"Authorization": f"Bearer {key}"}
    ) as client:
        try:
            catalog = await list_catalog(client)
            report["catalog_size"] = len(catalog)
            report["catalog_matches"] = [m for m in catalog if filter_text.lower() in m.lower()]
        except httpx.HTTPError as exc:
            report["catalog_size"] = None
            report["catalog_error"] = f"{type(exc).__name__}: {str(exc)[:80]}"
        report["lanes"] = [
            await check_lane(client, lane, spec, image, samples, pause_s)
            for lane, spec in cfg.get("lanes", {}).items()
        ]
        if scan_catalog:
            report["scan"] = await scan(client, filter_text, image, pause_s)
    path = await asyncio.to_thread(_write_report, report, out_dir)
    report["written_to"] = str(path)
    return report


def _fmt(value: float | None) -> str:
    return "-" if value is None else f"{value:.0f} ms"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check NVIDIA NIM access and time to first token.")
    parser.add_argument("filter", nargs="?", default="", help="only catalog IDs containing this text")
    parser.add_argument(
        "--scan", action="store_true", help="probe every catalog model that matches the filter"
    )
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--image-size", default="1280x800", help="test image WxH, e.g. 640x400")
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=Path("bench/runs"))
    args = parser.parse_args(argv)

    config = args.config
    if config is None:
        config = Path("engine/config.toml")
        if not config.exists():
            config = Path("engine/config.example.toml")
            print("engine/config.toml not found; using config.example.toml", file=sys.stderr)

    report = asyncio.run(
        run(
            config=config,
            out_dir=args.out_dir,
            filter_text=args.filter,
            scan_catalog=args.scan,
            samples=args.samples,
            pause_s=0.8,
            image_size=parse_size(args.image_size),
        )
    )
    print(f"catalog: {report.get('catalog_size')} models")
    print(f"{'lane':<10} {'model':<52} {'text':>9} {'image':>9}  notes")
    for row in report["lanes"]:
        if "skipped" in row:
            print(f"{row['lane']:<10} {row['model']:<52} {'-':>9} {'-':>9}  skipped: {row['skipped']}")
            continue
        notes = []
        if row["image_accepted"] is False:
            notes.append("image rejected")
        if row["within_budget"] is False:
            notes.append(f"over {row['budget_ms']} ms budget")
        print(
            f"{row['lane']:<10} {row['model']:<52} {_fmt(row['text_median_ms']):>9} "
            f"{_fmt(row['image_median_ms']):>9}  {', '.join(notes)}"
        )
    for row in report.get("scan", []):
        t, i = row["text"], row["image"]
        t_ms = _fmt(t["first_token_ms"]) if t["ok"] else f"{t['status']}"
        i_ms = "-" if i is None else (_fmt(i["first_token_ms"]) if i["ok"] else f"{i['status']}")
        print(f"scan       {row['model']:<52} {t_ms:>9} {i_ms:>9}")
    print(f"written to {report['written_to']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
