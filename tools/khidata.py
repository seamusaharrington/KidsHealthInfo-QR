"""Read and write the finder's data files. Shared by build.py and check_rch.py."""
import json, re, pathlib, unicodedata
from urllib.parse import unquote

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
TOOLS = ROOT / "tools"
HOST = "https://www.rch.org.au"


def read_lines(path):
    return [l.rstrip("\n") for l in path.read_text(encoding="utf-8").splitlines()]


def to_path(url_or_path):
    """Any RCH link -> decoded site path, e.g. /kidsinfo/fact_sheets/Croup/"""
    u = unicodedata.normalize("NFC", unquote(url_or_path.strip()))
    u = re.sub(r"^https?://(www|webedit)\.rch\.org\.au", "", u, flags=re.I)
    u = re.sub(r"[?#].*$", "", u)
    if not u.startswith("/"):
        u = "/kidsinfo/fact_sheets/" + u
    if not u.lower().endswith(".pdf") and not u.endswith("/"):
        u += "/"
    return u


def path_key(p):
    """Comparison key: RCH paths are case-insensitive and inconsistent with dashes."""
    return to_path(p).lower().replace("–", "-").replace("—", "-")


def load_sheets():
    """Returns (sheets dict by title, list of (alias, target)), (keyword, target))."""
    sheets, aliases, keywords = {}, [], []
    for line in read_lines(DATA / "sheets.txt"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("~"):
            k, target = line[1:].split(">", 1)
            keywords.append((k.strip(), target.strip()))
        elif "|" in line:
            t, p = line.split("|", 1)
            sheets[t.strip()] = {"t": t.strip(), "p": to_path(p), "a": [], "k": ""}
        elif ">" in line:
            a, target = line.split(">", 1)
            aliases.append((a.strip(), target.strip()))
    return sheets, aliases, keywords


def load_languages():
    langs = []
    for line in read_lines(TOOLS / "languages.txt"):
        if not line.strip() or line.startswith("#"):
            continue
        c, en, nat, idx, folder, pdf = (line.split("|") + [""] * 6)[:6]
        langs.append({"c": c, "en": en, "nat": nat, "idx": idx, "folder": folder,
                      "pdf": [x for x in pdf.split(",") if x]})
    return langs


def load_translations():
    rows = []
    for line in read_lines(DATA / "translations.txt"):
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("|", 3)
        rows.append({"lang": parts[0], "title": parts[1], "url": parts[2],
                     "note": parts[3] if len(parts) > 3 else None})
    return rows


def load_translation_titles():
    m = {}
    for line in read_lines(DATA / "translation_titles.txt"):
        if not line.strip() or line.startswith("#"):
            continue
        a, b = line.split("|", 1)
        m[loose(a)] = b.strip()
    return m


def loose(s):
    s = unquote(s).lower().replace("&", " ")
    s = re.sub(r"[–—\-:_(),.'’/]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def load_broken():
    f = DATA / "broken.txt"
    if not f.exists():
        return set()
    return {path_key(l.split("|")[0]) for l in read_lines(f) if l.strip() and not l.startswith("#")}


def load_emergency(data):
    """[{g: heading, ids: [sheet id]}], skipping titles that aren't in the app; also returns the misses."""
    by_title = {}
    for s in data:
        by_title[s["t"]] = s.get("id") or s["p"]
        for a in s["a"]:
            by_title.setdefault(a, s.get("id") or s["p"])
    groups, missing = [], []
    f = DATA / "emergency.txt"
    if not f.exists():
        return groups, missing
    for line in read_lines(f):
        line = line.strip()
        if not line or (line.startswith("#") and not line.startswith("##")):
            continue
        if line.startswith("##"):
            groups.append({"g": line.lstrip("#").strip(), "ids": []})
        elif line in by_title and groups:
            if by_title[line] not in groups[-1]["ids"]:
                groups[-1]["ids"].append(by_title[line])
        else:
            missing.append(line)
    return [g for g in groups if g["ids"]], missing


def load_meta():
    return json.loads((DATA / "meta.json").read_text(encoding="utf-8"))


def save_meta(meta):
    (DATA / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def resolve():
    """Everything the page needs: [{t,p,a,k,tr,trn,id?}] sorted by title."""
    sheets, aliases, keywords = load_sheets()
    meta = load_meta()
    for extra in meta.get("translated_only", []):
        sheets[extra["t"]] = {"t": extra["t"], "p": None, "a": [], "k": extra.get("k", ""), "id": extra["id"]}

    # titles that share a link collapse into one entry
    bypath = {}
    for t, s in list(sheets.items()):
        if s["p"] and path_key(s["p"]) in bypath:
            bypath[path_key(s["p"])]["a"].append(t)
            del sheets[t]
        elif s["p"]:
            bypath[path_key(s["p"])] = s

    def find(target):
        return sheets.get(target) or next((x for x in sheets.values() if target in x["a"]), None)

    broken = load_broken()
    hidden = []
    for s in sheets.values():
        if s["p"] and path_key(s["p"]) in broken:
            hidden.append(s["t"]); s["p"] = None
    problems = []
    for a, target in aliases:
        s = find(target)
        if not s:
            problems.append(f"alias '{a}' points to unknown sheet '{target}'"); continue
        if a not in s["a"] and a != s["t"]:
            s["a"].append(a)
    for k, target in keywords:
        s = find(target)
        if not s:
            problems.append(f"keyword '{k}' points to unknown sheet '{target}'"); continue
        s["k"] = (s["k"] + " " + k).strip()
    for r in load_translations():
        s = find(r["title"])
        if not s:
            problems.append(f"translation {r['lang']} points to unknown sheet '{r['title']}'"); continue
        p = to_path(r["url"])
        if path_key(p) in broken:
            continue
        tr = s.setdefault("tr", {})
        if r["lang"] in tr and not tr[r["lang"]].lower().endswith(".pdf"):
            continue  # keep the web page when RCH also has a PDF
        tr[r["lang"]] = p
        if r["note"]:
            s.setdefault("trn", {})[r["lang"]] = r["note"]
    # a sheet with no working English link and no working translation is left out until it works again
    out = [s for s in sheets.values() if s["p"] or s.get("tr")]
    return sorted(out, key=lambda s: s["t"].lower()), problems
