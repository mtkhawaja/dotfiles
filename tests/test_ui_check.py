"""Tests for the ui-check wrapper with a stub bun, so nothing is installed. Run: ./scripts/check.sh test ui_check"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "bin/.local/bin/scripts/utility/ui-check"


class UiCheckTest(unittest.TestCase):
    def test_installs_once_then_runs_the_checker_through_a_symlink(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        project = root / "scripts/ui-check"
        for folder in (project, root / "scripts/utility", root / "stubs"):
            folder.mkdir(parents=True)
        shutil.copy2(SCRIPT, root / "scripts/utility/ui-check")
        (root / "linked").symlink_to(root / "scripts/utility/ui-check")
        bun = root / "stubs/bun"
        bun.write_text(
            '#!/bin/sh\nprintf "%s|" "$@"; echo\n'
            f'[ "$1" = install ] && exec mkdir "{project}/node_modules"\n'
            "exit 3\n"
        )
        bun.chmod(0o755)

        def run() -> list[str]:
            env = {"HOME": str(root), "PATH": f"{root}/stubs:{os.environ['PATH']}"}
            result = subprocess.run(
                [str(root / "linked"), "a page.html", "--widths", "375"],
                cwd=root, env=env, capture_output=True, text=True, check=False,
            )  # fmt: skip
            self.assertEqual(result.returncode, 3, result.stderr)  # the checker's own exit code
            return result.stdout.splitlines()

        install = f"install|--cwd|{project}|--frozen-lockfile|--silent|"
        check = f"{project}/ui-check.ts|a page.html|--widths|375|"
        self.assertEqual(run(), [install, check])
        self.assertEqual(run(), [check])


if __name__ == "__main__":
    unittest.main()
