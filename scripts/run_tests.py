#!/usr/bin/env python3
#
# run_tests.py — run tests/ in parallel, one process per test.
#
# Usage: run_tests.py [text ...]   only tests whose id contains any of the texts
#
# The tests spend their time waiting on git and ssh subprocesses, and each uses its own
# HOME and ssh-agent, so they are safe to run side by side. Prints only failures and a
# summary. Exits non-zero if any test fails or none match.

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TESTS = Path(__file__).resolve().parent.parent / "tests"
WORKERS = min(8, os.cpu_count() or 1)


def test_ids(suite: unittest.TestSuite) -> Iterator[str]:
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from test_ids(item)
        else:
            yield item.id()


def run(test_id: str) -> tuple[str, subprocess.CompletedProcess[str]]:
    command = [sys.executable, "-m", "unittest", test_id]
    return test_id, subprocess.run(
        command, cwd=TESTS, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False
    )


def main() -> int:
    wanted = sys.argv[1:]
    ids = list(test_ids(unittest.defaultTestLoader.discover(str(TESTS))))
    ids = [i for i in ids if not wanted or any(text in i for text in wanted)]
    if not ids:
        print(f"no tests match: {' '.join(wanted)}", file=sys.stderr)
        return 1
    skipped = failed = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for test_id, result in pool.map(run, ids):
            if result.returncode != 0:
                failed += 1
                print(f"--- FAIL {test_id}\n{result.stdout}{result.stderr}")
            elif "skipped=" in result.stderr:
                skipped += 1
                print(f"skipped {test_id}")
    print(f"{len(ids)} tests: {len(ids) - failed - skipped} passed, {failed} failed, {skipped} skipped")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
