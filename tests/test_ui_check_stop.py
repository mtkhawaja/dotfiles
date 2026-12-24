"""Black-box tests for the ui-check Stop hook, fed made-up transcripts. Run: ./scripts/check.sh test stop"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "claude/.claude/hooks/ui-check-stop.sh"
CHECK = ("Bash", {"command": "ui-check http://localhost:3000"})


def edit(path: str) -> tuple[str, dict[str, str]]:
    return "Edit", {"file_path": path}


@unittest.skipUnless(shutil.which("jq"), "jq not installed")
class UiCheckStopTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.transcript = Path(tmp.name) / "transcript.jsonl"

    def hook(self, *calls: tuple[str, dict[str, str]], active: bool = False) -> str:
        """Runs the hook on a session that made these tool calls; returns its output."""
        lines: list[object] = [{"type": "user", "message": {"content": "hi"}}]
        for name, args in calls:
            call = {"type": "tool_use", "name": name, "input": args}
            lines.append({"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}, call]}})
        self.transcript.write_text("".join(json.dumps(line) + "\n" for line in lines))
        return self.run_hook({"transcript_path": str(self.transcript), "stop_hook_active": active})

    def run_hook(self, event: dict[str, object]) -> str:
        result = subprocess.run(
            ["/bin/bash", str(HOOK)], input=json.dumps(event), capture_output=True, text=True, check=False
        )
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result.stdout

    def assert_blocks(self, output: str) -> None:
        decision = json.loads(output)
        self.assertEqual(decision["decision"], "block")
        self.assertIn("ui-check", decision["reason"])

    def test_blocks_after_an_unchecked_ui_edit(self) -> None:
        for path in ("a.css", "src/App.tsx", "x/page.html", "app/nav.component.ts"):
            with self.subTest(path=path):
                self.assert_blocks(self.hook(edit(path)))
        self.assert_blocks(self.hook(edit("a.css"), CHECK, edit("a.css")))

    def test_stays_silent_when_there_is_nothing_to_check(self) -> None:
        self.assertEqual(self.hook(), "")
        self.assertEqual(self.hook(edit("main.py"), edit("service.ts")), "")
        self.assertEqual(self.hook(edit("a.css"), CHECK), "")
        self.assertEqual(self.run_hook({"transcript_path": "/nonexistent"}), "")

    def test_blocks_only_once(self) -> None:
        self.assertEqual(self.hook(edit("a.css"), active=True), "")


if __name__ == "__main__":
    unittest.main()
