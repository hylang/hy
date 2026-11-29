import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("coverage")


def _line(source, marker):
    for number, text in enumerate(source.splitlines(), 1):
        if marker in text:
            return number
    raise AssertionError(f"marker not found: {marker}")


def _write_project(tmp_path):
    source = """(eval-and-compile
  (defn compile-only [value]
    (+ value 1)  ; marker-compile-only
    )
  (defn shared [value]
    (+ value 2)  ; marker-shared-helper
    ))

(defmacro compile-macro []
  (compile-only 1)  ; marker-compile-macro-body
    None)

(defmacro shared-macro []
  (shared 1)  ; marker-shared-macro-body
    None)

(defn runtime []
  (shared 2)  ; marker-runtime-shared-call
  (shared-macro))

(compile-macro)
"""
    (tmp_path / "sample.hy").write_text(source, encoding="utf-8")
    (tmp_path / "run.py").write_text(
        "import hy\nimport sample\nsample.runtime()\n", encoding="utf-8"
    )
    (tmp_path / ".coveragerc").write_text(
        "[run]\n"
        "core = ctrace\n"
        "plugins = hy.extra.coverage\n"
        "source = .\n",
        encoding="utf-8",
    )
    return {
        "compile_only": _line(source, "marker-compile-only"),
        "compile_macro": _line(source, "marker-compile-macro-body"),
        "shared_macro": _line(source, "marker-shared-macro-body"),
        "shared_helper": _line(source, "marker-shared-helper"),
        "runtime_shared": _line(source, "marker-runtime-shared-call"),
    }


def _write_branch_project(tmp_path):
    source = """(defn choose [x]
  (if x
    (+ x 1)  ; marker-true
    (- x 1)))  ; marker-false

(print (choose True))
"""
    (tmp_path / "sample.hy").write_text(source, encoding="utf-8")
    (tmp_path / "run.py").write_text(
        "import hy\nimport sample\n", encoding="utf-8"
    )
    (tmp_path / ".coveragerc").write_text(
        "[run]\n"
        "branch = true\n"
        "core = ctrace\n"
        "plugins = hy.extra.coverage\n"
        "source = .\n",
        encoding="utf-8",
    )
    return {
        "if": _line(source, "(if x"),
        "true": _line(source, "marker-true"),
        "false": _line(source, "marker-false"),
    }


def _run_coverage(tmp_path, label, clear_cache):
    if clear_cache:
        shutil.rmtree(tmp_path / "__pycache__", ignore_errors=True)

    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        [str(tmp_path), str(Path(__file__).resolve().parents[2])]
    )
    env["COVERAGE_FILE"] = str(tmp_path / f".coverage-{label}")
    rcfile = str(tmp_path / ".coveragerc")
    report_path = tmp_path / f"report-{label}.json"

    run = subprocess.run(
        [sys.executable, "-m", "coverage", "run", f"--rcfile={rcfile}", "run.py"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stdout + run.stderr

    report = subprocess.run(
        [
            sys.executable,
            "-m",
            "coverage",
            "json",
            f"--rcfile={rcfile}",
            "-o",
            str(report_path),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert report.returncode == 0, report.stdout + report.stderr

    data = json.loads(report_path.read_text(encoding="utf-8"))
    filename = next(name for name in data["files"] if name.endswith("sample.hy"))
    return data["files"][filename]


def _denominator(report):
    return set(report["executed_lines"]) | set(report["missing_lines"])


def _run_plain(tmp_path):
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        [str(tmp_path), str(Path(__file__).resolve().parents[2])]
    )
    run = subprocess.run(
        [sys.executable, "run.py"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert list((tmp_path / "__pycache__").glob("sample*.pyc"))

def test_hy_coverage_is_independent_of_pycache(tmp_path):
    markers = _write_project(tmp_path)

    cold = _run_coverage(tmp_path, "cold", clear_cache=True)
    hot = _run_coverage(tmp_path, "hot", clear_cache=False)

    for report in (cold, hot):
        assert report["summary"]["percent_covered"] == 100
        denominator = _denominator(report)
        assert markers["compile_only"] not in denominator
        assert markers["compile_macro"] not in denominator
        assert markers["shared_macro"] not in denominator
        assert markers["shared_helper"] in denominator
        assert markers["runtime_shared"] in denominator

    assert _denominator(cold) == _denominator(hot)


def test_hy_branch_coverage_reports_unexecuted_branch(tmp_path):
    markers = _write_branch_project(tmp_path)
    report = _run_coverage(tmp_path, "branch", clear_cache=True)

    assert report["summary"]["num_branches"] >= 2
    assert [markers["if"], markers["false"]] in report["missing_branches"]


def test_reporter_ignores_bytecode_lines_without_line_numbers(tmp_path):
    source = """(defclass C []
  (defn __init__ [self] (setv self.x 1))  ; marker-init
  (defn get [self] self.x))  ; marker-get
"""
    (tmp_path / "sample.hy").write_text(source, encoding="utf-8")
    (tmp_path / "run.py").write_text(
        "import hy\nimport sample\nsample.C()\n", encoding="utf-8"
    )
    (tmp_path / ".coveragerc").write_text(
        "[run]\n"
        "core = ctrace\n"
        "plugins = hy.extra.coverage\n"
        "source = .\n",
        encoding="utf-8",
    )
    report = _run_coverage(tmp_path, "class", clear_cache=True)
    expected = {
        _line(source, "(defclass"),
        _line(source, "marker-init"),
        _line(source, "marker-get"),
    }
    assert _denominator(report) == expected


def test_hy_coverage_with_cache_created_before_plugin(tmp_path):
    markers = _write_project(tmp_path)
    _run_plain(tmp_path)
    report = _run_coverage(tmp_path, "stale", clear_cache=False)

    assert report["summary"]["percent_covered"] == 100
    denominator = _denominator(report)
    assert markers["compile_only"] not in denominator
    assert markers["compile_macro"] not in denominator
    assert markers["shared_macro"] not in denominator
    assert markers["shared_helper"] in denominator
    assert markers["runtime_shared"] in denominator
