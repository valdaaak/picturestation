"""Check translated strings against strings/en.json: python site-src/check_strings.py [code ...]

Every key present, the same HTML tags with the same attributes in each value, no double quote in
values that end up inside an HTML attribute, and no bare & or < outside markup.
"""
import json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ATTR = {"title", "description", "og_description", "nav_label", "coffee_label", "alt_viewer", "alt_settings",
        "alt_timeline", "alt_collections", "tabs_label", "copy", "copied", "lang_menu"}
TAG = re.compile(r"<[^>]+>")
# a translated README may be linked instead of the English one
README = re.compile(r"/blob/main/README\.[a-z-]+\.md")


def load(code):
    return json.load(open(os.path.join(HERE, "strings", code + ".json"), encoding="utf-8"))


def check(code, en):
    s, bad = load(code), []
    for k in sorted(set(en) - set(s)): bad.append("missing key " + k)
    for k in sorted(set(s) - set(en)): bad.append("unknown key " + k)
    for k in en:
        if k not in s: continue
        v = s[k]
        if not v.strip(): bad.append(k + ": empty")
        if sorted(README.sub("#readme", t) for t in TAG.findall(v)) != sorted(TAG.findall(en[k])):
            bad.append("%s: tags %s, English has %s" % (k, TAG.findall(v), TAG.findall(en[k])))
        text = TAG.sub("", v)
        if re.search(r"&(?!amp;|gt;|lt;|quot;|nbsp;|#\d+;)", text): bad.append(k + ": bare &, write &amp;")
        if "<" in text or ">" in text: bad.append(k + ": bare < or >, write &lt; or &gt;")
        if k in ATTR and '"' in v: bad.append(k + ': contains ", which ends the HTML attribute')
        for code_text in re.findall(r"<code>(.*?)</code>", en[k]):
            if "<code>%s</code>" % code_text not in v: bad.append("%s: <code>%s</code> changed" % (k, code_text))
    return bad


if __name__ == "__main__":
    en = load("en")
    codes = sys.argv[1:] or [f[:-5] for f in sorted(os.listdir(os.path.join(HERE, "strings"))) if f != "en.json"]
    ok = True
    for c in codes:
        bad = check(c, en)
        print(c, "OK" if not bad else "")
        for b in bad: print("  " + b)
        ok = ok and not bad
    sys.exit(0 if ok else 1)
