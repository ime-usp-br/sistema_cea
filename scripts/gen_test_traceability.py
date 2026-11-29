"""Gera docs/TEST_TRACEABILITY.md a partir de TEST_SCENARIOS.md, NORMATIVA.md e testes."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "TEST_SCENARIOS.md"
NORMATIVA = ROOT / "docs" / "NORMATIVA.md"
OUT = ROOT / "docs" / "TEST_TRACEABILITY.md"

HEADING_RE = re.compile(r"^## (TS-[A-Z]+-[0-9]{3}) — (.+)$")
CTN_HEADING_RE = re.compile(r"^### (CTN-[0-9]{3}) — (.+)$")
TEST_RE = re.compile(r"^\s*def (test_TS_[A-Z]+_[0-9]{3}[A-Za-z0-9_]*)\(")
DEF_RE = re.compile(r"^\s*def (test_\w+)\(")
COBRE_RE = re.compile(r"^\s*#\s*Cobre:\s*(.+)$")
TS_ID_RE = re.compile(r"TS-[A-Z]+-[0-9]{3}")
CTN_ID_RE = re.compile(r"CTN-[0-9]{3}")
CTN_TEST_RE = re.compile(r"^test_(CTN_[0-9]{3})(?:_|$)")

scenarios: list[tuple[str, str]] = []
for line in DOC.read_text(encoding="utf-8").splitlines():
    match = HEADING_RE.match(line)
    if match:
        scenarios.append((match.group(1), match.group(2).strip()))

ctn_scenarios: list[tuple[str, str]] = []
for line in NORMATIVA.read_text(encoding="utf-8").splitlines():
    match = CTN_HEADING_RE.match(line)
    if match:
        ctn_scenarios.append((match.group(1), match.group(2).strip()))

tests: dict[str, list[str]] = {}
ctn_tests: dict[str, list[str]] = {}


def _add(table: dict[str, list[str]], scenario_id: str, entry: str) -> None:
    table.setdefault(scenario_id, [])
    if entry not in table[scenario_id]:
        table[scenario_id].append(entry)


for path in sorted(ROOT.glob("apps/**/test*.py")):
    relative = path.relative_to(ROOT)
    pending: list[str] = []
    pending_ctn: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        comment = COBRE_RE.match(line)
        if comment:
            pending = TS_ID_RE.findall(comment.group(1))
            pending_ctn = CTN_ID_RE.findall(comment.group(1))
            continue
        match = TEST_RE.match(line)
        if match:
            test_name = match.group(1)
            id_match = re.match(r"test_(TS_[A-Z]+_[0-9]{3})", test_name)
            if id_match:
                scenario_id = id_match.group(1).replace("_", "-")
                _add(tests, scenario_id, f"`{relative}::{test_name}`")
        definition = DEF_RE.match(line)
        if definition and pending:
            test_name = definition.group(1)
            for scenario_id in dict.fromkeys(pending):
                _add(tests, scenario_id, f"`{relative}::{test_name}`")
            pending = []
        elif definition:
            pending = []
        if definition:
            test_name = definition.group(1)
            ctn_match = CTN_TEST_RE.match(test_name)
            if ctn_match:
                _add(
                    ctn_tests,
                    ctn_match.group(1).replace("_", "-"),
                    f"`{relative}::{test_name}`",
                )
            for ctn_id in dict.fromkeys(pending_ctn):
                _add(ctn_tests, ctn_id, f"`{relative}::{test_name}`")
            pending_ctn = []

for path in sorted(ROOT.glob("e2e/**/test*.py")):
    relative = path.relative_to(ROOT)
    e2e_pending: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        comment = COBRE_RE.match(line)
        if comment:
            e2e_pending = TS_ID_RE.findall(comment.group(1))
            continue
        definition = DEF_RE.match(line)
        if definition and e2e_pending:
            test_name = definition.group(1)
            for scenario_id in dict.fromkeys(e2e_pending):
                _add(tests, scenario_id, f"`{relative}::{test_name}`")
            e2e_pending = []

lines = [
    "# Matriz de rastreabilidade — cenários × testes",
    "",
    "Gerada a partir de `docs/TEST_SCENARIOS.md`, de `docs/NORMATIVA.md`, dos arquivos",
    "`apps/**/test*.py` e dos marcadores `# Cobre: TS-*` em `apps/**/test*.py` e `e2e/**/test*.py`,",
    "sendo `# Cobre: CTN-*` reconhecido apenas em `apps/**/test*.py`.",
    "Atualize-a com `python scripts/gen_test_traceability.py` (ou manualmente) ao mover/renomear testes.",
    "",
    "| ID | Cenário | Arquivo::teste | Status |",
    "|---|---|---|---|",
]
for scenario_id, title in scenarios:
    entries = tests.get(scenario_id, [])
    test_cell = "<br>".join(entries) if entries else "—"
    status = "Coberto" if entries else "Sem teste"
    lines.append(f"| {scenario_id} | {title} | {test_cell} | {status} |")

unknown = sorted(set(tests) - {scenario_id for scenario_id, _ in scenarios})
if unknown:
    lines.extend(["", "## IDs usados em testes sem cenário no documento", ""])
    for scenario_id in unknown:
        lines.append(f"- {scenario_id}: " + ", ".join(tests[scenario_id]))

lines.extend(
    [
        "",
        "## Cobertura normativa (CTN)",
        "",
        "| ID | Caso de teste | Arquivo::teste | Status |",
        "|---|---|---|---|",
    ]
)
for ctn_id, title in ctn_scenarios:
    entries = ctn_tests.get(ctn_id, [])
    test_cell = "<br>".join(entries) if entries else "—"
    status = "Coberto" if entries else "Sem teste"
    lines.append(f"| {ctn_id} | {title} | {test_cell} | {status} |")

unknown_ctn = sorted(set(ctn_tests) - {ctn_id for ctn_id, _ in ctn_scenarios})
if unknown_ctn:
    lines.extend(["", "## CTN usados em testes sem caso na NORMATIVA", ""])
    for ctn_id in unknown_ctn:
        lines.append(f"- {ctn_id}: " + ", ".join(ctn_tests[ctn_id]))

OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(
    f"Gerado {OUT} com {len(scenarios)} cenários, {len(ctn_scenarios)} CTN "
    f"e {len(tests)} TS / {len(ctn_tests)} CTN cobertos."
)
