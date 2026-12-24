# Legal Documents

How to publish a version of the Terms of Use or the Privacy Policy. The texts come from the lawyer; this repository only
versions and serves them.

## Files

```
apps/privacy/documents/
├── checksums.txt
├── terms/1/{meta.toml, en.md, pt-br.md}
└── privacy/1/{meta.toml, en.md, pt-br.md}
```

`meta.toml`:

```toml
kind = "relevant"          # or "minor"; version 1 is always relevant
published_on = 2027-01-15

[summary]                  # what changed, shown before the acceptance
en = "New section about cookies."
pt-br = "Nova seção sobre cookies."
```

The texts accept `## ` section titles, paragraphs and `- ` lists. Anything else is refused: bold, italics, links, nested lists, tables, numbered
lists and HTML. Both languages need the same sections in the same order.

## Publishing

1. Create the folder of the next number. Never edit or delete a published one: a mistake is fixed with a new version.
2. Choose the kind. `relevant` blocks **every** User until they accept; `minor` only notifies them.
3. Run `python manage.py legal_checksums` and commit the new line of `checksums.txt`.
4. Run `python manage.py check --tag legal_documents`. The process also refuses to start with a malformed registry.
5. Deploy. The version is current from then on, and a minor one is announced by `announce_minor_versions` within the hour.

Reverting the deploy is only safe while nobody has accepted the version.

`apps/privacy/sample_documents/` has texts without legal value for local use and e2e: set
`LEGAL_DOCUMENTS_DIR=apps/privacy/sample_documents`.
