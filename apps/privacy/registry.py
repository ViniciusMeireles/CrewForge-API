import datetime
import hashlib
import re
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise
from pathlib import Path

from django.conf import settings
from django.utils import translation
from django.utils.text import slugify

from apps.accounts.choices import PreferredLanguageChoices
from apps.privacy.choices import (
    LegalBlockTypeChoices,
    LegalDocumentChoices,
    LegalVersionKindChoices,
)

CHECKSUMS_FILE = 'checksums.txt'
META_FILE = 'meta.toml'
LANGUAGES = tuple(PreferredLanguageChoices.values)
UNSUPPORTED_LINE = re.compile(r'^(#|>|\||```|~~~|[*+]\s|\d+[.)]\s|-{3,}$|={3,}$)')
NESTED_ITEM = re.compile(r'^\s+-\s')
UNSUPPORTED_INLINE = re.compile(r'\*|(?<!\w)_|_(?!\w)|`|\]\(|</?[a-zA-Z!]')


class LegalDocumentError(Exception):
    """A Legal Document of the repository is missing, incomplete or malformed."""


@dataclass(frozen=True)
class LegalBlock:
    type: str
    items: tuple[str, ...]


@dataclass(frozen=True)
class LegalSection:
    id: str
    title: str
    blocks: tuple[LegalBlock, ...]


@dataclass(frozen=True)
class LegalVersion:
    document: str
    version: int
    kind: str
    published_on: datetime.date
    summaries: dict[str, str]
    sections: dict[str, tuple[LegalSection, ...]]

    @property
    def is_relevant(self) -> bool:
        return self.kind == LegalVersionKindChoices.RELEVANT

    def summary(self, language: str) -> str:
        return self.summaries[language]

    def title(self, language: str) -> str:
        with translation.override(language):
            return str(LegalDocumentChoices(self.document).label)


Registry = dict[str, tuple[LegalVersion, ...]]


def _parse_blocks(lines: list[str], where: str) -> tuple[LegalBlock, ...]:
    blocks: list[tuple[str, list[str]]] = []
    open_block = False
    for line in lines:
        text = line.strip()
        if not text:
            open_block = False
            continue
        if (
            UNSUPPORTED_LINE.match(text)
            or UNSUPPORTED_INLINE.search(text)
            or NESTED_ITEM.match(line)
        ):
            raise LegalDocumentError(f'{where}: unsupported markup in "{text[:60]}"')
        if text.startswith('- '):
            item = text[2:].strip()
            if blocks and blocks[-1][0] == LegalBlockTypeChoices.LIST:
                blocks[-1][1].append(item)
            else:
                blocks.append((LegalBlockTypeChoices.LIST, [item]))
        elif open_block:
            blocks[-1][1][-1] += f' {text}'
        else:
            blocks.append((LegalBlockTypeChoices.PARAGRAPH, [text]))
        open_block = True
    return tuple(LegalBlock(str(kind), tuple(items)) for kind, items in blocks)


def parse_text(text: str, where: str) -> list[tuple[str, tuple[LegalBlock, ...]]]:
    """Titles and blocks of a text made of ``## `` headings, paragraphs and lists."""
    found: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if line.startswith('## '):
            found.append((line[3:].strip(), []))
        elif found:
            found[-1][1].append(line)
        elif line.strip():
            raise LegalDocumentError(f'{where}: text before the first section')
    if not found:
        raise LegalDocumentError(f'{where}: no section')
    parsed = [(title, _parse_blocks(lines, where)) for title, lines in found]
    for title, blocks in parsed:
        if not title or not blocks:
            raise LegalDocumentError(f'{where}: empty section "{title}"')
        if UNSUPPORTED_INLINE.search(title):
            raise LegalDocumentError(f'{where}: unsupported markup in "{title[:60]}"')
    return parsed


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as exc:
        raise LegalDocumentError(f'{path}: {exc}') from exc


def _load_sections(folder: Path) -> dict[str, tuple[LegalSection, ...]]:
    texts = {
        language: parse_text(
            _read(folder / f'{language}.md'), f'{folder / language}.md'
        )
        for language in LANGUAGES
    }
    ids = [slugify(title) for title, _ in texts[PreferredLanguageChoices.EN]]
    if len(set(ids)) != len(ids) or not all(ids):
        raise LegalDocumentError(f'{folder}: section titles must be unique')
    if any(len(sections) != len(ids) for sections in texts.values()):
        raise LegalDocumentError(f'{folder}: the languages differ in sections')
    return {
        language: tuple(
            LegalSection(section_id, title, blocks)
            for section_id, (title, blocks) in zip(ids, sections, strict=True)
        )
        for language, sections in texts.items()
    }


def _load_version(document: str, version: int, folder: Path) -> LegalVersion:
    where = folder / META_FILE
    try:
        meta = tomllib.loads(_read(where))
    except tomllib.TOMLDecodeError as exc:
        raise LegalDocumentError(f'{where}: {exc}') from exc
    kind, published_on = meta.get('kind'), meta.get('published_on')
    summaries = meta.get('summary')
    if kind not in LegalVersionKindChoices.values:
        raise LegalDocumentError(f'{where}: invalid kind')
    if type(published_on) is not datetime.date:
        raise LegalDocumentError(f'{where}: invalid published_on')
    if not isinstance(summaries, dict) or not all(
        isinstance(summaries.get(language), str) and summaries[language].strip()
        for language in LANGUAGES
    ):
        raise LegalDocumentError(f'{where}: a summary is needed in every language')
    return LegalVersion(
        document=document,
        version=version,
        kind=kind,
        published_on=published_on,
        summaries={language: summaries[language].strip() for language in LANGUAGES},
        sections=_load_sections(folder),
    )


def _load_document(document: str, folder: Path) -> tuple[LegalVersion, ...]:
    names = sorted(entry.name for entry in folder.iterdir()) if folder.is_dir() else []
    if sorted(names) != sorted(str(number + 1) for number in range(len(names))):
        raise LegalDocumentError(f'{folder}: versions must be consecutive from 1')
    versions = tuple(
        _load_version(document, number, folder / str(number))
        for number in range(1, len(names) + 1)
    )
    if versions and not versions[0].is_relevant:
        raise LegalDocumentError(f'{folder}: version 1 must be relevant')
    for previous, following in pairwise(versions):
        if following.published_on < previous.published_on:
            raise LegalDocumentError(
                f'{folder}: version {following.version} is older than the previous one'
            )
    return versions


@lru_cache(maxsize=8)
def load_documents(path: str) -> Registry:
    root = Path(path)
    if not root.is_dir():
        raise LegalDocumentError(f'{root}: folder not found')
    unknown = {entry.name for entry in root.iterdir() if entry.is_dir()} - set(
        LegalDocumentChoices.values
    )
    if unknown:
        raise LegalDocumentError(f'{root}: unknown documents {sorted(unknown)}')
    loaded = {
        document: _load_document(document, root / document)
        for document in LegalDocumentChoices.values
    }
    return {document: versions for document, versions in loaded.items() if versions}


def registry() -> Registry:
    return load_documents(str(settings.LEGAL_DOCUMENTS_DIR))


def current(document: str) -> LegalVersion | None:
    versions = registry().get(document)
    return versions[-1] if versions else None


def current_documents() -> list[LegalVersion]:
    return [versions[-1] for versions in registry().values()]


def latest_relevant(document: str) -> int:
    return max(
        (v.version for v in registry().get(document, ()) if v.is_relevant), default=0
    )


def compute_checksums(root: Path, documents: Registry) -> dict[str, str]:
    checksums = {}
    for document, versions in documents.items():
        for entry in versions:
            digest = hashlib.sha256()
            for name in (META_FILE, *(f'{language}.md' for language in LANGUAGES)):
                content = (root / document / str(entry.version) / name).read_bytes()
                digest.update(f'{name}\0{len(content)}\0'.encode() + content)
            checksums[f'{document}/{entry.version}'] = digest.hexdigest()
    return checksums


def read_checksums(root: Path) -> dict[str, str]:
    path = root / CHECKSUMS_FILE
    if not path.is_file():
        return {}
    checksums = {}
    for line in _read(path).splitlines():
        if not line.strip():
            continue
        digest, _separator, key = line.partition('  ')
        checksums[key.strip()] = digest
    return checksums
