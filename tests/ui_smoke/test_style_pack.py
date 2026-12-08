"""样式包静态校验（纯标准库，无需 Qt / pytest，可直接跑）。

覆盖 20-sop-ui-change.md §3 中可在无 GUI 环境执行的部分：
令牌一致性、占位符闭环、QSS 配对、红线静态扫描、资源解析、文案完整性。
运行：python -m unittest discover -s tests/ui_smoke -p "test_style_pack.py" -v
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from mathagent.services.resources import load_stylesheet, parse_tokens, resource_path, tokens_for

ROOT = Path.cwd()
QSS = ROOT / "resources" / "qss"
PY_DIRS = (ROOT / "mathagent" / "app", ROOT / "mathagent" / "services", ROOT / "mathagent" / "viz")
PLACEHOLDER = re.compile(r"@([A-Za-z_][A-Za-z0-9_]*)@")
HEX_COLOR = re.compile(r"#[0-9a-fA-F]{3,8}(?![A-Za-z0-9_-])")
BANNED_IMPORT = re.compile(
    r"^\s*(?:from|import)\s+(?:vue|react|electron|tauri|webview|PySide6\.QtWebEngine|litellm|one_api)",
    re.IGNORECASE | re.MULTILINE,
)


def _python_sources() -> list[Path]:
    return [
        path
        for directory in PY_DIRS
        for path in directory.rglob("*.py")
        if "__pycache__" not in path.parts
    ]


class StylePackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not (QSS / "tokens.qss").is_file() or not (QSS / "components.qss").is_file():
            raise unittest.SkipTest("请从仓库根目录运行（未找到 resources/qss）")

    def test_token_sections_and_key_parity(self) -> None:
        sections = parse_tokens()
        self.assertIn("common", sections)
        self.assertIn("light", sections)
        self.assertIn("dark", sections)
        self.assertTrue(sections["light"] and sections["dark"])
        self.assertEqual(
            set(sections["light"]), set(sections["dark"]), "light/dark 令牌键必须完全一致"
        )

    def test_every_placeholder_is_defined(self) -> None:
        template = (QSS / "components.qss").read_text(encoding="utf-8")
        used = set(PLACEHOLDER.findall(template))
        defined = set(tokens_for("light"))
        self.assertTrue(used, "组件样式中应存在占位符")
        self.assertEqual(used - defined, set(), f"未定义令牌：{sorted(used - defined)}")

    def test_stylesheet_renders_both_themes(self) -> None:
        light = load_stylesheet("light")
        dark = load_stylesheet("dark")
        self.assertNotEqual(light, dark, "主题切换必须改变样式表")
        self.assertEqual(PLACEHOLDER.findall(light), [], "渲染后不应残留占位符")
        self.assertEqual(PLACEHOLDER.findall(dark), [], "渲染后不应残留占位符")
        self.assertIn("#2f6df6", light)
        self.assertIn("#4d86ff", dark)

    def test_unknown_theme_fails_loudly(self) -> None:
        with self.assertRaises(ValueError):
            tokens_for("solarized")  # type: ignore[arg-type]

    def test_qss_braces_balanced(self) -> None:
        template = (QSS / "components.qss").read_text(encoding="utf-8")
        self.assertEqual(template.count("{"), template.count("}"), "QSS 规则块括号不配对")

    def test_resource_path_resolves(self) -> None:
        self.assertTrue(resource_path("qss", "tokens.qss").is_file())
        self.assertTrue(resource_path("qss", "components.qss").is_file())

    def test_no_hardcoded_colors_in_python(self) -> None:
        offenders = [
            str(path)
            for path in _python_sources()
            if HEX_COLOR.search(path.read_text(encoding="utf-8"))
        ]
        self.assertEqual(offenders, [], f"源码里出现硬编码颜色：{offenders}")

    def test_no_type_ignore(self) -> None:
        # The core role permits scoped ignores for approved binary libraries without stubs.
        undocumented = re.compile(r"type: ignore(?!\[[^\]]+\]\s+#\s*\S)")
        offenders = [
            str(path)
            for path in _python_sources()
            if undocumented.search(path.read_text(encoding="utf-8"))
        ]
        self.assertEqual(offenders, [], f"出现无理由 type: ignore：{offenders}")

    def test_no_banned_imports(self) -> None:
        offenders = [
            str(path)
            for path in _python_sources()
            if BANNED_IMPORT.search(path.read_text(encoding="utf-8"))
        ]
        self.assertEqual(offenders, [], f"引入被禁技术栈：{offenders}")

    def test_no_file_dunder_resource_paths(self) -> None:
        # 用 AST 检测真正的 __file__ 引用：注释 / 文档字符串里的「禁用说明」
        # 是字符串常量，不应被判为违规。
        import ast

        offenders = []
        for path in _python_sources():
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            if any(isinstance(node, ast.Name) and node.id == "__file__" for node in ast.walk(tree)):
                offenders.append(str(path))
        self.assertEqual(offenders, [], f"资源路径禁止 __file__ 拼绝对路径：{offenders}")

    def test_i18n_tab_coverage(self) -> None:
        from mathagent.app.i18n import zh_CN as text

        self.assertEqual(len(text.TAB_ORDER), len(set(text.TAB_ORDER)))
        for name in text.TAB_ORDER:
            self.assertIn(name, text.TAB_LABELS)
            self.assertIn(name, text.TAB_PUB_LABELS)
        self.assertTrue(set(text.ADVANCED_TABS).issubset(set(text.TAB_ORDER)))

    def test_solve_contract_shape(self) -> None:
        try:
            from mathagent.services.solve_service import build_problem, production_request
        except ImportError as exc:  # 本机无 SciPy 时不跳过其它静态校验
            self.skipTest(f"数值内核依赖不可用：{exc}")
        request = production_request(4.0)
        problem = build_problem(request)
        self.assertEqual(problem.direction, "max")
        self.assertEqual(tuple(problem.objective), (3.0, 2.0))
        self.assertEqual(problem.rhs[0], 4.0)
        self.assertEqual(tuple(v.id for v in problem.variables), ("甲", "乙"))

    def test_solve_numeric_baselines(self) -> None:
        """排产基线：机时 4 → 10，机时 3 → 8（分工说明书签收口径）。"""
        try:
            from mathagent.services.solve_service import production_request, run_solve
        except ImportError as exc:
            self.skipTest(f"数值内核依赖不可用：{exc}")
        best_4 = run_solve(production_request(4.0))
        best_3 = run_solve(production_request(3.0))
        self.assertEqual(best_4.solve_status, "optimal")
        self.assertEqual(best_3.solve_status, "optimal")
        self.assertAlmostEqual(best_4.objective, 10.0, places=6)
        self.assertAlmostEqual(best_3.objective, 8.0, places=6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
