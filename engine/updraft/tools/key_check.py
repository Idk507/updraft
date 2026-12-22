"""Ask NVIDIA whether the API key in the environment works. Used by the Settings window's "Test key" button.

It says nothing on stdout or stderr that could contain the key; the answer is the exit code.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import httpx

from updraft.providers.nim import load_lane

OK = 0
REJECTED = 10
OFFLINE = 11
UNSURE = 12


def check(config: Path, client: httpx.Client) -> int:
    lane = load_lane(config)
    key = os.environ.get(lane.api_key_env, "")
    if not key:
        return REJECTED
    answer = OFFLINE
    forbidden = False
    for model in lane.models:
        try:
            response = client.post(
                f"{lane.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={"model": model, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1},
                timeout=12,
            )
        except httpx.HTTPError:
            continue
        if response.status_code in (200, 429):  # 429: the key is fine, it is just being rate limited
            return OK
        if response.status_code == 401:
            return REJECTED
        forbidden = forbidden or response.status_code == 403  # may be this model only: try the next
        answer = UNSURE  # this model is unavailable or the service is unwell: try the next one
    return REJECTED if forbidden else answer


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the NVIDIA API key.")
    parser.add_argument("--config", type=Path, default=Path(__file__).resolve().parents[2] / "config.toml")
    args = parser.parse_args(argv)
    with httpx.Client() as client:
        return check(args.config, client)


if __name__ == "__main__":
    sys.exit(main())
