# Fonts

The three SignalWire brand faces, served from this host so a public page makes
no third-party request. Latin subset only; Instrument Sans and Lexend are
variable, so one file covers both weights the page uses.

| File | Family | Weights used | Upstream |
|---|---|---|---|
| `instrument-sans.woff2` | Instrument Sans | 600, 700 | https://github.com/Instrument/instrument-sans |
| `lexend.woff2` | Lexend | 400, 500 | https://github.com/googlefonts/lexend |
| `jetbrains-mono.woff2` | JetBrains Mono | 400 | https://github.com/JetBrains/JetBrainsMono |

All three are licensed under the SIL Open Font License 1.1, which permits
redistribution and bundling. The licence text lives with each project upstream.

The `@font-face` rules are in `serve.py`, beside the rest of the page's CSS.
Replacing a file means checking the weights above still resolve.
