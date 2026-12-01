# Publication scan (M7)

The publication gate from `docs/spec/quality.md`, executed
2026-11-30 against the full git history of this repo. The repo
stays private. Nothing in this scan rewrites history; findings
that live in history are reported here for the owner's decision.

## What was scanned, and how

Three passes, all over history, not just the working tree.

1. gitleaks 8.30.1 (the version CI pins), full history:

   ```sh
   curl -sSfL https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_linux_x64.tar.gz | tar -xz gitleaks
   ./gitleaks git --redact --report-format json --report-path gitleaks-history.json .
   ```

   Output: `45 commits scanned`, `scanned ~1897177 bytes (1.90 MB)`,
   `no leaks found`, exit code 0.

2. A deny-list scan of every blob in every ref
   (`git rev-list --objects --all`, each blob read with
   `git cat-file` and matched case-insensitively): 615 objects over
   88 commits at final scan time. The deny list (27 terms) was
   built without copying anything sensitive into this repo. It was
   assembled in a scratch directory from:

   - Every email address, host name, URL host, and password value
     extracted automatically from the old implementation's tracked
     files. The old tool's config held a real CouchDB password and
     a personal-domain database host; both exact values were deny
     terms.
   - A hand list for the old tool's world: the owner's personal and
     work email addresses, the owner's personal domain and its
     database subdomain, the tailnet DNS suffix and the owner's
     tailnet name, tailnet IP ranges (100.64.0.0/10), the owner's
     absolute home path, internal machine nicknames in full
     tailnet form, and the old tool's two CouchDB database names.
   - Customer names and camera lists: the old repo's tracked files
     contain none. Its data lived in CouchDB and was never in
     either repo's files. As a cross-check, the blob census above
     was filtered for spreadsheet and data files: no `.xlsx`,
     `.csv`, or `.ndjson` blob exists anywhere in this repo's
     history before M7. No customer camera list was ever committed
     here. (The one spreadsheet added by M7 itself is the
     synthetic example, below.)

3. Credential-shaped regexes over the full history diff
   (`git log -p --all`, 2.16 MB of diff text): AWS access keys,
   GitHub tokens, Anthropic keys, OpenAI-style keys, private key
   blocks, bearer tokens, JWTs, basic-auth URLs, `password =`,
   `api_key =`, `secret =`, and `token =` assignments with
   credential-length values, the owner's absolute home path, and
   tailnet IP addresses.

## Results

Clean, with three findings to classify. None is a credential,
a customer name, or a camera list.

### No hits at all

- gitleaks: no leaks in the full history.
- Every credential regex in pass 3: 0 matches.
- 21 of 27 deny terms: 0 blob hits. That includes every personal
  and work email address on the list, the exact CouchDB password
  value from the old config, the personal-domain database host,
  the tailnet suffix and name, the tailnet IP ranges, and both old
  CouchDB database names. The old tool's secrets and internal
  addresses never entered this repo.

### Finding 1: the owner's absolute home path in three docs (real, low severity, fixed in the tree)

Four lines in three files contained the owner's absolute home
directory path (the `/home/<owner>/...` form): `docs/spec/overview.md`
(the old implementation's location), `docs/build-status.md` (two
backup and salvage directories from the M3 parity work), and
`docs/trap-inventory.md` (the old research agent's skills path).

Real, because the path names the owner's OS account. Low severity,
because the account name is already public through the GitHub
account name and the commit author name, and the lines carry no
hostname, address, or credential. M7 removed all four lines from
the working tree (the files now describe the locations without the
path). The lines remain in past commits. Removing them there is a
history rewrite, which the M7 brief forbids; the disposition is
the owner's (accept, or publish from a single squashed commit, as
quality.md already provides).

### Finding 2: email addresses in commit metadata, none in any file (real, inherent to publishing history)

No email address appears in any file blob in any commit (`git grep`
for each address domain across all commits returns nothing). The
addresses exist only as git author and committer metadata:

- The owner's commit identity (his personal contact domain):
  48 commits.
- The build agent's identity (`muse@` on the same domain):
  10 commits.
- The dev-session tool's noreply identity: 30 commits.

Not a credential and not file content, but publishing the history
publishes the owner's commit email. Same disposition as Finding 1:
the owner's call, and a squashed-commit publication avoids it
entirely.

### Finding 3: public URLs and a machine nickname (false positives)

- `www.verkada.com` (10 blobs) and `docs.verkada.com` (1 blob):
  Verkada's public HCL and pricing pages. They are the tool's
  default sync URLs in `src/camdb/services/` and appear in a
  synthetic pricing fixture. Public vendor addresses the tool
  exists to read; intended.
- `example.com` (11 blobs): test fixtures using the reserved
  example domain. Intended.
- `pypi.org` and `files.pythonhosted.org` (5 blobs each): package
  index URLs inside `uv.lock`. Intended.
- The word `mainframe` (3 diff occurrences): build-process prose
  in `docs/build-status.md` naming the build host by its nickname.
  No tailnet name, IP, or any address form appears anywhere. A
  generic word with no reachability information; not a problem.

## Dependency license audit

`uv run --with pip-licenses pip-licenses` over the locked
environment (65 packages, runtime and dev): MIT, BSD-2-Clause,
BSD-3-Clause, Apache-2.0, MPL-2.0 (pathspec, a dev tool), PSF-2.0,
ISC, Zope Public License, and pypdfium2's bundled PDFium
(BSD-3-Clause and Apache-2.0). No AGPL, GPL, or LGPL dependency
exists. The gate's license condition passes.

## Synthetic fixtures: clean by construction

Every fixture in this repo was invented for this repo. Test
inventories use the fictional manufacturers Acme Optics and
Northlight Imaging and invented models; the HCL fixture is a
synthetic page; the Verkada pricing fixture reproduces the shape
of Verkada's public pricing page with a handful of its public
models and prices. The eval set names real manufacturer models
because it scores research against public datasheet facts; it
contains no customer, site, or deployment data.

How we know: the deny-list scan above ran over the fixture blobs
too and returned only the Finding 3 public URLs, and
`examples/example-inventory.xlsx`, the one spreadsheet in the
repo, has its exact rows pinned by `tests/test_examples.py`, so
its contents cannot drift without a test failing.

## Gate summary

- Full-history gitleaks scan: clean.
- Deny-list grep over the full history: no customer names, no
  credentials, no internal addresses. Two low-severity items
  (Findings 1 and 2) are inherent to the existing history and
  are the owner's decision before any public flip.
- Dependency license audit: clean, no AGPL.
- README disclaimer ("This is not an official Verkada or
  Anthropic product"): present.
- The repo was not made public, and no history was rewritten.
