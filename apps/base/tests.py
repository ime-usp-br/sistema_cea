"""Meta-testes de rastreabilidade dos cenários (T2.4)."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

DOC_SCENARIO_RE = re.compile(r"TS-[A-Z]+-\d{3}")
CTN_HEADING_RE = re.compile(r"^### (CTN-\d{3}) — (.+)$")
TEST_NAME_RE = re.compile(r"def (test_TS_[A-Z]+_\d{3}[A-Za-z0-9_]*)\(")
TEST_ID_RE = re.compile(r"test_(TS_[A-Z]+_\d{3})")
TEST_FUNC_RE = re.compile(r"^(\s*)(?:async\s+)?def (test_\w+)\(")
TS_STRICT_RE = re.compile(r"^test_TS_[A-Z]+_\d{3}")
CTN_STRICT_RE = re.compile(r"^test_CTN_\d{3}(?:_|$)")
CTN_NAME_CAPTURE_RE = re.compile(r"test_(CTN_\d{3})(?:_|$)")
TST_STRICT_RE = re.compile(r"^test_TST(?:_[A-Z]+)+_\d{3}")
TST_ID_RE = re.compile(r"\bTST(?:-[A-Z]+)+-\d{3}\b")
TST_COMMENT_RE = re.compile(r"#\s*TST(?:-[A-Z]+)+-\d{3}")
TS_NAME_CAPTURE_RE = re.compile(r"test_(TS_[A-Z]+_\d{3})")
TST_NAME_CAPTURE_RE = re.compile(r"test_(TST(?:_[A-Z]+)+_\d{3})")
COBRE_RE = re.compile(r"^\s*#\s*Cobre:\s*(.+)$")
INVENTORY_ROW_RE = re.compile(r"^\| (TST(?:-[A-Z]+)+-\d{3}) \|", re.MULTILINE)



class TestTraceabilityTests(SimpleTestCase):
    # TST-BASE-010
    def test_ids_de_cenarios_citados_existem_no_documento(self) -> None:
        base_dir = Path(settings.BASE_DIR)
        scenarios_doc = (base_dir / "docs" / "TEST_SCENARIOS.md").read_text(
            encoding="utf-8"
        )
        documented = set(DOC_SCENARIO_RE.findall(scenarios_doc))

        missing: dict[str, list[str]] = {}
        for test_file in sorted(base_dir.glob("apps/**/test*.py")):
            relative = test_file.relative_to(base_dir)
            for line in test_file.read_text(encoding="utf-8").splitlines():
                name_match = TEST_NAME_RE.search(line)
                if name_match is None:
                    continue
                id_match = TEST_ID_RE.match(name_match.group(1))
                if id_match is None:
                    continue
                scenario_id = id_match.group(1).replace("_", "-")
                if scenario_id not in documented:
                    missing.setdefault(scenario_id, []).append(
                        f"{relative}::{name_match.group(1)}"
                    )

        self.assertEqual(
            missing,
            {},
            "Testes citam IDs ausentes em docs/TEST_SCENARIOS.md: "
            + ", ".join(
                f"{scenario_id} ({', '.join(tests)})"
                for scenario_id, tests in sorted(missing.items())
            ),
        )

    # TST-BASE-011
    def test_todos_os_testes_tem_id_ts_ou_tst(self) -> None:
        errors = self._collect_id_errors(Path(settings.BASE_DIR))
        self.assertEqual(errors, [], "\n".join(errors))

    def test_CTN_022_inventario_cobre_testes_unicode_e_vincula_ctn(self) -> None:
        base_dir = Path(settings.BASE_DIR)
        inventory = (base_dir / "docs" / "TEST_INVENTORY.md").read_text(encoding="utf-8")
        unicode_tests = (
            "test_sim_project_jornada_completa_até_aprovado_como_projeto",
            "test_sim_consulta_jornada_completa_até_aprovado_como_consulta",
        )
        for name in unicode_tests:
            self.assertIn(name, inventory)

        documented_ctn = self._documented_ctn_ids(base_dir)
        self.assertIn("CTN-022", documented_ctn)
        self.assertIn("CTN-001", documented_ctn)
        self.assertNotIn("CTN-999", documented_ctn)

        sample = "test_CTN_001_amostra_de_vinculo"
        self.assertIsNotNone(CTN_STRICT_RE.match(sample))
        id_match = CTN_NAME_CAPTURE_RE.match(sample)
        self.assertIsNotNone(id_match)
        assert id_match is not None
        self.assertEqual(id_match.group(1).replace("_", "-"), "CTN-001")

        with tempfile.TemporaryDirectory() as directory:
            synthetic = Path(directory)
            normativa = synthetic / "docs" / "NORMATIVA.md"
            normativa.parent.mkdir(parents=True)
            normativa.write_text(
                "### CTN-001 — Caso real\n\n"
                "A prosa menciona CTN-999 sem título canônico.\n",
                encoding="utf-8",
            )
            heading_ids = self._documented_ctn_ids(synthetic)
            self.assertIn("CTN-001", heading_ids)
            self.assertNotIn("CTN-999", heading_ids)

            demo_dir = synthetic / "apps" / "demo"
            demo_dir.mkdir(parents=True)
            (demo_dir / "test_demo.py").write_text(
                "def test_CTN_001_vinculo_real():\n"
                "    pass\n"
                "\n"
                "\n"
                "def test_CTN_999_amostra():\n"
                "    pass\n",
                encoding="utf-8",
            )
            errors = self._collect_id_errors(synthetic)
            joined_errors = "\n".join(errors)
            self.assertIn("test_CTN_999_amostra cita CTN-999 ausente", joined_errors)
            self.assertNotIn(
                "test_CTN_001_vinculo_real",
                joined_errors,
                "test_CTN_001_vinculo_real deve ser aceito e vinculado ao CTN-001",
            )

    # TST-BASE-019
    def test_TST_BASE_019_validador_rejeita_teste_sem_id_e_ctn_malformado(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            synthetic = Path(directory)
            demo_dir = synthetic / "apps" / "demo"
            demo_dir.mkdir(parents=True)
            (demo_dir / "test_demo.py").write_text(
                "def test_sem_id():\n"
                "    pass\n"
                "\n"
                "\n"
                "def test_CTN_1_x():\n"
                "    pass\n",
                encoding="utf-8",
            )
            errors = self._collect_id_errors(synthetic)

        joined = "\n".join(errors)
        self.assertIn("test_sem_id sem TS-*, TST-* ou CTN-*", joined)
        self.assertIn("test_CTN_1_x fora do padrão", joined)

    # TST-BASE-012
    def test_inventario_tst_esta_atualizado(self) -> None:
        base_dir = Path(settings.BASE_DIR)
        inventory = self._inventory_ids(base_dir)
        code_ids: set[str] = set()

        for test_file in sorted(base_dir.glob("apps/**/test*.py")):
            lines = test_file.read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines):
                match = TEST_FUNC_RE.match(line)
                if match is None:
                    continue
                name = match.group(2)
                if TS_STRICT_RE.match(name) or CTN_STRICT_RE.match(name):
                    continue
                tst_id = self._tst_id_for(name, lines, index)
                if tst_id is not None:
                    code_ids.add(tst_id)

        for test_file in sorted((base_dir / "e2e").glob("test_*.py")):
            lines = test_file.read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines):
                match = TEST_FUNC_RE.match(line)
                if match is None:
                    continue
                marker = self._marker_for(lines, index)
                if marker is not None:
                    code_ids.update(TST_ID_RE.findall(marker))

        self.assertEqual(
            code_ids,
            inventory,
            "docs/TEST_INVENTORY.md está desatualizado; rode scripts/gen_test_inventory.py",
        )

    def _collect_id_errors(self, base_dir: Path) -> list[str]:
        scenarios_path = base_dir / "docs" / "TEST_SCENARIOS.md"
        documented = (
            set(DOC_SCENARIO_RE.findall(scenarios_path.read_text(encoding="utf-8")))
            if scenarios_path.exists()
            else set()
        )
        documented_ctn = self._documented_ctn_ids(base_dir)
        inventory = self._inventory_ids(base_dir)
        errors: list[str] = []
        seen_tst: dict[str, str] = {}

        for test_file in sorted(base_dir.glob("apps/**/test*.py")):
            relative = test_file.relative_to(base_dir)
            lines = test_file.read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines):
                match = TEST_FUNC_RE.match(line)
                if match is None:
                    continue
                name = match.group(2)
                if TS_STRICT_RE.match(name):
                    id_match = TS_NAME_CAPTURE_RE.match(name)
                    assert id_match is not None
                    scenario_id = id_match.group(1).replace("_", "-")
                    if scenario_id not in documented:
                        errors.append(f"{relative}::{name} cita {scenario_id} ausente")
                    continue
                if CTN_STRICT_RE.match(name):
                    id_match = CTN_NAME_CAPTURE_RE.match(name)
                    assert id_match is not None
                    ctn_id = id_match.group(1).replace("_", "-")
                    if ctn_id not in documented_ctn:
                        errors.append(f"{relative}::{name} cita {ctn_id} ausente")
                    continue
                if name.startswith("test_TS_"):
                    errors.append(f"{relative}::{name} fora do padrão test_TS_<ÁREA>_<3 dígitos>")
                    continue
                if name.startswith("test_CTN_"):
                    errors.append(f"{relative}::{name} fora do padrão test_CTN_<3 dígitos>")
                    continue
                tst_id = self._tst_id_for(name, lines, index)
                if tst_id is None:
                    errors.append(f"{relative}::{name} sem TS-*, TST-* ou CTN-*")
                    continue
                if tst_id in seen_tst:
                    errors.append(
                        f"{tst_id} duplicado em {relative}::{name} e {seen_tst[tst_id]}"
                    )
                seen_tst[tst_id] = f"{relative}::{name}"
                if tst_id not in inventory:
                    errors.append(f"{relative}::{name} usa {tst_id} fora do inventário")

        for test_file in sorted((base_dir / "e2e").glob("test_*.py")):
            relative = test_file.relative_to(base_dir)
            lines = test_file.read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines):
                match = TEST_FUNC_RE.match(line)
                if match is None:
                    continue
                marker = self._marker_for(lines, index)
                if marker is None:
                    errors.append(f"{relative}::{match.group(2)} sem # Cobre")
                    continue
                ids = re.findall(r"(?:TS|TST)-[A-Z]+-\d{3}", marker)
                if not ids:
                    errors.append(f"{relative}::{match.group(2)} com # Cobre sem ID")
                for identifier in ids:
                    if identifier.startswith("TS-") and identifier not in documented:
                        errors.append(f"{relative}::{match.group(2)} cita {identifier} ausente")
                    if identifier.startswith("TST-") and identifier not in inventory:
                        errors.append(f"{relative}::{match.group(2)} cita {identifier} fora do inventário")

        return errors

    def _documented_ctn_ids(self, base_dir: Path) -> set[str]:
        path = base_dir / "docs" / "NORMATIVA.md"
        if not path.exists():
            return set()
        documented: set[str] = set()
        for line in path.read_text(encoding="utf-8").splitlines():
            match = CTN_HEADING_RE.match(line)
            if match is not None:
                documented.add(match.group(1))
        return documented

    def _inventory_ids(self, base_dir: Path) -> set[str]:
        path = base_dir / "docs" / "TEST_INVENTORY.md"
        if not path.exists():
            return set()
        return set(INVENTORY_ROW_RE.findall(path.read_text(encoding="utf-8")))

    def _tst_id_for(self, name: str, lines: list[str], index: int) -> str | None:
        if TST_STRICT_RE.match(name):
            id_match = TST_NAME_CAPTURE_RE.match(name)
            assert id_match is not None
            return id_match.group(1).replace("_", "-")
        for previous in reversed(lines[max(0, index - 3) : index]):
            match = TST_ID_RE.search(previous)
            if match is not None:
                return match.group(0)
        return None

    def _marker_for(self, lines: list[str], index: int) -> str | None:
        for previous in reversed(lines[max(0, index - 6) : index]):
            match = COBRE_RE.match(previous)
            if match is not None:
                return match.group(1)
        return None
