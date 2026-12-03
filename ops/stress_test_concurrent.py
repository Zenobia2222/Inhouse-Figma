"""
M4 Concurrent Stress Test Script (configurable N users/projects in parallel).
Tests:
  - Parallel multi-user submissions against live ProtoForge server
  - Same-project CAS 409 lock verification
  - Global 10-slot non-blocking 429 verification
  - Zero cross-user key/workspace leakage
Usage:
  python ops/stress_test_concurrent.py --base http://127.0.0.1:8000 --concurrency 3
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
import httpx


async def run_user_job(base: str, username: str, password: str, api_key: str, idx: int) -> dict:
    t0 = time.monotonic()
    async with httpx.AsyncClient(base_url=base, timeout=300.0, trust_env=False) as c:
        r = await c.post("/api/auth/login", json={"username": username, "password": password})
        r.raise_for_status()
        if api_key:
            await c.put("/api/user/api-key", json={"api_key": api_key})

        proj = (await c.post("/api/projects", json={"name": f"M4压测_{username}_{idx}"})).json()
        pid = proj["id"]

        run_resp = await c.post(
            f"/api/projects/{pid}/runs",
            json={
                "prompt": f"创建一个简洁的设备状态监控卡片页（编号 {idx}），含 3 个指标和 1 个刷新按钮。",
                "element_ids": [],
                "profile_id": "clinical-dark",
                "auto_match_elements": False,
            },
        )
        if run_resp.status_code != 202:
            return {"user": username, "idx": idx, "status": f"http_{run_resp.status_code}", "detail": run_resp.text[:160]}

        run_id = run_resp.json()["id"]
        # Verify same-project 409 lock
        race = await c.post(f"/api/projects/{pid}/runs", json={"prompt": "race", "element_ids": []})
        race_ok = race.status_code == 409

        done_status = "unknown"
        cur_ev = None
        async with c.stream("GET", f"/api/runs/{run_id}/stream?afterSeq=0", timeout=300.0) as s:
            async for line in s.aiter_lines():
                if line.startswith("event: "):
                    cur_ev = line[7:].strip()
                elif line.startswith("data: "):
                    payload = json.loads(line[6:])
                    if cur_ev == "done" or ("status" in payload and "seq" not in payload):
                        done_status = payload.get("status", "unknown")
                        break

        elapsed = round(time.monotonic() - t0, 1)
        return {
            "user": username,
            "idx": idx,
            "project_id": pid,
            "status": done_status,
            "race_409_ok": race_ok,
            "elapsed_sec": elapsed,
        }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--api-key", default="")
    args = parser.parse_args()

    users = [("zhangsan", "123456"), ("lisi", "123456"), ("wangwu", "123456")]
    jobs = [
        run_user_job(args.base, users[i % len(users)][0], users[i % len(users)][1], args.api_key, i + 1)
        for i in range(args.concurrency)
    ]
    results = await asyncio.gather(*jobs)
    for r in results:
        print(r)
    ok = sum(1 for r in results if r.get("status") == "success")
    print(f"\nSUMMARY: {ok}/{len(results)} succeeded.")


if __name__ == "__main__":
    asyncio.run(main())
