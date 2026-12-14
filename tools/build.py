"""Rebuild index.html from the data files, and bump the version in sw.js when the page changes.

Run from the repo root:  python tools/build.py
"""
import hashlib, json, re, sys, datetime
from khidata import ROOT, TOOLS, resolve, load_languages, load_meta, load_emergency

data, problems = resolve()
if problems:
    print("Data problems:\n  " + "\n  ".join(problems), file=sys.stderr)
    sys.exit(1)

meta = load_meta()
emergency, em_missing = load_emergency(data)
if em_missing:
    print("Emergency tab: skipped (not in the app right now): " + "; ".join(em_missing))
langs = [{"c": l["c"], "en": l["en"], "nat": l["nat"],
          "p": f"/kidsinfo/translated-fact-sheets/{l['idx']}/"} for l in load_languages()]
checked = datetime.date.fromisoformat(meta["checked"]).strftime("%-d %b %Y")

html = (TOOLS / "template.html").read_text(encoding="utf-8")
html = html.replace("__QRLIB__", (TOOLS / "qrcode.js").read_text(encoding="utf-8"))
html = html.replace("__DATA__", json.dumps(data, ensure_ascii=False, separators=(",", ":")))
html = html.replace("__EMERG__", json.dumps(emergency, ensure_ascii=False, separators=(",", ":")))
html = html.replace("__LANGS__", json.dumps(langs, ensure_ascii=False, separators=(",", ":")))
html = html.replace("Fact sheet list captured __CAPTURED__", "Fact sheet list checked against RCH __CAPTURED__")
html = html.replace("__CAPTURED__", checked).replace("__COUNT__", str(len(data)))

# installable web app: manifest, icons and offline support
head = """<link rel="manifest" href="manifest.webmanifest">
<link rel="icon" type="image/png" sizes="32x32" href="icons/favicon-32.png">
<link rel="apple-touch-icon" href="icons/apple-touch-icon.png">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="KHI QR">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">"""
html = html.replace('<meta name="theme-color" content="#0b5d6b">', '<meta name="theme-color" content="#0b5d6b">\n' + head, 1)
html = html.replace("</body>", """<script>
if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "localhost")) {
  window.addEventListener("load", function(){ navigator.serviceWorker.register("sw.js").catch(function(){}); });
}
</script>
</body>""", 1)

out = ROOT / "index.html"
old = out.read_text(encoding="utf-8") if out.exists() else ""
if html != old:
    out.write_text(html, encoding="utf-8")
    # new cache version so installed copies pick up the change
    sw = ROOT / "sw.js"
    ver = "khiqr-" + hashlib.sha256(html.encode()).hexdigest()[:10]
    sw.write_text(re.sub(r'const VERSION = "[^"]*";', f'const VERSION = "{ver}";', sw.read_text(encoding="utf-8")), encoding="utf-8")
    print(f"index.html rebuilt: {len(data)} sheets, {sum(len(s.get('tr', {})) for s in data)} translations, sw.js version {ver}")
else:
    print("index.html unchanged")
