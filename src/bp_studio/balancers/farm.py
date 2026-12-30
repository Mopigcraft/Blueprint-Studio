"""Several jobs of the builder at once, each in a process of its own; only this process writes the file.

A job is a name ("first 3-5", "sizes 3-4 reach 4", "unlimited 2-6", "turbo columns 5-9"). Its process gets the layouts
of that pair on its input and says on its output what it keeps (lines starting with "@"), so that nothing found is lost
when it is stopped. In the file, `seconds` adds up the time of every job and `running` lists the pairs being counted now.
"""

from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
from typing import Any

import psutil

from bp_studio.balancers import store

FIRST = 150.0  # seconds a pair gets when everything is gone through; those that need more come back after that
LATER = 900.0
MEMORY = 5.6e9  # bytes of all processes together: above it the biggest job is ended (the limit is 6 GB)


def pair_of(name: str) -> tuple[int, int]:
    n, m = next(word for word in name.split() if "-" in word).split("-")
    return int(n), int(m)


class Plan:
    """What is still to do, in order, and what becomes of a job that ended."""

    def __init__(self, data: dict[str, Any], most: int, later: float = LATER) -> None:
        self.data, self.later = data, later
        pairs = [(n, m) for m in range(2, most + 1) for n in range(1, m + 1)]
        # a "first" without anything to show for it is not done
        data["done"] = [x for x in data["done"] if not x.startswith("first ") or self.covered(x)]
        done = set(data["done"])
        self.first: deque[str] = deque()
        self.late: deque[str] = deque()
        for n, m in pairs:
            name = f"first {n}-{m}"
            if name not in done:  # one that has had the short turn in an earlier run goes straight to the long ones
                (self.late if data["seconds"].get(name, 0.0) >= FIRST else self.first).append(name)
        more = [f"sizes {n}-{m} reach 4" for n, m in pairs] + [f"sizes {n}-{m} reach 10" for n, m in pairs]
        more += [f"unlimited {n}-{m}" for n, m in pairs] + [f"sizes {n}-{m} reach {r}" for r in (6, 8) for n, m in pairs]
        more += [f"turbo columns {n}-{m}" for n, m in pairs]
        self.more = deque(x for x in more if x not in done)

    def covered(self, name: str) -> bool:
        n, m = pair_of(name)
        return any((x["n"], x["m"]) == (n, m) for x in self.data["layouts"])

    def next(self) -> tuple[str, float | None] | None:
        if self.first:
            return self.first.popleft(), FIRST
        if self.late:
            return self.late.popleft(), self.later
        while self.more:
            name = self.more.popleft()
            if self.covered(name):  # without one layout of a pair there is no point in looking for more
                return name, None
        return None

    def ended(self, name: str, status: str, limit: float | None, spent: float) -> None:
        """`status`: "done", "late" (out of time), "failed" or "stopped"."""
        self.data["seconds"][name] = round(self.data["seconds"].get(name, 0.0) + spent, 1)
        first = name.startswith("first ")
        if (first and self.covered(name)) or (status == "done" and not first):
            self.data["done"].append(name)
        elif first and limit == FIRST and status != "stopped":
            self.late.append(name)


class _Job:
    def __init__(self, name: str, limit: float | None, data: dict[str, Any], said: queue.Queue, threads: int) -> None:
        self.name, self.limit, self.started, self.status = name, limit, time.monotonic(), "failed"
        env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        self.process = subprocess.Popen([sys.executable, "-m", "bp_studio.balancers", "job"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", env=env)
        pair = list(pair_of(name))
        self.process.stdin.write(json.dumps({"name": name, "limit": limit, "threads": threads, "patient": bool(limit and limit > FIRST), "layouts": [x for x in data["layouts"] if [x["n"], x["m"]] == pair]}))
        self.process.stdin.close()
        self.reader = threading.Thread(target=lambda: [said.put((self, line.rstrip())) for line in self.process.stdout], daemon=True)
        self.reader.start()

    def tree(self) -> list[psutil.Process]:
        try:
            top = psutil.Process(self.process.pid)
            return [top, *top.children(recursive=True)]
        except psutil.NoSuchProcess:
            return []

    def memory(self) -> int:
        total = 0
        for p in self.tree():
            try:
                total += p.memory_info().rss
            except psutil.NoSuchProcess:
                pass
        return total

    def kill(self) -> None:
        for p in reversed(self.tree()):
            try:
                p.kill()
            except psutil.NoSuchProcess:
                pass


def run(path: Path, most: int, workers: int, hours: float, later: float = LATER) -> None:
    data = store.load(path)
    threads = 2 if workers <= 4 else 1  # of each job: all of them together stay within eight
    plan = Plan(data, most, later)
    stop = path.with_suffix(".stop")
    stop.unlink(missing_ok=True)
    end = time.monotonic() + hours * 3600
    jobs: list[_Job] = []
    said: queue.Queue = queue.Queue()

    def save() -> None:
        data["running"] = list(dict.fromkeys("{}-{}".format(*pair_of(j.name)) for j in jobs))
        store.save(data, path)

    def hear(wait: float) -> None:
        try:
            job, line = said.get(timeout=wait)
        except queue.Empty:
            return
        if not line.startswith("@"):
            print(f"[{job.name}] {line.strip()}", flush=True)
            return
        message = json.loads(line[1:])
        if "end" in message:
            job.status = message["end"]
        elif store.add(data, message["kept"]):
            save()

    def finish(job: _Job) -> None:
        job.reader.join(timeout=10)
        while not said.empty():
            hear(0)
        jobs.remove(job)
        spent = time.monotonic() - job.started
        plan.ended(job.name, job.status, job.limit, spent)
        print(f"end of {job.name}: {job.status}, {spent:.0f} s{'' if plan.covered(job.name) else ', nothing yet'}", flush=True)
        save()

    try:
        while time.monotonic() < end and not stop.exists():
            started = False
            while len(jobs) < workers and (todo := plan.next()) is not None:
                print(f"start {todo[0]}" + (f" (up to {todo[1]:.0f} s)" if todo[1] else ""), flush=True)
                jobs.append(_Job(*todo, data, said, threads))
                started = True
            if started:
                save()
            if not jobs:
                print("all done", flush=True)
                break
            hear(1.0)
            sizes = {j: j.memory() for j in jobs}
            if sizes and sum(sizes.values()) + psutil.Process().memory_info().rss > MEMORY:
                biggest = max(sizes, key=sizes.get)
                print(f"too much memory: ending {biggest.name}", flush=True)
                biggest.status = "late"
                biggest.kill()
            for job in list(jobs):
                if job.limit and time.monotonic() - job.started > 1.5 * job.limit + 60:  # stuck where nobody looks at the clock
                    job.status = "late"
                    job.kill()
                if job.process.poll() is not None:
                    finish(job)
        else:
            print("stopped; run again to go on", flush=True)
    finally:
        for job in list(jobs):
            job.status = "stopped"
            job.kill()
            finish(job)
        save()
