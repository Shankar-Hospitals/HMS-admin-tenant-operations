#!/usr/bin/env python3
"""Morning rush load test (HMS-R005): 50 staff with their pages open while patients arrive.

Every user keeps one page open and repeats that page's requests at the page's own interval. New patients go through
registration, token, vitals, call-in, notes and completion. After each step the pages that listen for it refresh within
2.5 seconds, as they do in the browser (frontend/src/hooks/useRefreshSoon.ts). Pass: p95 under 800 ms for reads and 1.5 s for writes, no 5xx and no timeout.

It creates made-up patients. Run it only against a test hospital, never against a hospital in use.

    export HMS_LOAD_CONFIG=/path/outside/the/repo/load.json
    python scripts/load/morning_rush.py --users 50 --minutes 30 --patients-per-hour 100 --test-hospital

load.json (keep it out of the repo, it holds test passwords):

    {"base_url": "http://127.0.0.1:8000/api/v1", "department_id": "...", "doctor_id": "...",
     "logins": {"reception": ["login", "password"], "nurse": [...], "doctor": [...], "pharmacy": [...],
                "lab": [...], "billing": [...]}}

The doctor needs a session today with room for the patients that will arrive; a full session answers 409, which is
reported apart. Exit code 1 when a limit is missed.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
import time
from collections import Counter, defaultdict

import httpx

READ_LIMIT, WRITE_LIMIT, TIMEOUT = 0.8, 1.5, 30.0

# page: (share of the users, role, [(path, params, seconds between requests, live updates that refresh it)])
BOTH, VISIT, NONE = {"queue", "visit"}, {"visit"}, set()
PAGES = {
    "queue": (0.16, "reception", [
        ("/queue", {}, 30, {"queue"}), ("/queue/summary", {}, 30, NONE), ("/billing/queue-bills", {}, 12, {"queue"}),
        ("/procedure-orders/pending", {"queue": "billing"}, 60, VISIT), ("/opinions/reception", {}, 60, VISIT)]),
    "patients": (0.10, "reception", [("/patients", {"search": "Load"}, 8, NONE)]),
    "nurse": (0.18, "nurse", [
        ("/visits", {"status": "WAITING_FOR_NURSE,IN_PRE_VITAL", "department_id": "{department}", "page_size": "200"}, 30, BOTH),
        ("/visits", {"status": "CONSULTATION_COMPLETED", "department_id": "{department}", "page_size": "200"}, 30, BOTH),
        ("/visits", {"status": "closed", "department_id": "{department}", "page_size": "200"}, 30, NONE),
        ("/pharmacy", {}, 20, NONE), ("/procedure-orders/pending", {"queue": "nurse"}, 60, VISIT)]),
    "doctor": (0.32, "doctor", [
        ("/visits", {"status": "vitals_done,in_consultation", "page_size": "200"}, 30, VISIT),
        ("/visits", {"status": "CONSULTATION_COMPLETED,closed", "page_size": "200"}, 30, NONE),
        ("/visits/cover", {}, 60, NONE), ("/opinions/incoming", {}, 60, NONE), ("/opinions/mine", {}, 60, NONE),
        ("/lab/critical-alerts", {}, 60, NONE)]),
    "pharmacy": (0.10, "pharmacy", [("/pharmacy", {}, 30, VISIT)]),
    "lab": (0.06, "lab", [("/lab", {}, 30, VISIT), ("/lab/critical-alerts", {}, 60, NONE)]),
    "billing": (0.08, "billing", [("/billing", {}, 15, NONE)]),
}
VITALS = dict(temperature=37.0, pulse=72, respiratory_rate=16, bp_systolic=120, bp_diastolic=80, spo2=98, pain_score=1,
              height=165, weight=60, blood_glucose=96, chief_complaint="fever", known_no_allergies=True,
              general_condition="Stable", level_of_consciousness="Alert", nurse_notes="ok", status="completed")


class Rush:
    def __init__(self, config: dict, args: argparse.Namespace):
        self.config, self.args = config, args
        self.tokens: dict[str, str] = {}
        self.login_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.times: dict[tuple[str, str], list[float]] = defaultdict(list)
        self.problems: Counter = Counter()
        self.refused: Counter = Counter()
        self.open_pages: list[tuple[set, asyncio.Event]] = []   # each page: the live updates it has not handled yet
        self.finished = 0
        # uvicorn closes a connection after 5 idle seconds; let go of it sooner than that, so none is reused as it closes.
        self.client = httpx.AsyncClient(timeout=TIMEOUT, limits=httpx.Limits(
            max_connections=args.users * 6, keepalive_expiry=2))

    async def login(self, role: str, stale: str | None = None) -> str:
        async with self.login_locks[role]:
            if self.tokens.get(role) in (None, stale):
                login_id, password = self.config["logins"][role]
                reply = await self.client.post(self.config["base_url"] + "/auth/login", json={"login_id": login_id, "password": password})
                if reply.status_code != 200:
                    raise SystemExit(f"Sign-in failed for {role}: HTTP {reply.status_code}")
                self.tokens[role] = reply.json()["access_token"]
            return self.tokens[role]

    async def call(self, role: str, method: str, path: str, *, name: str | None = None, **kwargs):
        name, kind = name or path, "read" if method == "GET" else "write"
        token = await self.login(role)
        for _ in range(2):
            started = time.perf_counter()
            try:
                reply = await self.client.request(method, self.config["base_url"] + path, headers={"Authorization": f"Bearer {token}"}, **kwargs)
            except httpx.HTTPError as exc:
                self.problems[f"{method} {name}: {type(exc).__name__}"] += 1
                return None
            finally:
                taken = time.perf_counter() - started
            if reply.status_code != 401:
                break
            token = await self.login(role, stale=token)
        self.times[(kind, f"{method} {name}")].append(taken)
        if reply.status_code == 409:
            self.refused[f"{method} {name}"] += 1
        elif reply.status_code >= 400:
            self.problems[f"{method} {name}: HTTP {reply.status_code}"] += 1
        return reply.json() if reply.status_code < 400 else None

    def announce(self, *updates: str) -> None:
        for waiting, event in self.open_pages:
            waiting.update(updates)
            event.set()

    async def page(self, page: str, end: float) -> None:
        _, role, requests = PAGES[page]
        refresh = asyncio.Event()
        updates: set[str] = set()
        listens = set().union(*(live for *_, live in requests))
        self.open_pages.append((updates, refresh))
        await asyncio.sleep(random.uniform(0, min(30, self.args.minutes * 10)))    # people do not sign in together
        due = [0.0] * len(requests)
        while time.monotonic() < end:
            now = time.monotonic()
            if updates & listens:
                await asyncio.sleep(random.uniform(0.2, 2.5))
            arrived = set(updates)
            updates.clear()
            refresh.clear()
            batch = []
            for i, (path, params, every, live) in enumerate(requests):
                if arrived & live or now >= due[i]:
                    due[i] = now + every
                    params = {k: v.replace("{department}", self.config["department_id"]) for k, v in params.items()}
                    batch.append(self.call(role, "GET", path, params=params,
                                           name=path + (f" {params['status']}" if "status" in params else "")))
            await asyncio.gather(*batch)
            try:
                await asyncio.wait_for(refresh.wait(), max(0.05, min(min(due), end) - time.monotonic()))
            except asyncio.TimeoutError:
                pass

    async def patient(self, number: int) -> None:
        """One patient from registration to the end of the consultation, with pauses between the steps."""
        async def pause():
            await asyncio.sleep(random.uniform(1, 6))
        patient = await self.call("reception", "POST", "/patients", json={
            "first_name": "Load", "last_name": f"Test{number}", "gender": random.choice(("female", "male")), "age": random.randint(1, 90),
            "phone": f"9{random.randint(0, 999_999_999):09d}"})
        if patient is None:
            return
        await pause()
        token = await self.call("reception", "POST", "/queue", json={
            "patient_id": patient["id"], "queue_type": "consultation", "department_id": self.config["department_id"],
            "doctor_id": self.config["doctor_id"], "priority": random.choice(("normal",) * 9 + ("senior_citizen",))})
        if token is None:
            return
        visit = token["visit_id"]
        self.announce("queue", "visit")
        await pause()
        if await self.call("nurse", "POST", "/vitals", json={"visit_id": visit, **VITALS}) is None:
            return
        self.announce("queue", "visit")
        await pause()
        if await self.call("doctor", "PATCH", f"/visits/{visit}/status", name="/visits/{id}/status", json={"status": "IN_CONSULTATION"}) is None:
            return
        self.announce("visit")
        await pause()
        notes = {"chief_complaint": "fever", "final_diagnosis": "Viral fever"}
        await self.call("doctor", "POST", "/consultations", json={"visit_id": visit, "status": "draft", **notes})
        await pause()
        if await self.call("doctor", "PATCH", f"/consultations/{visit}", name="/consultations/{id}", json={"status": "completed", **notes}):
            self.finished += 1
        self.announce("queue", "visit")

    async def arrivals(self, end: float) -> None:
        running, number = [], int(time.time()) % 1_000_000 * 10_000
        while time.monotonic() < end - 35:           # time for the last patient to finish
            number += 1
            running.append(asyncio.create_task(self.patient(number)))
            await asyncio.sleep(random.expovariate(self.args.patients_per_hour / 3600))
        await asyncio.gather(*running)

    async def run(self) -> bool:
        users = [name for name, (share, *_) in PAGES.items() for _ in range(max(1, round(share * self.args.users)))]
        for role in self.config["logins"]:
            await self.login(role)
        end = time.monotonic() + self.args.minutes * 60
        await asyncio.gather(self.arrivals(end), *(self.page(name, end) for name in users))
        await self.client.aclose()
        return self.report(len(users))

    def report(self, users: int) -> bool:
        def at(values: list[float], share: float) -> float:
            return values[min(len(values) - 1, int(len(values) * share))]
        passed = not self.problems
        print(f"{users} users, {self.args.minutes:g} minutes, {self.finished} patients seen to the end")
        for kind, limit in (("read", READ_LIMIT), ("write", WRITE_LIMIT)):
            values = sorted(t for (k, _), ts in self.times.items() if k == kind for t in ts)
            if not values:
                print(f"{kind}s: none made")
                passed = False
                continue
            ok = at(values, 0.95) < limit
            passed &= ok
            print(f"{kind}s: {len(values)}, p50 {at(values, .5) * 1000:.0f} ms, p95 {at(values, .95) * 1000:.0f} ms, "
                  f"p99 {at(values, .99) * 1000:.0f} ms, slowest {values[-1] * 1000:.0f} ms (limit for p95 {limit * 1000:.0f} ms: {'ok' if ok else 'MISSED'})")
        for (_, name), values in sorted(self.times.items(), key=lambda item: -at(sorted(item[1]), 0.95)):
            values.sort()
            print(f"  {name:44s} {len(values):6d}  p50 {at(values, .5) * 1000:5.0f}  p95 {at(values, .95) * 1000:5.0f}")
        print("Refused (409):", dict(self.refused) or "none")
        print("Problems:", dict(self.problems) or "none")
        print("PASSED" if passed else "FAILED")
        return passed


def main() -> None:
    parser = argparse.ArgumentParser(description="Morning rush load test. Only for a test hospital.")
    parser.add_argument("--users", type=int, default=50)
    parser.add_argument("--minutes", type=float, default=30)
    parser.add_argument("--patients-per-hour", type=float, default=100)
    parser.add_argument("--test-hospital", action="store_true", help="confirm that the config names a test hospital")
    args = parser.parse_args()
    if not args.test_hospital:
        parser.error("this creates patients: confirm with --test-hospital that the config names a test hospital")
    path = os.environ.get("HMS_LOAD_CONFIG")
    if not path:
        parser.error("set HMS_LOAD_CONFIG to the config file")
    with open(path, encoding="utf-8") as handle:
        config = json.load(handle)
    sys.exit(0 if asyncio.run(Rush(config, args).run()) else 1)


if __name__ == "__main__":
    main()
