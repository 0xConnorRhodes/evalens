# Security policy

## Reporting a vulnerability

Please report security issues privately through GitHub's
"Report a vulnerability" button (Security tab → Advisories) on this
repository rather than in a public issue. Expect an acknowledgement
within a week.

## Design notes

- Evalens holds no credentials. Claude authentication belongs to the
  Claude Code CLI; Evalens never reads credential or keychain files.
- The database is a local SQLite file; there is no hosted component.
- `evalens serve` binds to 127.0.0.1 by default and has no
  authentication. It rejects non-localhost Host headers and
  cross-site Origin on non-GET requests.
- Web pages and PDFs fetched during research are untrusted input.
  The research agent has no shell or file access.
