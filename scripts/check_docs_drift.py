#!/usr/bin/env python
"""Verifica deriva entre a documentação e o código real (DTC-007 / DOS-036).

O script lê documentos normativos e operacionais e falha quando cita:

- caminhos de arquivos/diretórios do repositório que não existem;
- apps Django que não estão em ``apps/``;
- comandos ``manage.py``/flags inexistentes;
- classes, serviços, modelos e entidades Python inexistentes;
- tabelas e índices de banco que não existem nas migrações;
- estados citados em tabelas de estado que não existem nos ``choices`` reais de
  ``lifecycle_status``, ``payment_state``, ``dataset_audit_state`` e
  ``payment_instruments.state``;
- rotas Django que não estão em ``core/urls.py``/``apps/*/urls.py``;
- alvos ``make`` que não existem no ``Makefile``.

Documentos históricos em ``docs/auditoria/**`` são excluídos do escopo.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterable
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

DOCUMENTS = (
    "docs/ARCHITECTURE.md",
    "docs/DATABASE_SCHEMA.md",
    "docs/COBERTURA_POR_RISCO.md",
    "README.md",
    "docs/deploy/README.md",
    "docs/IMPORTACAO_DADOS_LEGADOS.md",
)

CODE_PATH_PREFIXES = (
    "apps/",
    "core/",
    "docker/",
    "docs/",
    "e2e/",
    "scripts/",
    "templates/",
    ".github/",
)

MANAGEMENT_BUILTINS = {
    "check",
    "collectstatic",
    "createsuperuser",
    "dumpdata",
    "loaddata",
    "makemigrations",
    "migrate",
    "runserver",
    "shell",
    "showmigrations",
    "sqlflush",
    "sqlmigrate",
    "startapp",
    "test",
}

# Termos em prosa/código que coincidem com o formato de classe mas não são
# entidades Python do projeto.
NON_CODE_CAMEL_TOKENS = {
    "Administrador",
    "Apenas",
    "Boleto",
    "Candidato",
    "Consulta",
    "Docente",
    "Equipe",
    "Final",
    "Nome",
    "Pagar",
    "Parecer",
    "Pessoa",
    "Pix",
    "Projeto",
    "Secretaria",
    "Semestre",
    "Taxa",
    "Token",
    "Valor",
    "Webhook",
}

CLASS_SUFFIXES = (
    "Application",
    "Approval",
    "Asset",
    "Attachment",
    "Backend",
    "Claim",
    "Confirmation",
    "Dispatch",
    "Event",
    "Export",
    "Form",
    "Gateway",
    "Generator",
    "Instrument",
    "Link",
    "Log",
    "Manager",
    "Meeting",
    "Middleware",
    "Model",
    "Option",
    "Policy",
    "Report",
    "Request",
    "Requirement",
    "Resolution",
    "Review",
    "Screening",
    "Selection",
    "Service",
    "Snapshot",
    "Submission",
    "Task",
    "Template",
    "Term",
    "Token",
    "View",
)

INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
FENCED_BLOCK_RE = re.compile(r"```[A-Za-z0-9_-]*\n(.*?)```", re.DOTALL)
MARKDOWN_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
PATH_SUFFIX_RE = re.compile(r"^(?P<path>.+?)(?::\d+(?:-\d+)?)$")
GLOB_CHARS = set("*?[]{}")
IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
CODE_LINE_RE = re.compile(
    r"^(?P<identifier>[A-Z][A-Za-z0-9_]*)"
    r"(?:\.[A-Za-z_][A-Za-z0-9_]*)?"
    r"(?:\s*=.*)?$"
)
ALLOWED_MISSING_PATHS = {
    # Menções negativas explícitas: documentam o que NÃO deve existir.
    "docs/deploy/BRANCHES.md",
    "docker-compose.db.yml",
}
APP_HEADING_RE = re.compile(r"^### 5\.\d+ `([a-z_][a-z0-9_]*)`", re.MULTILINE)
APP_REFERENCE_RE = re.compile(r"\bapps/([a-z_][a-z0-9_]*)/")
MANAGE_COMMAND_RE = re.compile(r"\bmanage\.py\s+([a-z_][a-z0-9_]*)")
FLAG_RE = re.compile(r"(?<![\w-])(--[a-z][a-z0-9-]*)")
CREATE_TABLE_RE = re.compile(r"CREATE TABLE\s+([a-z_][a-z0-9_]*)")
CREATE_INDEX_RE = re.compile(r"CREATE INDEX\s+([a-z_][a-z0-9_]*)")
MIGRATION_INDEX_RE = re.compile(r"name\s*=\s*[\"'](idx_[A-Za-z0-9_]+)[\"']")
PATH_CALL_RE = re.compile(r"""\bpath\(\s*["']([^"']*)["']""")
MAKE_TARGET_RE = re.compile(r"^([A-Za-z0-9_-]+):", re.MULTILINE)
DOC_ROUTE_RE = re.compile(r"^(?:GET|POST|PUT|PATCH|DELETE)\s+(/[^\s]*)")
PURE_ROUTE_RE = re.compile(r"^/[A-Za-z0-9_<>{}./-]*$")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _documents(root: Path) -> list[Path]:
    documents: list[Path] = []
    for relative in DOCUMENTS:
        path = root / relative
        if path.is_file():
            documents.append(path)
    return documents


def _iter_python_files(root: Path, *, include_tests: bool = True) -> Iterable[Path]:
    for path in root.rglob("*.py"):
        relative = path.relative_to(root).as_posix()
        if relative.startswith("tmp/") or "/migrations/" in f"/{relative}":
            continue
        if not include_tests and ("/test" in f"/{relative}" or relative.endswith("tests.py")):
            continue
        yield path


def _classes(root: Path) -> set[str]:
    names: set[str] = set()
    for path in _iter_python_files(root):
        try:
            tree = ast.parse(_read(path))
        except SyntaxError:
            continue
        names.update(
            node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
        )
    return names


def _db_tables(root: Path) -> set[str]:
    tables: set[str] = set()
    for path in _iter_python_files(root, include_tests=False):
        try:
            tree = ast.parse(_read(path))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            for item in node.body:
                if not isinstance(item, ast.ClassDef) or item.name != "Meta":
                    continue
                for statement in item.body:
                    if (
                        isinstance(statement, ast.Assign)
                        and any(
                            isinstance(target, ast.Name)
                            and target.id == "db_table"
                            for target in statement.targets
                        )
                        and isinstance(statement.value, ast.Constant)
                        and isinstance(statement.value.value, str)
                    ):
                        tables.add(statement.value.value)
    return tables


def _index_names(root: Path) -> set[str]:
    names: set[str] = set()
    for path in (root / "apps").glob("*/migrations/*.py"):
        names.update(MIGRATION_INDEX_RE.findall(_read(path)))
    return names


# Máquinas de estado cujo vocabulário documental é comparado com o código real.
# Cada entrada mapeia o atributo documentado para ``(ClassePai, ClasseEnum)``.
STATE_MACHINE_CLASSES: dict[str, tuple[str, str]] = {
    "lifecycle_status": ("ServiceApplication", "LifecycleStatus"),
    "payment_state": ("ServiceApplication", "PaymentState"),
    "dataset_audit_state": ("ServiceApplication", "DatasetAuditState"),
    "payment_instruments.state": ("PaymentInstrument", "State"),
}

# Cabeçalhos de tabela que declaram uma coluna de estado (primeira coluna).
STATE_TABLE_HEADERS = {
    "estado",
    "estados",
    "código",
    "codigo",
    "status",
    "state",
    "payment_state",
    "lifecycle_status",
    "dataset_audit_state",
}

# Tokens que representam o estado nulo documentado (``None``/``NULL``).
NULL_STATE_TOKENS = {"none", "null"}

TABLE_SEPARATOR_CELL_RE = re.compile(r":?-{3,}:?")


def _choice_values(node: ast.ClassDef) -> set[str]:
    """Extrai os valores de um ``TextChoices`` declarado como ``NOME = "valor"``."""

    values: set[str] = set()
    for statement in node.body:
        if not isinstance(statement, ast.Assign):
            continue
        if not any(isinstance(target, ast.Name) for target in statement.targets):
            continue
        value = statement.value
        if isinstance(value, ast.Tuple) and value.elts:
            first = value.elts[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                values.add(first.value)
        elif isinstance(value, ast.Constant) and isinstance(value.value, str):
            values.add(value.value)
    return values


def _state_machine_values(root: Path) -> dict[str, set[str]]:
    """Lê de ``apps/`` os valores reais das quatro máquinas de estado."""

    nested: dict[str, set[str]] = {}
    for path in _iter_python_files(root, include_tests=False):
        try:
            tree = ast.parse(_read(path))
        except SyntaxError:
            continue
        for parent in ast.walk(tree):
            if not isinstance(parent, ast.ClassDef):
                continue
            for child in parent.body:
                if isinstance(child, ast.ClassDef):
                    nested[f"{parent.name}.{child.name}"] = _choice_values(child)
    machines: dict[str, set[str]] = {}
    for field, (parent_class, child_class) in STATE_MACHINE_CLASSES.items():
        values = nested.get(f"{parent_class}.{child_class}")
        if values:
            machines[field] = values
    return machines


def _infer_state_machine(context: str) -> str | None:
    """Deduz a máquina de estado a partir do título/legenda da tabela."""

    ctx = context.lower()
    if "payment_state" in ctx or "agregad" in ctx or "estado financeiro" in ctx:
        return "payment_state"
    if "instrumento" in ctx or "payment instrument" in ctx:
        return "payment_instruments.state"
    if "dataset" in ctx or "auditoria" in ctx or "submiss" in ctx:
        return "dataset_audit_state"
    if "lifecycle" in ctx or "status" in ctx:
        return "lifecycle_status"
    return None


def _split_markdown_row(line: str) -> list[str]:
    row = line.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    return [cell.strip() for cell in row.split("|")]


def _is_table_separator(line: str) -> bool:
    cells = [cell for cell in _split_markdown_row(line) if cell]
    if not cells:
        return False
    return all(TABLE_SEPARATOR_CELL_RE.fullmatch(cell) for cell in cells)


def _is_state_header(cell: str) -> bool:
    return cell.strip().strip("`").strip().lower() in STATE_TABLE_HEADERS


def _check_states(root: Path, documents: list[Path], errors: list[str]) -> None:
    machines = _state_machine_values(root)
    if not machines:
        return
    for document in documents:
        relative_doc = document.relative_to(root)
        lines = _read(document).splitlines()
        heading = ""
        label = ""
        index = 0
        while index < len(lines):
            stripped = lines[index].strip()
            if stripped.startswith("#"):
                heading = stripped.lstrip("#").strip()
                label = ""
                index += 1
                continue
            if not stripped:
                label = ""
                index += 1
                continue
            if (
                "|" in stripped
                and index + 1 < len(lines)
                and _is_table_separator(lines[index + 1])
            ):
                header = _split_markdown_row(stripped)
                if header and _is_state_header(header[0]):
                    machine = _infer_state_machine(f"{heading} {label}")
                    valid = machines.get(machine) if machine is not None else None
                    if valid is not None:
                        row = index + 2
                        while (
                            row < len(lines)
                            and "|" in lines[row]
                            and lines[row].strip()
                        ):
                            cells = _split_markdown_row(lines[row])
                            if cells:
                                token = cells[0].strip().strip("`").strip()
                                if token.lower() in NULL_STATE_TOKENS:
                                    pass
                                elif (
                                    IDENTIFIER_RE.match(token)
                                    and token not in valid
                                ):
                                    errors.append(
                                        f"{relative_doc}: estado '{token}' não "
                                        f"existe em {machine}"
                                    )
                            row += 1
                        index = row
                        continue
            label = stripped
            index += 1


def _management_commands(root: Path) -> dict[str, set[str]]:
    commands: dict[str, set[str]] = {}
    for path in (root / "apps").glob("*/management/commands/*.py"):
        if path.name == "__init__.py":
            continue
        flags: set[str] = set()
        try:
            tree = ast.parse(_read(path))
        except SyntaxError:
            commands[path.stem] = flags
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            function = node.func
            if not isinstance(function, ast.Attribute) or function.attr != "add_argument":
                continue
            for argument in node.args:
                if (
                    isinstance(argument, ast.Constant)
                    and isinstance(argument.value, str)
                    and argument.value.startswith("-")
                ):
                    flags.add(argument.value)
        commands[path.stem] = flags
    return commands


def _normalize_route(route: str) -> str:
    route = route.split("?", 1)[0].strip()
    route = re.sub(r"<[^>]+>", "<>", route)
    return route.strip("/")


def _routes(root: Path) -> set[str]:
    routes: set[str] = set()
    sources = [root / "core/urls.py", *sorted((root / "apps").glob("*/urls.py"))]
    for source in sources:
        for raw in PATH_CALL_RE.findall(_read(source)):
            normalized = _normalize_route(raw)
            if normalized:
                routes.add(normalized)
    return routes


def _make_targets(root: Path) -> set[str]:
    makefile = root / "Makefile"
    if not makefile.is_file():
        return set()
    return set(MAKE_TARGET_RE.findall(_read(makefile)))


def _app_directories(root: Path) -> set[str]:
    return {
        path.name
        for path in (root / "apps").iterdir()
        if path.is_dir() and not path.name.startswith("__")
    }


def _installed_apps(root: Path) -> set[str]:
    return _app_directories(root)


def _tokens(text: str) -> tuple[set[str], set[str]]:
    """Retorna (tokens de código inline, tokens de blocos cercados)."""
    inline = set(INLINE_CODE_RE.findall(text))
    fenced: set[str] = set()
    for block in FENCED_BLOCK_RE.findall(text):
        # Blocos cercados também contêm diagramas/prosa. Só aceitamos linhas
        # que parecem nomes de código (``Classe`` ou ``Classe.atributo``).
        for line in block.splitlines():
            match = CODE_LINE_RE.match(line.strip())
            if match is not None:
                fenced.add(match.group("identifier"))
        fenced.update(INLINE_CODE_RE.findall(block))
    return inline, fenced


def _normalize_path_token(token: str) -> str | None:
    token = token.strip().strip(".,;")
    if not token or token.startswith(("http://", "https://", "mailto:", "..")):
        return None
    if any(char in token for char in GLOB_CHARS) or "..." in token:
        return None
    token = token.split("::", 1)[0]
    match = PATH_SUFFIX_RE.match(token)
    if match is not None:
        token = match.group("path")
    if " " in token or token.startswith("$"):
        return None
    return token


def _check_paths(root: Path, documents: list[Path], errors: list[str]) -> None:
    for document in documents:
        text = _read(document)
        candidates: set[str] = set(INLINE_CODE_RE.findall(text))
        for target in MARKDOWN_LINK_RE.findall(text):
            if target.startswith(("#", "http://", "https://", "mailto:")):
                continue
            candidates.add(target.split("#", 1)[0])
        relative_doc = document.relative_to(root)
        for candidate in candidates:
            token = _normalize_path_token(candidate)
            if token is None:
                continue
            if token.startswith("/"):
                continue
            if token in ALLOWED_MISSING_PATHS:
                continue
            if not token.startswith(CODE_PATH_PREFIXES):
                # Nomes de arquivo soltos (ex.: test_outbox.py) são aceitos
                # quando existem em qualquer ponto do repositório.
                if "/" in token or not token.endswith((".md", ".py")):
                    continue
                if any(path.is_file() for path in root.rglob(token)):
                    continue
                errors.append(
                    f"{relative_doc}: arquivo citado não encontrado: {candidate}"
                )
                continue
            if ".." in Path(token).parts:
                continue
            target = (root / token).resolve()
            if target.exists():
                continue
            errors.append(f"{relative_doc}: caminho citado não encontrado: {candidate}")


def _check_apps(root: Path, documents: list[Path], errors: list[str]) -> None:
    apps = _installed_apps(root)
    for document in documents:
        relative_doc = document.relative_to(root)
        text = _read(document)
        for app in sorted(set(APP_REFERENCE_RE.findall(text))):
            if app not in apps:
                errors.append(f"{relative_doc}: app citado não existe: apps/{app}/")
        if document.name == "ARCHITECTURE.md":
            for app in APP_HEADING_RE.findall(text):
                if app not in apps:
                    errors.append(
                        f"{relative_doc}: seção de app não existe: {app}"
                    )


def _check_commands(root: Path, documents: list[Path], errors: list[str]) -> None:
    commands = _management_commands(root)
    for document in documents:
        relative_doc = document.relative_to(root)
        for block in FENCED_BLOCK_RE.findall(_read(document)):
            # Junta continuações de linha (\) em um comando lógico.
            logical = re.sub(r"\\\n\s*", " ", block).splitlines()
            for line in logical:
                match = MANAGE_COMMAND_RE.search(line)
                if match is None:
                    continue
                command = match.group(1)
                if command in MANAGEMENT_BUILTINS:
                    continue
                if command not in commands:
                    errors.append(
                        f"{relative_doc}: comando manage.py inexistente: {command}"
                    )
                    continue
                for flag in FLAG_RE.findall(line[match.end() :]):
                    if flag in {"--help", "--version"}:
                        continue
                    if flag not in commands[command]:
                        errors.append(
                            f"{relative_doc}: flag {flag} não existe em "
                            f"manage.py {command}"
                        )


def _looks_like_class(token: str) -> bool:
    return token.endswith(CLASS_SUFFIXES) and token not in NON_CODE_CAMEL_TOKENS


def _check_classes(root: Path, documents: list[Path], errors: list[str]) -> None:
    classes = _classes(root)
    for document in documents:
        relative_doc = document.relative_to(root)
        inline, fenced = _tokens(_read(document))
        for token in sorted(inline | fenced):
            if not IDENTIFIER_RE.match(token):
                continue
            if token in NON_CODE_CAMEL_TOKENS:
                continue
            if not _looks_like_class(token):
                continue
            if token in classes:
                continue
            errors.append(f"{relative_doc}: classe/serviço citado não existe: {token}")


def _check_tables_and_indexes(
    root: Path, documents: list[Path], errors: list[str]
) -> None:
    tables = _db_tables(root)
    indexes = _index_names(root)
    for document in documents:
        relative_doc = document.relative_to(root)
        text = _read(document)
        for table in CREATE_TABLE_RE.findall(text):
            if table not in tables:
                errors.append(
                    f"{relative_doc}: tabela citada não existe: {table}"
                )
        for index in CREATE_INDEX_RE.findall(text):
            if index not in indexes:
                errors.append(
                    f"{relative_doc}: índice citado não existe: {index}"
                )
        if document.name == "ARCHITECTURE.md":
            parts = text.split("## 34.2 Tabelas principais", 1)
            if len(parts) == 2:
                section = parts[1].split("## 34.3", 1)[0]
                for block in FENCED_BLOCK_RE.findall(section):
                    for line in block.splitlines():
                        table = line.strip()
                        if not re.fullmatch(r"[a-z_][a-z0-9_]*", table):
                            continue
                        if table not in tables:
                            errors.append(
                                f"{relative_doc}: tabela citada não existe: {table}"
                            )


def _check_routes(root: Path, documents: list[Path], errors: list[str]) -> None:
    routes = _routes(root)
    for document in documents:
        relative_doc = document.relative_to(root)
        for block in FENCED_BLOCK_RE.findall(_read(document)):
            for raw_line in block.splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                match = DOC_ROUTE_RE.match(line)
                route = match.group(1) if match is not None else None
                if route is None and PURE_ROUTE_RE.match(line):
                    route = line
                if route is None:
                    continue
                normalized = _normalize_route(route)
                if normalized and normalized not in routes:
                    errors.append(
                        f"{relative_doc}: rota citada não existe: {route}"
                    )


def _check_make_targets(root: Path, documents: list[Path], errors: list[str]) -> None:
    targets = _make_targets(root)
    for document in documents:
        relative_doc = document.relative_to(root)
        for target in re.findall(r"\bmake\s+([a-z][a-z0-9_-]*)", _read(document)):
            if target in targets:
                continue
            errors.append(
                f"{relative_doc}: alvo make citado não existe: {target}"
            )


def collect_errors(root: Path | None = None) -> list[str]:
    """Retorna a lista de referências documentais inexistentes."""

    base = (root or REPO_ROOT).resolve()
    documents = _documents(base)
    errors: list[str] = [
        f"documento obrigatório ausente: {relative}"
        for relative in DOCUMENTS
        if not (base / relative).is_file()
    ]
    _check_paths(base, documents, errors)
    _check_apps(base, documents, errors)
    _check_commands(base, documents, errors)
    _check_classes(base, documents, errors)
    _check_tables_and_indexes(base, documents, errors)
    _check_states(base, documents, errors)
    _check_routes(base, documents, errors)
    _check_make_targets(base, documents, errors)
    return errors


def main() -> int:
    errors = collect_errors()
    if not errors:
        print(f"check_docs_drift: OK ({len(DOCUMENTS)} documentos verificados)")
        return 0
    print("check_docs_drift: deriva documental encontrada:", file=sys.stderr)
    for error in errors:
        print(f"  - {error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
