"""Gate de cobertura por risco (P2-2 / QA-015..028).

Diferente da meta global aspiracional de 92% (`check_coverage_target.py`), este
gate bloqueia o merge quando:

* algum módulo crítico fica abaixo de `COVERAGE_CRITICAL_MIN` (padrão 75%);
* as linhas alteradas no diff ficam abaixo de `COVERAGE_DIFF_MIN` (padrão 70%).

Os módulos críticos são os que concentram dinheiro, auditoria, reuniões,
identidade e a ficha de inscrição. O gate é determinístico e não depende de
serviços externos; os dados vêm do `coverage` gerado pelo pytest.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import coverage

ROOT = Path(__file__).resolve().parents[1]
CRITICAL_PREFIXES = (
    "apps/payments/",
    "apps/pix/",
    "apps/bank_slips/",
    "apps/audits/",
    "apps/meetings/",
    "apps/users/",
    "apps/applications/",
)
SOURCE_PREFIXES = ("apps/", "core/")
IGNORED_PARTS = (
    "/migrations/",
    "/tests/",
    "/tests.py",
    "/test_",
    "/factories.py",
    "/conftest.py",
    "/management/commands/simulate_",
    "/management/commands/seed_",
    "/management/commands/e2e_",
)
DEFAULT_CRITICAL_MIN = 75.0
DEFAULT_DIFF_MIN = 70.0


def _as_repo_relative(path: str) -> str | None:
    posix = path.replace("\\", "/")
    for prefix in SOURCE_PREFIXES:
        marker = f"/{prefix}"
        if marker in posix:
            return prefix + posix.split(marker, 1)[1]
        if posix.startswith(prefix):
            return posix
    return None


def _is_source_file(relative: str) -> bool:
    if not relative.endswith(".py"):
        return False
    if any(part in relative for part in IGNORED_PARTS):
        return False
    return relative.startswith(SOURCE_PREFIXES)


def _load_coverage() -> coverage.Coverage | None:
    data_file = os.environ.get("COVERAGE_FILE", "/tmp/.coverage")
    if not Path(data_file).exists():
        print(f"coverage: dados ausentes em {data_file}", file=sys.stderr)
        return None
    cov = coverage.Coverage(data_file=data_file)
    cov.load()
    return cov


def _percentage(statements: int, missing: int) -> float:
    if not statements:
        return 100.0
    covered = statements - missing
    return covered / statements * 100.0


def _critical_report(cov: coverage.Coverage) -> list[tuple[str, float, bool]]:
    totals: dict[str, list[int]] = {prefix: [0, 0] for prefix in CRITICAL_PREFIXES}
    for path in cov.get_data().measured_files():
        relative = _as_repo_relative(path)
        if relative is None or not _is_source_file(relative):
            continue
        for prefix in CRITICAL_PREFIXES:
            if not relative.startswith(prefix):
                continue
            _filename, stmt_lines, _excluded, missing_lines, _formatted = cov.analysis2(path)
            totals[prefix][0] += len(stmt_lines)
            totals[prefix][1] += len(missing_lines)
            break
    minimum = float(os.environ.get("COVERAGE_CRITICAL_MIN", DEFAULT_CRITICAL_MIN))
    results: list[tuple[str, float, bool]] = []
    for prefix in CRITICAL_PREFIXES:
        total_statements, total_missing = totals[prefix]
        percent = _percentage(total_statements, total_missing)
        results.append((prefix.rstrip("/"), percent, percent >= minimum))
    return results


def _valid_git_ref(ref: str) -> bool:
    if not ref or set(ref) == {"0"}:
        return False
    if not re.fullmatch(r"[0-9a-fA-F]{7,40}", ref):
        return False
    result = subprocess.run(
        ["git", "cat-file", "-e", f"{ref}^{{commit}}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0


def _changed_lines(base_ref: str) -> dict[str, set[int]]:
    result = subprocess.run(
        ["git", "diff", "--unified=0", base_ref, "--", "apps", "core"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git diff falhou")
    changed: dict[str, set[int]] = {}
    current: str | None = None
    hunk_re = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
    for line in result.stdout.splitlines():
        if line.startswith("+++ b/"):
            current = line[6:]
            continue
        if current is None or not line.startswith("@@"):
            continue
        match = hunk_re.match(line)
        if match is None:
            continue
        start = int(match.group(1))
        count = int(match.group(2) or "1")
        changed.setdefault(current, set()).update(range(start, start + count))
    return changed


def _diff_report(cov: coverage.Coverage) -> tuple[int, int, float] | None:
    base_ref = os.environ.get("COVERAGE_DIFF_BASE", "").strip()
    if not base_ref or set(base_ref) == {"0"}:
        print("diff: COVERAGE_DIFF_BASE ausente; gate de diff ignorado.")
        return None
    if not _valid_git_ref(base_ref):
        print(f"diff: referência inválida ou indisponível: {base_ref}", file=sys.stderr)
        return None
    changed = _changed_lines(base_ref)
    executable = 0
    covered = 0
    for relative, lines in sorted(changed.items()):
        if not _is_source_file(relative):
            continue
        path = ROOT / relative
        if not path.exists():
            continue
        filename, statements, _excluded, missing, _formatted = cov.analysis2(str(path))
        relevant = lines & set(statements)
        if not relevant:
            continue
        executable += len(relevant)
        covered += len(relevant - set(missing))
    if executable == 0:
        return 0, 0, 100.0
    return covered, executable, covered / executable * 100.0


def main() -> int:
    cov = _load_coverage()
    if cov is None:
        return 1

    failures: list[str] = []
    minimum = float(os.environ.get("COVERAGE_CRITICAL_MIN", DEFAULT_CRITICAL_MIN))
    print(f"Módulos críticos (mínimo {minimum:.0f}%):")
    for module, percent, ok in _critical_report(cov):
        status = "OK" if ok else "ABAIXO"
        print(f"  {module}: {percent:.2f}% [{status}]")
        if not ok:
            failures.append(f"{module} em {percent:.2f}% (< {minimum:.0f}%)")

    diff = _diff_report(cov)
    if diff is not None:
        covered, executable, percent = diff
        diff_minimum = float(os.environ.get("COVERAGE_DIFF_MIN", DEFAULT_DIFF_MIN))
        print(
            f"Diff: {covered}/{executable} linhas alteradas cobertas "
            f"({percent:.2f}%, mínimo {diff_minimum:.0f}%)."
        )
        if executable and percent < diff_minimum:
            failures.append(
                f"cobertura do diff em {percent:.2f}% (< {diff_minimum:.0f}%)"
            )

    if failures:
        print("Gate de cobertura FALHOU:", file=sys.stderr)
        for failure in failures:
            print(f"  - {failure}", file=sys.stderr)
        return 1
    print("Gate de cobertura OK.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
