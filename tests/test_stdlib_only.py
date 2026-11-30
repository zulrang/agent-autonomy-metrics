"""ADR-0001, ADR-0022: the shipped package imports only the standard library."""
import ast
import importlib.util
import sys
import sysconfig
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "agent_autonomy_metrics"
BASES = {Path(sys.base_prefix).resolve(), Path(sys.base_exec_prefix).resolve(),
         Path(sysconfig.get_paths()["stdlib"]).resolve()}


def top_level_imports(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.module.split(".")[0]


def is_stdlib(name: str) -> bool:
    if name in sys.builtin_module_names or name == "__future__":
        return True
    spec = importlib.util.find_spec(name)
    if spec is None or spec.origin is None:
        return False
    if spec.origin in ("built-in", "frozen"):
        return True
    origin = Path(spec.origin).resolve()
    third_party = {"site-packages", "dist-packages"} & set(origin.parts)
    return not third_party and any(base in origin.parents for base in BASES)


class StdlibOnlyTest(unittest.TestCase):
    def test_package_imports_only_the_standard_library(self):
        found = {}
        for path in sorted(PACKAGE.rglob("*.py")):
            for name in top_level_imports(path):
                if name != "agent_autonomy_metrics" and not is_stdlib(name):
                    found.setdefault(name, []).append(path.name)
        self.assertEqual({}, found)

    def test_every_module_imports_on_this_python(self):
        for path in sorted(PACKAGE.rglob("*.py")):
            if path.name == "__main__.py":
                continue
            rel = path.relative_to(PACKAGE.parent).with_suffix("")
            importlib.import_module(".".join(rel.parts))
