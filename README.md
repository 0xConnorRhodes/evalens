# CamDB

Custom agent harness for research and comparing security cameras.

> Status: early development (milestone M0, skeleton only). Nothing
> below the install line works yet.

<!-- TODO(M7): one screenshot of the review page. -->

## Quickstart

```sh
uv tool install git+https://github.com/0xConnorRhodes/camdb-public
camdb serve
```

<!-- TODO(M7): full quickstart with the example spreadsheet in examples/. -->

## How authentication works

CamDB never handles, stores, or asks for Claude credentials. Research
runs the unmodified Claude Code CLI through the Claude Agent SDK, and
that CLI owns authentication: either your own Claude Code login (run
`claude` once and sign in) or your own `ANTHROPIC_API_KEY`. The
`research.auth` setting picks the route explicitly.

<!-- TODO(M4): route detection, env scrubbing, and cost labeling details. -->

## What the fetcher does

<!-- TODO(M4): what is downloaded, from where, and where the datasheet cache lives. -->

## License

MIT. See [LICENSE](LICENSE).
