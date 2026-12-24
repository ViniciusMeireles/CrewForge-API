import tempfile
from io import StringIO
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

from apps.privacy import registry
from apps.privacy.checks import check_legal_documents
from apps.privacy.registry import LegalDocumentError, load_documents, parse_text
from apps.privacy.tests.helpers import LegalDocumentsMixin, write_version

REPOSITORY = settings.BASE_DIR / 'apps' / 'privacy'


class RepositoryDocumentsTestCase(SimpleTestCase):
    def test_repository_folders_are_valid(self):
        for name in ('documents', 'sample_documents'):
            with (
                self.subTest(name=name),
                override_settings(LEGAL_DOCUMENTS_DIR=str(REPOSITORY / name)),
            ):
                self.assertEqual(check_legal_documents(None), [])


class ParseTextTestCase(SimpleTestCase):
    def test_sections_paragraphs_and_lists(self):
        text = (
            '## One\n\nFirst line\nsecond line.\n\nOther.\n\n'
            '- a\n  b\n- c\n\n## Two\n\nEnd.'
        )
        sections = parse_text(text, 'x')
        self.assertEqual([title for title, _ in sections], ['One', 'Two'])
        self.assertEqual(
            [(block.type, block.items) for block in sections[0][1]],
            [
                ('paragraph', ('First line second line.',)),
                ('paragraph', ('Other.',)),
                ('list', ('a b', 'c')),
            ],
        )

    def test_refused_texts(self):
        for text in (
            '',
            'Intro\n\n## One\n\nText.',
            '## One\n\n## Two\n\nText.',
            '## One\n\n### Sub',
            '## **One**\n\nText.',
            '## [One](https://example.com)\n\nText.',
            '## One\n\n**bold**',
            '## One\n\n[link](https://example.com)',
            '## One\n\n<script>alert(1)</script>',
            '## One\n\n1. first',
            '## One\n\nSome *italic* text',
            '## One\n\nSome _italic_ text',
            '## One\n\n- a\n  - nested',
            '## One\n\n| a | b |',
        ):
            with self.subTest(text=text), self.assertRaises(LegalDocumentError):
                parse_text(text, 'x')


class RegistryTestCase(LegalDocumentsMixin, SimpleTestCase):
    def test_empty(self):
        self.assertEqual(registry.current_documents(), [])
        self.assertIsNone(registry.current('terms'))
        self.assertEqual(registry.latest_relevant('terms'), 0)

    def test_current_and_latest_relevant(self):
        self.publish(terms=['relevant', 'relevant', 'minor'])
        self.assertEqual(registry.current('terms').version, 3)
        self.assertEqual(registry.latest_relevant('terms'), 2)
        self.assertIsNone(registry.current('privacy'))

    def test_section_anchor_is_the_same_in_both_languages(self):
        self.publish(terms=['relevant'])
        sections = registry.current('terms').sections
        self.assertEqual(sections['en'][0].id, 'rules')
        self.assertEqual(sections['pt-br'][0].id, 'rules')
        self.assertEqual(sections['pt-br'][0].title, 'Regras pt')

    def assert_refused(self, change, message):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write_version(root, 'terms', 1)
            change(root)
            with self.assertRaisesRegex(LegalDocumentError, message):
                load_documents(folder)

    def test_refused_registries(self):
        def edit(name, content):
            return lambda root: (root / 'terms/1' / name).write_text(content)

        summary = '[summary]\nen = "a"\npt-br = "b"\n'
        cases = {
            'missing language': (
                lambda root: (root / 'terms/1/pt-br.md').unlink(),
                'No such file',
            ),
            'skipped version': (
                lambda root: write_version(root, 'terms', 3),
                'consecutive',
            ),
            'first is minor': (
                edit(
                    'meta.toml', f'kind = "minor"\npublished_on = 2026-01-01\n{summary}'
                ),
                'must be relevant',
            ),
            'invalid kind': (
                edit('meta.toml', f'kind = "x"\npublished_on = 2026-01-01\n{summary}'),
                'invalid kind',
            ),
            'invalid date': (
                edit('meta.toml', f'kind = "relevant"\npublished_on = "x"\n{summary}'),
                'published_on',
            ),
            'invalid toml': (edit('meta.toml', 'kind ='), 'meta.toml'),
            'missing summary': (
                edit('meta.toml', 'kind = "relevant"\npublished_on = 2026-01-01\n'),
                'summary',
            ),
            'date goes back': (
                lambda root: write_version(root, 'terms', 2, published_on='2025-01-01'),
                'older',
            ),
            'different sections': (
                edit('pt-br.md', '## A\n\nB.\n\n## C\n\nD.\n'),
                'differ',
            ),
            'repeated titles': (edit('en.md', '## A\n\nB.\n\n## A\n\nD.\n'), 'unique'),
            'unknown document': (
                lambda root: write_version(root, 'cookies', 1),
                'unknown',
            ),
        }
        for name, (change, message) in cases.items():
            with self.subTest(name=name):
                self.assert_refused(change, message)

    def test_missing_folder(self):
        with self.assertRaisesRegex(LegalDocumentError, 'not found'):
            load_documents('/nonexistent/legal')


class ChecksumTestCase(LegalDocumentsMixin, SimpleTestCase):
    def ids(self):
        load_documents.cache_clear()
        return [error.id for error in check_legal_documents(None)]

    def test_version_without_checksum(self):
        self.publish(terms=['relevant'])
        self.assertEqual(self.ids(), ['privacy.E002'])

    def test_command_records_new_versions_and_never_replaces_one(self):
        root = self.publish(terms=['relevant'])
        call_command('legal_checksums', stdout=StringIO())
        self.assertEqual(self.ids(), [])
        before = (root / 'checksums.txt').read_text()

        with (root / 'terms/1/en.md').open('a') as text:
            text.write('\nMore.\n')
        self.assertEqual(self.ids(), ['privacy.E003'])
        call_command('legal_checksums', stdout=StringIO())
        self.assertEqual((root / 'checksums.txt').read_text(), before)
        self.assertEqual(self.ids(), ['privacy.E003'])

    def test_removed_version(self):
        root = self.publish(terms=['relevant'])
        (root / 'checksums.txt').write_text('abc  privacy/1\n')
        self.assertEqual(self.ids(), ['privacy.E002', 'privacy.E003'])

    def test_malformed_registry(self):
        root = self.publish(terms=['relevant'])
        (root / 'terms/1/en.md').unlink()
        self.assertEqual(self.ids(), ['privacy.E001'])
