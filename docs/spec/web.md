# Web UI

Server-rendered Flask with Jinja templates and htmx. Vendored
Bootstrap 5, light theme. No JavaScript framework, no build step,
no CDN: every asset ships in the package. Served by waitress. The
service layer is synchronous sqlite3 and v1 needs no public JSON
API (the CLI's `--format json` is the machine interface), which is
why Flask over FastAPI.

Visual rules ("not AI slop", made concrete): stock Bootstrap
components only, the system font stack, one accent color, no
gradients, no hero sections, no emoji or decorative icons, no
marketing copy. Dense tables are the primary surface. Forms are
generated from the field registry. Every empty page states what
belongs there and offers the action that fills it.

## Server behavior (`camdb serve`)

- Binds 127.0.0.1 only by default. `--host` with a non-loopback
  address prints a warning: there is no authentication.
- Default port 8765. If the port is busy, probe `/healthz`: if a
  CamDB serving the same database answers, open the browser to it
  and exit; otherwise take the next free port.
- Opens the browser by default (`--no-open` suppresses). Reports
  stay no-open by default; serve is the interactive entry point.
- Foreground process, no daemon mode.
- Security for a local server that can spend money: reject
  requests with a non-localhost Host header (DNS rebinding), and
  reject cross-site Origin / Sec-Fetch-Site on non-GET requests.
- Research started from the web runs as a detached child
  `camdb research run` process and is observed through the
  database, exactly as the CLI observes it. Stop sets
  `cancel_requested`.

## Pages and parity

Every service operation has a web route; a parity test asserts
it (quality.md). The home page is a drop zone: upload a
spreadsheet and see matched / new / pending counts with the
next-action button (run the report, start research). Progress
pages poll a fragment about once a second (htmx), because the
database is already the progress channel; no SSE in v1.

## Review

The review queue is the center of the UI.

- Header shows the queue count and position.
- Left pane: the pending-field table for one camera: field, old
  value to new value, and under each agent-written value its
  evidence quote and page link. Clicking a field points the PDF
  pane at that page (`#page=N`). A value whose quote failed
  mechanical verification is flagged visually.
- Right pane: the datasheet PDF in the browser's native viewer
  (an iframe over `GET /datasheets/<id>`, served inline, addressed
  by id never by path). Search, zoom, and text selection come
  free. No pdf.js and no server-side page rendering in v1.
- Keyboard flow: `a` approve and advance, `j`/`k` move between
  fields, `e` edit a field inline (recorded as a human change),
  `x` reject a field (reverts that field's value), `v` mark the
  channel count verified, `r` requeue for research with an
  optional note, `d` wrong datasheet (detach and requeue), `s`
  skip, `u` undo the last approval, `?` shows the key list.
- Approving auto-advances to the next camera and preloads its
  PDF; when consecutive cameras share one series datasheet, the
  iframe is not reloaded.
- Review works while research is still running; the reviewer is
  never blocked on the whole queue finishing.
- No bulk approval. Approval is one keystroke per camera, and
  that is fast enough; bulk approval defeats the audit the review
  exists for.
- Failed research has a review home: a camera that failed twice
  appears in review with the agent's failure note and no changes.
  The reviewer can paste a datasheet URL, upload a PDF (creating
  a URL-less datasheet row), or approve the camera as-is.

## Errors in the UI

An error banner shows the one-line summary, an expandable section
with the raw error text unaltered, and a copy button. The team
sends the owner the error text; it is never paraphrased or
swallowed (see quality.md for the error format rules).
