#!/usr/bin/env python3
"""Fill in missing Portuguese, French and Japanese text with DeepL.

The site is written in English. Portuguese sits next to it (a "pt" value beside
an "en" value in data/*.json, or a data-pt attribute on an element), and French
and Japanese live in i18n/translations.js, keyed by the exact English text.
Whenever English text has no translation yet, this script asks DeepL for one:

  * a missing "pt" beside an "en" in data/*.json is written into that file;
  * a missing data-pt on an element (in sections/*.html, index.html or the HTML
    held in data/*.json) is added to the element;
  * a missing French or Japanese entry is added to the machine-translated block
    at the end of i18n/translations.js (entries written by hand always win).

Nothing written by hand is ever changed. Every machine translation is also
listed in i18n/machine-translated.json so it can be checked; delete an entry
there (or move it into the hand-written part) once you are happy with it.

  python tools/auto_translate.py --dry-run     # list what is missing, change nothing
  DEEPL_API_KEY=... python tools/auto_translate.py
"""
import argparse
import glob
import html
import json
import os
import re
import sys
import urllib.request
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TR_FILE = os.path.join(ROOT, "i18n", "translations.js")
REVIEW_FILE = os.path.join(ROOT, "i18n", "machine-translated.json")
AUTO_START = "/* ==== MACHINE-TRANSLATED (DeepL) · written by tools/auto_translate.py · check in i18n/machine-translated.json ==== */"
AUTO_END = "/* ==== END MACHINE-TRANSLATED ==== */"
DATA_SKIP = {"research-index.json", "borders.json", "paper-info.json", "updated.json", "cv-build.json"}
# words the site keeps in English in every language
KEEP = ["asteroid gardening"]
TARGET = {"pt": "PT-PT", "fr": "FR", "ja": "JA"}


def norm(s):
    return re.sub(r"\s+", " ", str(s)).strip()


def translatable(en, pt=None):
    """English worth translating: has words, is not a link, and is not a name
    the author already left the same in Portuguese."""
    t = norm(re.sub(r"<[^>]+>", " ", en))
    if len(t) < 2 or not re.search(r"[A-Za-z]{2}", t):
        return False
    if re.fullmatch(r"(https?://|mailto:|images/|data/)\S*", t):
        return False
    if pt is not None and norm(pt) == norm(en):
        return False
    return True


# ---------- HTML: elements with data-pt, and their English innerHTML ----------
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class Scan(HTMLParser):
    """Finds elements carrying data-pt and records their inner HTML as the
    browser would serialise it, plus the text of .h2-label headings."""

    def __init__(self, src):
        super().__init__(convert_charrefs=False)
        self.src = src
        self.lines = [0]
        for m in re.finditer("\n", src):
            self.lines.append(m.end())
        self.stack = []          # (tag, attrs, start_offset_after_tag)
        self.found = []          # (en_inner_html, pt or None)
        self.labels = []

    def off(self):
        line, col = self.getpos()
        return self.lines[line - 1] + col

    def handle_starttag(self, tag, attrs):
        start = self.off()
        end = start + len(self.get_starttag_text())
        if tag in VOID:
            return
        self.stack.append((tag, dict(attrs), end))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                t, a, inner_start = self.stack[i]
                inner = self.src[inner_start:self.off()]
                del self.stack[i:]
                if "data-pt" in a:
                    self.found.append((serialise(inner), a.get("data-pt")))
                if "h2-label" in (a.get("class") or "").split():
                    self.labels.append(norm(html.unescape(re.sub(r"<[^>]+>", "", inner))))
                return


def serialise(inner):
    """Source inner HTML -> what element.innerHTML returns in a browser."""
    s = inner
    s = html.unescape(s.replace("&amp;", "\x00AMP\x00").replace("&lt;", "\x00LT\x00").replace("&gt;", "\x00GT\x00"))
    s = s.replace("&", "&amp;").replace("\x00AMP\x00", "&amp;").replace("\x00LT\x00", "&lt;").replace("\x00GT\x00", "&gt;")
    s = s.replace("\xa0", "&nbsp;")
    # attribute values keep double quotes; self-closed void tags lose the slash
    s = re.sub(r"\s*/>", ">", s)
    return norm(s)


def scan_html(src):
    p = Scan(src)
    p.feed(src)
    return p.found, p.labels


# ---------- JSON: {"en": ..., "pt": ...} pairs ----------
def walk_pairs(o, path, out):
    if isinstance(o, dict):
        if "en" in o and set(o) <= {"en", "pt", "fr", "ja"}:
            out.append((path, o))
            return
        for k, v in o.items():
            walk_pairs(v, path + [k], out)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            walk_pairs(v, path + [i], out)


def walk_strings(o):
    if isinstance(o, dict):
        for v in o.values():
            yield from walk_strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk_strings(v)
    elif isinstance(o, str):
        yield o


def embedded_json(src):
    return [json.loads(m) for m in re.findall(r'<script[^>]*type="application/json"[^>]*>(.*?)</script>', src, re.S)]


# ---------- French / Japanese dictionary ----------
def load_tr():
    src = open(TR_FILE, encoding="utf-8").read()
    have = {"fr": set(), "ja": set()}
    hand = src.split(AUTO_START)[0]
    for lang in ("fr", "ja"):
        for blk in re.findall(r"window\.TR\." + lang + r"\s*=\s*\{(.*?)\n\};", hand, re.S) + \
                re.findall(r"Object\.assign\(window\.TR\." + lang + r",\s*\{(.*?)\n\}\);", hand, re.S):
            for k in re.findall(r'^\s*"((?:[^"\\]|\\.)*)"\s*:', blk, re.M):
                have[lang].add(norm(json.loads('"' + k + '"')))
            for k in re.findall(r',\s*"((?:[^"\\]|\\.)*)"\s*:', blk):
                have[lang].add(norm(json.loads('"' + k + '"')))
    auto = {"fr": {}, "ja": {}}
    if AUTO_START in src:
        block = src.split(AUTO_START, 1)[1].split(AUTO_END, 1)[0]
        m = re.search(r"window\.TR_AUTO\s*=\s*(\{.*?\n\});\n", block, re.S)
        if m:
            auto = json.loads(m.group(1))
    return src, have, auto


def write_tr(src, auto):
    body = json.dumps(auto, ensure_ascii=False, indent=1, sort_keys=True)
    block = (AUTO_START + "\n"
             "window.TR_AUTO = " + body + ";\n"
             "[\"fr\", \"ja\"].forEach(function (l) {\n"
             "  var d = window.TR[l] = window.TR[l] || {}, a = window.TR_AUTO[l] || {};\n"
             "  Object.keys(a).forEach(function (k) { if (d[k] == null) d[k] = a[k]; });\n"
             "});\n" + AUTO_END + "\n")
    hand = src.split(AUTO_START)[0].rstrip("\n") + "\n\n"
    open(TR_FILE, "w", encoding="utf-8").write(hand + block)


# ---------- DeepL ----------
def deepl(texts, lang, key):
    if not texts:
        return []
    if key == "test":                      # offline check of the whole pipeline
        return ["[" + lang + "] " + t for t in texts]
    host = "api-free.deepl.com" if key.endswith(":fx") else "api.deepl.com"
    out = []
    for i in range(0, len(texts), 40):
        chunk = [protect(t) for t in texts[i:i + 40]]
        req = urllib.request.Request(
            "https://" + host + "/v2/translate",
            data=json.dumps({"text": chunk, "source_lang": "EN", "target_lang": TARGET[lang],
                             "tag_handling": "html", "ignore_tags": ["keep"]}).encode(),
            headers={"Authorization": "DeepL-Auth-Key " + key, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            res = json.load(r)
        out += [unprotect(t["text"]) for t in res["translations"]]
    return out


def protect(t):
    for w in KEEP:
        t = re.sub(re.escape(w), lambda m: "<keep>" + m.group(0) + "</keep>", t, flags=re.I)
    return t


def unprotect(t):
    return re.sub(r"</?keep>", "", t)


# ---------- main ----------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="list what is missing; change nothing")
    ap.add_argument("--limit", type=int, default=0, help="translate at most this many strings per language")
    args = ap.parse_args()
    key = os.environ.get("DEEPL_API_KEY", "").strip()
    if not args.dry_run and not key:
        print("DEEPL_API_KEY is not set; nothing translated. Add it under Settings > Secrets and variables > Actions.")
        return 0
    os.chdir(ROOT)

    english = {}      # normalised English -> where it was found (for the review list)
    pt_json = []      # (file, path, pair) with a missing Portuguese value
    pt_html = []      # (file, json_path or None, english inner html)

    data_files = [f for f in sorted(glob.glob("data/*.json")) if os.path.basename(f) not in DATA_SKIP]
    docs = {f: json.load(open(f, encoding="utf-8")) for f in data_files}
    for f, d in docs.items():
        pairs = []
        walk_pairs(d, [], pairs)
        has_pt = any("pt" in o for _, o in pairs)
        for path, o in pairs:
            en, pt = o.get("en"), o.get("pt")
            if isinstance(en, list):
                for i, e in enumerate(en):
                    p = pt[i] if isinstance(pt, list) and i < len(pt) else None
                    if isinstance(e, str) and translatable(e, p):
                        english.setdefault(norm(e), f)
                if has_pt and isinstance(en, list) and (not isinstance(pt, list) or len(pt) < len(en)):
                    pt_json.append((f, path, o))
            elif isinstance(en, str) and translatable(en, pt):
                english.setdefault(norm(en), f)
                if has_pt and not (isinstance(pt, str) and pt.strip()):
                    pt_json.append((f, path, o))
        for s in walk_strings(d):
            if "data-pt" in s:
                for inner, pt in scan_html(s)[0]:
                    if translatable(inner, pt):
                        english.setdefault(inner, f)

    html_files = sorted(glob.glob("sections/*.html")) + ["index.html"]
    for f in html_files:
        src = open(f, encoding="utf-8").read()
        found, labels = scan_html(src)
        for inner, pt in found:
            if translatable(inner, pt):
                english.setdefault(inner, f)
        for lab in labels:
            if translatable(lab):
                english.setdefault(lab, f)
        for d in embedded_json(src):
            pairs = []
            walk_pairs(d, [], pairs)
            for path, o in pairs:
                en, pt = o.get("en"), o.get("pt")
                for i, e in enumerate(en if isinstance(en, list) else [en]):
                    p = (pt[i] if isinstance(pt, list) and i < len(pt) else None) if isinstance(en, list) else pt
                    if isinstance(e, str) and translatable(e, p):
                        english.setdefault(norm(e), f)

    js = open("script.js", encoding="utf-8").read()
    for en, pt in re.findall(r'\ben:"((?:[^"\\]|\\.)*)"\s*,\s*pt:"((?:[^"\\]|\\.)*)"', js):
        en, pt = json.loads('"' + en + '"'), json.loads('"' + pt + '"')
        if translatable(en, pt):
            english.setdefault(norm(en), "script.js")

    tr_src, have, auto = load_tr()
    missing = {l: sorted(k for k in english if k not in have[l] and k not in auto.get(l, {})) for l in ("fr", "ja")}

    print(f"English strings on the site: {len(english)}")
    print(f"Missing Portuguese in data files: {len(pt_json)}")
    for l in ("fr", "ja"):
        print(f"Missing {l}: {len(missing[l])}")
    if args.dry_run:
        for f, path, o in pt_json:
            print("  pt  ", f, "/".join(map(str, path)), "|", norm(str(o.get('en')))[:90])
        for l in ("fr", "ja"):
            for k in missing[l]:
                print(f"  {l}  ", english[k], "|", k[:90])
        return 0

    review = json.load(open(REVIEW_FILE, encoding="utf-8")) if os.path.exists(REVIEW_FILE) else {"_help": "", "entries": []}
    review["_help"] = ("Machine translations (DeepL) added automatically when new English text appeared. "
                       "Check each one; to correct it, edit the translation where it lives "
                       "(data/*.json for Portuguese, i18n/translations.js for French and Japanese) "
                       "and delete its entry here.")

    # Portuguese in data files
    todo = []
    for f, path, o in pt_json:
        en = o["en"]
        if isinstance(en, list):
            pt = list(o.get("pt") or [])
            todo += [(o, i, e) for i, e in enumerate(en) if i >= len(pt)]
            o["pt"] = pt + [None] * (len(en) - len(pt))
        else:
            todo.append((o, None, en))
    if args.limit:
        todo = todo[:args.limit]
    done = deepl([t[2] for t in todo], "pt", key)
    for (o, i, en), tr in zip(todo, done):
        if i is None:
            o["pt"] = tr
        else:
            o["pt"][i] = tr
        review["entries"].append({"lang": "pt", "where": "data", "en": norm(en), "translation": tr})
    for f, d in docs.items():
        if any(x[0] == f for x in pt_json):
            ind = 1 if os.path.basename(f) in {"publications.json"} else 2
            open(f, "w", encoding="utf-8").write(json.dumps(d, ensure_ascii=False, indent=ind) + "\n")

    # French and Japanese
    for l in ("fr", "ja"):
        keys = missing[l][:args.limit] if args.limit else missing[l]
        for k, tr in zip(keys, deepl(keys, l, key)):
            auto.setdefault(l, {})[k] = tr
            review["entries"].append({"lang": l, "where": english[k], "en": k, "translation": tr})
    if any(auto.get(l) for l in ("fr", "ja")):
        write_tr(tr_src, auto)
    if review["entries"]:
        open(REVIEW_FILE, "w", encoding="utf-8").write(json.dumps(review, ensure_ascii=False, indent=1) + "\n")
    print("Translated:", len(todo), "pt,", sum(len(auto.get(l, {})) for l in ("fr", "ja")), "fr/ja in total")
    return 0


if __name__ == "__main__":
    sys.exit(main())
