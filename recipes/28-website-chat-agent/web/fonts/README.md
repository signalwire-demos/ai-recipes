# Fonts

The two SignalWire brand faces this page uses, served from the recipe itself so
the page makes no third-party request and still looks right run standalone.
Latin subset only; both are variable, so one file covers every weight used.

| File | Family | Weights used | Upstream |
|---|---|---|---|
| `instrument-sans.woff2` | Instrument Sans | 600, 700 | https://github.com/Instrument/instrument-sans |
| `lexend.woff2` | Lexend | 400, 500 | https://github.com/googlefonts/lexend |

Both are licensed under the SIL Open Font License 1.1, which permits
redistribution and bundling. The licence text lives with each project upstream.

Copies of the files in `/static/fonts` on the demo host. They are duplicated
rather than shared because a recipe has to run on its own with `python app.py`,
where that host does not exist.
