"""Monthly check against RCH Kids Health Info.

Reads the live A–Z index and every translated-language page, then updates the data files:
  * new fact sheets and new "see >>" cross-references are added
  * new translations are matched to their English sheet (or added as translated-only sheets)
  * a sheet or translation is removed only if RCH no longer lists it AND its link is broken
  * a changelog entry and a short report are written

Safety: if the RCH page can't be read, or yields far fewer sheets than the app already has,
the script stops with an error and changes nothing.

Run from the repo root:  python tools/check_rch.py            (live)
                         python tools/check_rch.py --fixtures DIR   (test with saved pages)
"""
import argparse, datetime, json, re, sys, time, urllib.request, urllib.error
from html.parser import HTMLParser
from urllib.parse import urljoin, quote, unquote
from khidata import (DATA, ROOT, HOST, read_lines, to_path, path_key, loose, load_sheets,
                     load_languages, load_translations, load_translation_titles, load_meta, save_meta)

INDEX = HOST + "/kidsinfo/fact_sheets/"
TR_INDEX = HOST + "/kidsinfo/translated-fact-sheets/"
UA = "KHI-QR-Finder monthly link check (GitHub Actions; contact via repository)"
TODAY = datetime.date.today().isoformat()


# ---------- fetching ----------
class Fetcher:
    def __init__(self, fixtures=None):
        self.fixtures = fixtures

    def page(self, url):
        if self.fixtures:
            name = re.sub(r"[^A-Za-z0-9]+", "_", unquote(url.replace(HOST, "")).strip("/")) or "root"
            f = self.fixtures / (name + ".html")
            if not f.exists():
                raise RuntimeError(f"no fixture {f.name}")
            return f.read_text(encoding="utf-8")
        last = None
        for attempt in range(3):
            try:
                req = urllib.request.Request(quote(url, safe=":/?=&%#"), headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return r.read().decode("utf-8", "replace")
            except Exception as e:
                last = e; time.sleep(3 * (attempt + 1))
        raise RuntimeError(f"could not read {url}: {last}")

    def status(self, url, confirm=True):
        """HTTP status, or None if the server couldn't be reached (never treated as broken).
        A failure is only reported if it repeats after a pause, using a full GET request."""
        st = self._status(url)
        if confirm and st and st >= 400 and not self.fixtures:
            time.sleep(20)
            st2 = self._status(url, methods=("GET",))
            st = st2 if (st2 and st2 >= 400) else (st2 or None)
        return st

    def _status(self, url, methods=("HEAD", "GET")):
        if self.fixtures:
            dead = (self.fixtures / "dead_links.txt")
            dead = set(read_lines(dead)) if dead.exists() else set()
            return 404 if to_path(url) in {to_path(d) for d in dead} else 200
        target = quote(url, safe=":/?=&%#")
        for method in methods:
            try:
                req = urllib.request.Request(target, method=method, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                if method == "HEAD" and e.code in (403, 405, 501):
                    continue  # some servers refuse HEAD; try GET
                return e.code
            except Exception:
                if method == "GET":
                    return None
        return None


class Links(HTMLParser):
    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base, self.links, self._href, self._text = base, [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href and not href.startswith(("mailto:", "tel:", "javascript:", "#")):
                self._href, self._text = urljoin(self.base, href), []

    def handle_data(self, d):
        if self._href is not None:
            self._text.append(d)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            text = re.sub(r"\s+", " ", "".join(self._text)).strip()
            if re.match(r"https?://(www|webedit)\.rch\.org\.au/", self._href, re.I):
                self.links.append((to_path(self._href), text))
            self._href = None


def links_of(html, base):
    p = Links(base); p.feed(html); return p.links


# ---------- helpers ----------
SEE = re.compile(r"^(.*?)\s*\(\s*see\s*>+\s*(.*?)\)\s*$", re.I)
SHEET_PATH = re.compile(r"^/(kidsinfo/fact_sheets|plastic/parent_information)/[^/]+/$", re.I)
OTHER_KIDSINFO = re.compile(r"^/kidsinfo/[^/]+/$", re.I)


def english_from_translation(path, text, lang_folders, pdf_prefixes):
    """Best guesses at the English title of a translated sheet, most specific first."""
    guesses = []
    if text and re.search(r"[A-Za-z]{3}", text):
        guesses.append(re.split(r"\s+[–—-]\s+(?=[^\x00-\x7f])", text)[0])
        guesses.append(re.sub(r"\(.*?\)", "", text))
    seg = path.rstrip("/").split("/")[-1]
    if seg.lower().endswith(".pdf"):
        stem = seg[:-4]
        stem = re.sub(r"^AI\d+_RCH[-_]", "", stem, flags=re.I)
        stem = re.sub(r"[-_]web$", "", stem, flags=re.I)
        for pre in sorted(pdf_prefixes, key=len, reverse=True):
            if stem.lower().startswith(pre + "-"):
                stem = stem[len(pre) + 1:]; break
        guesses.append(stem.replace("-", " ").replace("_", " "))
    else:
        guesses.append(seg.split("_(")[0].replace("_", " "))
    out = []
    for g in guesses:
        g = re.sub(r"\s+", " ", g).strip(" -–")
        if g and g not in out:
            out.append(g)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixtures")
    ap.add_argument("--no-linkcheck", action="store_true")
    args = ap.parse_args()
    import pathlib
    fx = Fetcher(pathlib.Path(args.fixtures) if args.fixtures else None)

    sheets, aliases, keywords = load_sheets()
    meta = load_meta()
    translations = load_translations()
    titles_map = load_translation_titles()
    langs = load_languages()
    def works(url):
        if args.no_linkcheck:
            return True
        st = fx.status(url)
        if not st or st >= 400:
            log["skipped_new"].append(f"{unquote(url)} (HTTP {st or 'no response'})")
            return False
        return True

    log = {"skipped_new": [], "added_sheets": [], "added_aliases": [], "added_translations": [], "new_translated_only": [],
           "removed_sheets": [], "removed_translations": [], "broken_kept": [], "unreadable": []}

    # ---- read RCH ----
    index_html = fx.page(INDEX)
    tr_index_html = fx.page(TR_INDEX)
    chrome = {path_key(p) for p, _ in links_of(tr_index_html, TR_INDEX)}   # site menus, footers etc.

    by_key = {path_key(s["p"]): s for s in sheets.values()}
    known_titles = {loose(t) for t in sheets} | {loose(a) for a, _ in aliases}
    listed = {}          # key -> (path, title) primary entries on the RCH page
    see_refs = []        # (alias, target title, path)
    for p, text in links_of(index_html, INDEX):
        k = path_key(p)
        if not text or k == path_key(INDEX):
            continue
        if not SHEET_PATH.match(p):
            if not (OTHER_KIDSINFO.match(p) and k not in chrome and "translated" not in k):
                continue
        m = SEE.match(text)
        if m:
            if m.group(1).strip():
                see_refs.append((m.group(1).strip(), m.group(2).strip(), p))
        else:
            listed.setdefault(k, (p, text))

    if len(listed) < 0.8 * len(by_key):
        sys.exit(f"STOP: RCH index gave {len(listed)} sheets but the app has {len(by_key)}. "
                 "The page layout may have changed or the site blocked the check. Nothing was changed.")

    # ---- new sheets ----
    new_sheet_lines, new_alias_lines = [], []
    for k, (p, title) in sorted(listed.items(), key=lambda x: x[1][1].lower()):
        if k in by_key:
            s = by_key[k]
            if loose(title) not in known_titles and loose(title) != loose(s["t"]):
                new_alias_lines.append(f"{title}>{s['t']}"); known_titles.add(loose(title))
                log["added_aliases"].append(f"{title} → {s['t']} (RCH renamed or relisted it)")
            continue
        if not works(HOST + p):
            continue
        if title in sheets:   # same title, new link: keep both visible but distinct
            title = f"{title} ({p.rstrip('/').split('/')[-1]})"
        rel = p[len("/kidsinfo/fact_sheets/"):] if p.lower().startswith("/kidsinfo/fact_sheets/") else p
        new_sheet_lines.append(f"{title}|{rel}")
        sheets[title] = {"t": title, "p": p}; by_key[k] = sheets[title]; known_titles.add(loose(title))
        log["added_sheets"].append(f"{title} — {HOST}{p}")

    for alias, target_title, p in see_refs:
        s = by_key.get(path_key(p))
        if not s or loose(alias) in known_titles:
            continue
        new_alias_lines.append(f"{alias}>{s['t']}"); known_titles.add(loose(alias))
        log["added_aliases"].append(f"{alias} → {s['t']}")

    # ---- translations ----
    tr_keys = {(r["lang"], path_key(r["url"])) for r in translations}
    match_titles = {loose(t): t for t in sheets}
    match_titles.update({loose(a): t for a, t in aliases if t in sheets})
    match_titles.update({k: v for k, v in titles_map.items()})
    tonly = {loose(x["t"]): x for x in meta.get("translated_only", [])}
    for t in tonly.values():
        match_titles[loose(t["t"])] = t["t"]
    index_keys = {path_key(f"/kidsinfo/translated-fact-sheets/{l['idx']}/") for l in langs}
    lang_names = [loose(l["en"]) for l in langs] + [loose(l["folder"]) for l in langs]
    all_pdf_prefixes = [p for l in langs for p in l["pdf"]]
    main_keys = {path_key(p) for p, _ in links_of(index_html, INDEX)}
    listed_tr = set()
    new_tr_lines = []
    for l in langs:
        url = f"{TR_INDEX}{l['idx']}/"
        try:
            html = fx.page(url)
        except RuntimeError as e:
            log["unreadable"].append(f"{l['en']}: {e}"); continue
        for p, text in links_of(html, url):
            k = path_key(p)
            # a translated sheet sits one level below a language folder: /kidsinfo/translated-fact-sheets/<Language>/<Sheet>/
            is_tr = k.startswith("/kidsinfo/translated-fact-sheets/") and k not in index_keys and k.count("/") >= 5
            is_pdf = k.endswith(".pdf") and k.startswith("/uploadedfiles/")
            if not (is_tr or is_pdf) or (k in chrome and k in main_keys):
                continue
            listed_tr.add((l["c"], k))
            if (l["c"], k) in tr_keys:
                continue
            if not works(HOST + p):
                tr_keys.add((l["c"], k)); continue
            title = None
            for g in english_from_translation(p, text, [l["folder"]], all_pdf_prefixes + l["pdf"]):
                lg = loose(g)
                for n in lang_names:
                    lg = re.sub(rf"\b{re.escape(n)}\b", "", lg).strip()
                if lg in match_titles:
                    title = match_titles[lg]; break
            if not title:
                guess = english_from_translation(p, text, [l["folder"]], all_pdf_prefixes + l["pdf"])[-1]
                guess = re.sub(r"\s+", " ", guess).strip().capitalize()
                if len(guess) < 3:
                    continue
                title = guess
                if loose(title) not in tonly:
                    entry = {"t": title, "id": "tr:" + re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-"), "k": ""}
                    meta.setdefault("translated_only", []).append(entry); tonly[loose(title)] = entry
                    match_titles[loose(title)] = title
                    log["new_translated_only"].append(title)
            new_tr_lines.append(f"{l['c']}|{title}|{HOST}{p}")
            tr_keys.add((l["c"], k))
            log["added_translations"].append(f"{l['en']}: {title}")

    # ---- link check and removals ----
    remove_sheet_titles, remove_tr = set(), set()
    broken_now = []
    if not args.no_linkcheck:
        for s in list(sheets.values()):
            if not s.get("p"):
                continue
            st = fx.status(HOST + s["p"])
            if st and st >= 400:
                if path_key(s["p"]) not in listed:
                    remove_sheet_titles.add(s["t"]); log["removed_sheets"].append(f"{s['t']} (HTTP {st}, no longer listed)")
                else:
                    log["broken_kept"].append(f"{s['t']} (HTTP {st}, still listed by RCH)")
                    broken_now.append(f"{HOST}{s['p']}|{s['t']}|HTTP {st}")
            time.sleep(0 if args.fixtures else 0.2)
        for r in translations:
            st = fx.status(r["url"])
            if st and st >= 400:
                if (r["lang"], path_key(r["url"])) not in listed_tr and not any(u.startswith(r["lang"] + ":") for u in log["unreadable"]):
                    remove_tr.add((r["lang"], path_key(r["url"])))
                    log["removed_translations"].append(f"{r['lang']}: {r['title']} (HTTP {st})")
                else:
                    log["broken_kept"].append(f"{r['lang']}: {r['title']} (HTTP {st})")
                    broken_now.append(f"{r['url']}|{r['lang']}: {r['title']}|HTTP {st}")
            time.sleep(0 if args.fixtures else 0.2)

    # ---- write data ----
    lines = read_lines(DATA / "sheets.txt")
    if remove_sheet_titles:
        def keep(l):
            s = l.strip()
            if not s or s.startswith("#"):
                return True
            if s.startswith("~") or (">" in s and "|" not in s):
                return s.split(">", 1)[1].strip() not in remove_sheet_titles
            return s.split("|", 1)[0].strip() not in remove_sheet_titles
        lines = [l for l in lines if keep(l)]
    if new_sheet_lines or new_alias_lines:
        lines += ["", f"# Added by monthly check {TODAY}"] + new_sheet_lines + new_alias_lines
    (DATA / "sheets.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    tl = read_lines(DATA / "translations.txt")
    def keep_tr(l):
        if not l.strip() or l.startswith("#"):
            return True
        p = l.split("|", 3)
        return (p[0], path_key(p[2])) not in remove_tr and p[1] not in remove_sheet_titles
    tl = [l for l in tl if keep_tr(l)]
    if new_tr_lines:
        tl += [f"# Added by monthly check {TODAY}"] + new_tr_lines
    (DATA / "translations.txt").write_text("\n".join(tl) + "\n", encoding="utf-8")

    if not args.no_linkcheck:
        (DATA / "broken.txt").write_text(
            "# Links that were broken at the last monthly check. The app hides them; the next check re-tests them.\n"
            + "\n".join(broken_now) + ("\n" if broken_now else ""), encoding="utf-8")
    meta["checked"] = TODAY
    save_meta(meta)

    # ---- report ----
    sections = [("New fact sheets", "added_sheets"), ("New cross-references and search names", "added_aliases"),
                ("New translations", "added_translations"), ("New translated-only sheets", "new_translated_only"),
                ("Removed (no longer listed by RCH and link broken)", "removed_sheets"),
                ("Removed translations", "removed_translations"),
                ("Broken links hidden from the app until they work again (RCH still lists them)", "broken_kept"),
                ("New links not added because they don't work yet", "skipped_new"),
                ("Pages that couldn't be read this time", "unreadable")]
    body = [f"## {TODAY}"]
    changed = False
    for head, key in sections:
        if log[key]:
            changed = True
            body.append(f"\n**{head}** ({len(log[key])})\n" + "\n".join(f"- {x}" for x in log[key]))
    if not changed:
        body.append("\nNo changes. All links checked." if not args.no_linkcheck else "\nNo changes.")
    report = "\n".join(body) + "\n"
    (ROOT / "check-report.md").write_text(report, encoding="utf-8")
    cl = DATA / "CHANGELOG.md"
    old = cl.read_text(encoding="utf-8") if cl.exists() else "# Monthly RCH check log\n"
    head, _, rest = old.partition("\n")
    cl.write_text(head + "\n\n" + report + rest, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
