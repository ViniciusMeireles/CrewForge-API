import shutil
import tempfile
from pathlib import Path

from django.test import override_settings

SECTION = {'en': '## {title}\n\nText.\n', 'pt-br': '## {title} pt\n\nTexto.\n'}


def write_version(root, document, version, kind='relevant', published_on='2026-01-15'):
    folder = Path(root) / document / str(version)
    folder.mkdir(parents=True)
    texts = {
        'meta.toml': (
            f'kind = "{kind}"\npublished_on = {published_on}\n'
            f'[summary]\nen = "Change {version}"\npt-br = "Mudança {version}"\n'
        ),
        'en.md': SECTION['en'].format(title='Rules'),
        'pt-br.md': SECTION['pt-br'].format(title='Regras'),
    }
    for name, content in texts.items():
        (folder / name).write_text(content, encoding='utf-8')
    return folder


class LegalDocumentsMixin:
    """Publishes versions of the Legal Documents for the current test."""

    def publish(self, **kinds):
        """``publish(terms=['relevant', 'minor'])`` replaces the whole registry."""
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        for document, versions in kinds.items():
            for number, kind in enumerate(versions, start=1):
                write_version(root, document, number, kind)
        settings = override_settings(LEGAL_DOCUMENTS_DIR=root)
        settings.enable()
        self.addCleanup(settings.disable)
        return Path(root)

    def publish_both(self):
        return self.publish(terms=['relevant'], privacy=['relevant'])


def accepted(terms=1, privacy=1):
    versions = {'terms': terms, 'privacy': privacy}
    return [
        {'document': document, 'version': version}
        for document, version in versions.items()
        if version
    ]
