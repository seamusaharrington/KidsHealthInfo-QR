# Kids Health Info QR Finder

Bedside QR codes for the Royal Children's Hospital Melbourne [Kids Health Info](https://www.rch.org.au/kidsinfo/fact_sheets/) fact sheets, in English and translation. A clinician finds a sheet, shows the code, and the carer scans it with their phone camera.

All fact sheet content and links belong to RCH. This app only links to them.

## Monthly update

A GitHub Action (`.github/workflows/monthly-rch-check.yml`) runs on the 1st of each month. It:

1. reads RCH's A–Z fact sheet index and every translated-language page
2. adds new fact sheets, new "see >>" cross-references and new translations
3. checks every link, and removes a sheet or translation only if RCH no longer lists it **and** its link is broken
4. rebuilds `index.html`, bumps the version in `sw.js` so installed phones refresh, and publishes straight to the site

What changed each month is recorded in [`data/CHANGELOG.md`](data/CHANGELOG.md). If RCH's page can't be read or looks very different, the run stops without changing anything and GitHub emails you that the workflow failed.

To run it now: **Actions → Monthly RCH check → Run workflow**.

## Editing by hand

| File | What it holds |
| --- | --- |
| `data/sheets.txt` | English sheets (`Title\|link`), RCH cross-references (`Alias>Title`) and ED search terms (`~words>Title`) |
| `data/translations.txt` | Translated versions: `language code\|English title\|link\|optional note` |
| `data/translation_titles.txt` | How RCH names translated sheets → the English title, used to match new translations |
| `data/emergency.txt` | The Emergency tab: `## Group` headings, then sheet titles in order |
| `data/meta.json` | Date of last check, and sheets that exist only in translation |
| `tools/languages.txt` | The 16 languages and Easy Read guides |

After editing, run `python tools/build.py` (or let the next monthly run do it). The build stops and lists the problem if a line points at a sheet title that doesn't exist.

## Credits

QR encoder: QRCode for JavaScript by Kazuhiko Arase (MIT licence), in `tools/qrcode.js`. "QR Code" is a registered trademark of DENSO WAVE INCORPORATED.
