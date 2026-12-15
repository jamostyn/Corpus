# Third-party notices

Corpus is licensed under the GNU AGPL v3.0 (see `LICENSE`). The built
app bundles the components below. Licences were read from each
package's installed metadata (macOS build environment; rechecked 2026-12-14). Versions are those pinned in
`requirements.txt`, which the GitHub builds install; `tests/test_licence_texts.py` fails when the two differ.
Every built app carries the licence texts of what it bundles in its `licenses/` folder, collected at build
time from the packages themselves (`scripts/licence_texts.py`); a bundled part without a text stops the build.

## Why Corpus is AGPL

**PyMuPDF** (PDF reading) is dual-licensed: GNU AGPL v3.0, or a
commercial licence from Artifex. Corpus uses it under the AGPL, which
is why Corpus itself is AGPL and its source is public.

## Bundled in every build

| Component | Version | Licence |
|---|---|---|
| PyMuPDF | 1.28.2 | AGPL-3.0 (or Artifex commercial) |
| Adobe CMaps (`src/vendor/pdfjs/web/cmaps/`, licence in `LICENSE` there) | as in PDF.js 4.4.168 | BSD-3-Clause |
| Foxit fonts (PDFium; `src/vendor/pdfjs/web/standard_fonts/`, licence in `LICENSE_FOXIT`) | as in PDF.js 4.4.168 | BSD-3-Clause |
| Liberation Sans fonts (`src/vendor/pdfjs/web/standard_fonts/`, licence in `LICENSE_LIBERATION`) | as in PDF.js 4.4.168 | OFL-1.1 |
| App icon (`dist_assets/Corpus.icns`, `Corpus.ico`) | n/a | Made for Corpus; covered by Corpus's licence |
| PDF.js (Mozilla; `src/vendor/pdfjs/`, licence in `src/vendor/pdfjs/LICENSE`) | 4.4.168 | Apache-2.0 |
| citeproc-js (Frank Bennett; `src/vendor/citeproc/citeproc.js`, licence in its header; last line changed so it loads as a browser script) | 2.4.63 | AGPL-3.0-or-later (or CPAL-1.0) |
| CSL styles: APA 7th, MLA 9th, Chicago author-date, Cite Them Right (Harvard), NLM/Vancouver, IEEE (Citation Style Language project; `src/vendor/citeproc/styles/`, authors in each file) | as of 2026-10-29 | CC BY-SA 3.0 |
| CSL locales en-US, en-GB (Citation Style Language project; `src/vendor/citeproc/locales/`) | as of 2026-10-29 | CC BY-SA 3.0 |
| Python (the interpreter, bundled by PyInstaller; 3.12 on the GitHub builds) | 3.12 | PSF-2.0 |
| Flask | 3.1.3 | BSD-3-Clause |
| Werkzeug | 3.1.8 | BSD-3-Clause |
| Jinja2 | 3.1.6 | BSD-3-Clause |
| MarkupSafe | 3.0.3 | BSD-3-Clause |
| itsdangerous | 2.2.0 | BSD-3-Clause |
| click | 8.4.2 | BSD-3-Clause |
| blinker | 1.9.0 | MIT |
| pywebview | 6.2.1 | BSD-3-Clause |
| bottle (pywebview dependency) | 0.13.4 | MIT |
| proxy_tools (pywebview dependency) | 0.1.0 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| requests | 2.34.2 | Apache-2.0 |
| urllib3 | 2.7.0 | MIT |
| idna | 3.18 | BSD-3-Clause |
| charset-normalizer | 3.4.9 | MIT |
| certifi | 2026.7.22 | MPL-2.0 |
| keyring | 25.7.0 | MIT |
| jaraco.classes / jaraco.functools / jaraco.context | 3.4.0 / 4.6.0 / 6.1.2 | MIT |
| more-itertools | 11.1.0 | MIT |

## Native libraries inside the bundled Python and PyMuPDF

OpenSSL 3 (Apache-2.0), zstd (BSD-3-Clause), xz / liblzma (public domain), mpdecimal (BSD-2-Clause) and MuPDF
(AGPL-3.0, covered by PyMuPDF's `COPYING`). The texts for the first four are in the project's `licenses/native/`,
written from the libraries' published licences (not read from the bundled binaries), and travel in every build
that contains the library. Python's own licence text is copied from the interpreter at build time.

## macOS build only

| Component | Version | Licence |
|---|---|---|
| pyobjc-core, pyobjc-framework-Cocoa / Quartz / WebKit / Security / UniformTypeIdentifiers | 12.2.1 | MIT |

## Windows build only

The Windows app additionally bundles **pythonnet** and **pywin32-ctypes** (the GitHub workflows install
pythonnet unpinned; keyring brings pywin32-ctypes unpinned) and, inside the pywebview package, Microsoft's
**WebView2 SDK** files (`Microsoft.Web.WebView2.*.dll`, `WebView2Loader.dll`; BSD-3-Clause, text in
`licenses/native/webview2.txt`, written from Microsoft's published licence). The Windows build collects the
licence texts of pythonnet and pywin32-ctypes from the installed packages like any other part. Their versions
and licences (pythonnet is MIT, pywin32-ctypes is BSD-3-Clause as far as is known) have not been read in a
Windows environment: unverified until a Windows build's `licenses/` folder is looked at.

## Build-time and test-only (not bundled)

**PyYAML** 6.0.3 (MIT) is installed for the tests and left out of the app by the build spec.
**PyInstaller** 6.22.1 packages the app. It is GPL-2.0-or-later with an exception that permits distributing
apps built with it under any licence.

**proxy_tools** 0.1.0 ships no licence file; its metadata says MIT, by Jonathan Tushman. The text in
`licenses/extra/proxy_tools.txt` is the standard MIT text with that name (the year is not known).

The full licence texts are in the `licenses/` folder of the bundled app.
