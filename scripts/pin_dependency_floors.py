import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = ROOT / 'pyproject.toml'
LOCK = ROOT / 'uv.lock'
REQUIREMENT = re.compile(
    r'^(\s*")([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?([^"]*)(",?\s*)$'
)
FLOOR = re.compile(r'>=\s*[^,\s]+')


def canonical(name: str) -> str:
    return re.sub(r'[-_.]+', '-', name).lower()


def locked_versions() -> dict[str, str]:
    lock = tomllib.loads(LOCK.read_text())
    return {canonical(pkg['name']): pkg['version'] for pkg in lock['package']}


def pin(lines: list[str], versions: dict[str, str]) -> list[str]:
    changes = []
    in_block = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.endswith('= [') and (
            stripped.startswith('dependencies') or not stripped.startswith('[')
        ):
            in_block = True
            continue
        if in_block and stripped.startswith(']'):
            in_block = False
            continue
        if not in_block or not (match := REQUIREMENT.match(line)):
            continue
        prefix, name, extras, spec, suffix = match.groups()
        version = versions.get(canonical(name))
        constraint, marker_sep, marker = spec.partition(';')
        if version is None or not FLOOR.search(constraint):
            continue
        new_spec = FLOOR.sub(f'>={version}', constraint, count=1) + marker_sep + marker
        if new_spec != spec:
            lines[index] = f'{prefix}{name}{extras or ""}{new_spec}{suffix}'
            changes.append(f'{name}: {spec} -> {new_spec}')
    return changes


def main() -> int:
    text = PYPROJECT.read_text()
    lines = text.splitlines(keepends=False)
    tool_start = next(
        (i for i, line in enumerate(lines) if line.startswith('[tool.')), len(lines)
    )
    head, tail = lines[:tool_start], lines[tool_start:]
    changes = pin(head, locked_versions())
    PYPROJECT.write_text('\n'.join(head + tail) + ('\n' if text.endswith('\n') else ''))
    print('\n'.join(changes) or 'pyproject.toml floors already match uv.lock')
    return 0


if __name__ == '__main__':
    sys.exit(main())
