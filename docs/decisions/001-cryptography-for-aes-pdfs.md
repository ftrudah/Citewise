# ADR-001: Add `cryptography` so pypdf can read AES-encrypted PDFs

## Status

Accepted (owner-approved 2026-12-03)

## Date

2026-12-03

## Context

- Citewise extracts text with `pypdf` 7.1.0 (PRD tech stack). pypdf reads RC4-encrypted PDFs on its own, but AES needs an extra package. The installation guide says: "If you plan to use pypdf for encrypting or decrypting PDFs that use AES, you will need to install some extra dependencies."
- A PDF can be AES-encrypted with an empty user password, which only restricts printing or copying. It opens in a viewer without a password, so the person uploading it may not know it's encrypted. How common these are among Citewise's likely uploads is unmeasured.
- Without the extra package, `extract_pages` fails with `pypdf.errors.DependencyError: cryptography>=3.1 is required for AES algorithm`. This was code-review finding 3 on `scripts/show_chunks.py` (2026-12-03). Ingestion (`ingest.py`, not built yet) will call the same `extract_pages`, so it would fail there too.
- The PRD's Boundaries make any dependency beyond the listed ones "Ask first".

## Decision

Install pypdf's `crypto` extra, the documented method:

```bash
pip install "pypdf[crypto]==7.1.0"
```

In `requirements.txt`, pin `pypdf[crypto]==7.1.0`, so the file says why `cryptography` is there. Also pin what the extra installs: `cryptography==51.0.1`, plus its dependencies `cffi==2.1.1` and `pycparser==3.12`. pypdf uses `cryptography` automatically when it's installed, so `extract.py` doesn't change. A test in `tests/test_extract.py` writes and reads back AES-128 and AES-256 PDFs, and it fails if `cryptography` is ever removed.

- **Version floor:** pypdf 7.1.0's package metadata requires `cryptography>=43` for this extra. Its error message says `>=3.1`, which is out of date. pip enforces the metadata, so `>=43` is the real floor.
- **Version chosen:** 51.0.1, the current release on PyPI on 2026-12-03, licensed Apache-2.0 OR BSD-3-Clause.
- **Python floor:** `cryptography` alone supports Python >=3.9, but the pinned set needs **3.11 or later**: `pycparser` 3.12 requires >=3.11 and `cffi` 2.1.1 requires >=3.10. Citewise uses 3.12.

## Alternatives considered

### `pycryptodome` (pypdf's `cryptodome` extra)

- Pros: pypdf supports it too.
- Cons: pypdf's docs prefer the other library: "We recommend pyca/cryptography. Alternatively, you can use pycryptodome."
- Rejected: follow the library's recommendation.

### No new dependency; report AES PDFs as unreadable

- Pros: no new package to pin and update.
- Cons: common real-world PDFs would fail to upload. This was the behavior before this decision: `show_chunks.py` printed "cannot read …" and stopped.
- Rejected: the owner chose to support these PDFs.

## Consequences

- AES-128 and AES-256 PDFs with an empty user password now extract normally. Verified 2026-12-03 with generated test PDFs: with `cryptography` installed both read, and with it blocked both fail with the `DependencyError` above.
- PDFs that need a password to open still fail, with `File has not been decrypted`. Password entry is out of scope for v1.
- With `cryptography` installed, two more failures can reach the caller. Malformed AES data raises `ValueError` from `cryptography` itself (confirmed: `Invalid key size (80) for AES.`). Encryption that pypdf doesn't implement, such as certificate-based `/Adobe.PubSec`, raises `NotImplementedError`. `show_chunks.py` reports both as "cannot read …", and `ingest.py` must handle them too when it's written.
- Three more pinned packages, two of them compiled (`cryptography`, `cffi`). **Unverified:** that Vercel's Python build installs them cleanly on Python 3.11 or later. Tracked in PRD open question 1.
- **Open (owner):** pypdf decrypts owner-password PDFs without checking their permission flags. Citewise will therefore extract, store and quote text from a PDF whose author disallowed copying. Whether to refuse such PDFs is undecided.
- `cryptography` is a security library. Nothing in the repo updates dependencies automatically yet, so check for new releases when updating `requirements.txt`.

## Update 2026-12-30: pypdf 7.2.0

The pin moved from 7.1.0 to 7.2.0 for GHSA-vxwm-8m4v-3m2w (crafted character maps using excessive memory, https://github.com/advisories/GHSA-vxwm-8m4v-3m2w). The decision is unchanged: 7.2.0's metadata still requires `cryptography>=43` for the `crypto` extra, and no other pin moved. The versions above are what was decided at the time.

## Sources

- pypdf installation guide, "Optional dependencies": https://pypdf.readthedocs.io/en/stable/user/installation.html
- pypdf encryption and decryption guide: https://pypdf.readthedocs.io/en/stable/user/encryption-decryption.html
- pypdf 7.1.0 package metadata (installed `METADATA`): `Requires-Dist: cryptography>=43 ; extra == "crypto"`
- `cryptography` on PyPI: https://pypi.org/project/cryptography/
