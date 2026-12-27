"""锁住人手写的样例。不得调用生产渲染函数生成期望值。"""

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
FIXTURES = ROOT / "tests" / "fixtures"

EXPECTED_BRIEF = """# 给项目组写一页试运行简报

## 进展
试运行已覆盖三个小组。

> 试运行已覆盖三个小组。
来源：notes.txt

## 下一步
下周收集各组反馈。

> 下周收集各组反馈。
来源：notes.txt
"""

QUOTE_PROGRESS = "试运行已覆盖三个小组。"
QUOTE_NEXT = "下周收集各组反馈。"


class FixtureTests(unittest.TestCase):
    def test_task_json_parses_with_section_order(self):
        task = json.loads((EXAMPLES / "task.json").read_text(encoding="utf-8"))
        self.assertEqual(
            set(task),
            {"goal", "source", "sections", "limits"},
        )
        self.assertEqual(task["goal"], "给项目组写一页试运行简报")
        self.assertEqual(task["source"], "notes.txt")
        self.assertEqual(task["sections"], ["进展", "下一步"])
        self.assertEqual(
            task["limits"],
            {"turns": 4, "calls": 2, "bytes": 65536},
        )
        self.assertEqual(len(task["sections"]), len(set(task["sections"])))

    def test_notes_contain_both_quotes(self):
        notes = (EXAMPLES / "notes.txt").read_text(encoding="utf-8")
        self.assertEqual(
            notes,
            "试运行已覆盖三个小组。\n下周收集各组反馈。\n",
        )
        self.assertIn(QUOTE_PROGRESS, notes)
        self.assertIn(QUOTE_NEXT, notes)
        progress_at = notes.index(QUOTE_PROGRESS)
        next_at = notes.index(QUOTE_NEXT)
        self.assertLess(progress_at, next_at)

    def test_actions_quote_the_notes_in_order(self):
        lines = (FIXTURES / "actions.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        first = json.loads(lines[0])
        second = json.loads(lines[1])
        self.assertEqual(
            first,
            {
                "type": "call_tool",
                "name": "read_file",
                "args": {"path": "notes.txt"},
            },
        )
        self.assertEqual(second["type"], "finish")
        headings = [item["heading"] for item in second["sections"]]
        self.assertEqual(headings, ["进展", "下一步"])
        notes = (EXAMPLES / "notes.txt").read_text(encoding="utf-8")
        self.assertEqual(second["sections"][0]["quote"], QUOTE_PROGRESS)
        self.assertEqual(second["sections"][1]["quote"], QUOTE_NEXT)
        self.assertIn(second["sections"][0]["quote"], notes)
        self.assertIn(second["sections"][1]["quote"], notes)
        # 第二轮动作本身不携带资料全文，只带两段引用。
        self.assertNotIn(notes, lines[1])

    def test_expected_brief_matches_handwritten_fixture(self):
        brief = (FIXTURES / "brief.md").read_text(encoding="utf-8")
        self.assertEqual(brief, EXPECTED_BRIEF)
        self.assertLess(brief.index("## 进展"), brief.index("## 下一步"))
        self.assertIn(QUOTE_PROGRESS, brief)
        self.assertIn(QUOTE_NEXT, brief)
        notes = (EXAMPLES / "notes.txt").read_text(encoding="utf-8")
        self.assertIn(QUOTE_PROGRESS, notes)
        self.assertIn(QUOTE_NEXT, notes)


if __name__ == "__main__":
    unittest.main()
