"""Read-only catalogue load sample against a local staging stack only."""
import argparse
import asyncio
import math
import os
import time

import httpx


async def sample(level, rounds):
    durations = []
    failures = 0
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{os.getenv('WEB_API_PORT', '8000')}/api/v1/",
                                 timeout=10, trust_env=False) as client:
        async def worker():
            nonlocal failures
            for _ in range(rounds):
                start = time.perf_counter()
                try:
                    response = await client.get("equipment?page_size=12")
                    response.raise_for_status()
                    if not response.json()["items"]:
                        failures += 1
                except (httpx.HTTPError, ValueError, TypeError, KeyError):
                    failures += 1
                finally:
                    durations.append((time.perf_counter() - start) * 1000)

        await asyncio.gather(*(worker() for _ in range(level)))
    p95 = sorted(durations)[math.ceil(len(durations) * 0.95) - 1]
    print(f"concurrency={level} requests={len(durations)} failures={failures} p95_ms={p95:.1f}")
    return failures


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging", required=True, action="store_true")
    parser.add_argument("--rounds", type=int, default=3, choices=range(1, 11))
    args = parser.parse_args()
    for level in (10, 50, 100):
        if await sample(level, args.rounds):
            raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
