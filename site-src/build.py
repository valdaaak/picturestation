"""Build the project site (site/) from template.html and strings/<code>.json.

One page per language: English at /, every other language at /<code>/. The languages are those of
Synology DSM 7, plus Slovak. Run: python site-src/build.py
"""
import html
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(HERE, "..", "site")

# (folder and file code, HTML lang, name in its own language), in the order the menu shows them
LANGS = [
    ("en", "en", "English"),
    ("cs", "cs", "Čeština"),
    ("da", "da", "Dansk"),
    ("de", "de", "Deutsch"),
    ("es", "es", "Español"),
    ("fr", "fr", "Français"),
    ("it", "it", "Italiano"),
    ("hu", "hu", "Magyar"),
    ("nl", "nl", "Nederlands"),
    ("no", "nb", "Norsk"),
    ("pl", "pl", "Polski"),
    ("pt-br", "pt-BR", "Português (Brasil)"),
    ("pt", "pt-PT", "Português (Portugal)"),
    ("sk", "sk", "Slovenčina"),
    ("sv", "sv", "Svenska"),
    ("tr", "tr", "Türkçe"),
    ("ru", "ru", "Русский"),
    ("th", "th", "ไทย"),
    ("ja", "ja", "日本語"),
    ("ko", "ko", "한국어"),
    ("zh-cn", "zh-Hans", "简体中文"),
    ("zh-tw", "zh-Hant", "繁體中文"),
]

# the label in the header where it is not the language code in capitals
LABEL = {"cs": "CZ"}

GLOBE = ('<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.8" '
         'stroke-linecap="round" d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Zm-9 9h18M12 3c2.5 2.4 3.8 5.4 3.8 9s-1.3 6.6-3.8 9'
         'c-2.5-2.4-3.8-5.4-3.8-9S9.5 5.4 12 3Z"/></svg>')

# Before the English page paints: a visitor who never picked a language goes to the page in their
# browser's language, if the site has one. Picking a language in the menu is remembered.
REDIRECT = """<script>
(function () {
  try { if (localStorage.getItem("ps-lang") || location.pathname !== "/") return; } catch (e) { return; }
  var have = %s;
  var list = navigator.languages || [navigator.language || ""];
  for (var i = 0; i < list.length; i++) {
    var l = String(list[i]).toLowerCase(), p = l.split("-")[0], c = null;
    if (p === "en") return;
    if (p === "zh") c = /hant|-tw|-hk|-mo/.test(l) ? "zh-tw" : "zh-cn";
    else if (p === "pt") c = l === "pt" || /-br/.test(l) ? "pt-br" : "pt";
    else if (p === "nb" || p === "nn") c = "no";
    else c = p;
    if (have.indexOf(c) >= 0) { location.replace("/" + c + "/" + location.hash); return; }
  }
})();
</script>"""


def home(code):
    return "/" if code == "en" else "/" + code + "/"


def build():
    template = open(os.path.join(HERE, "template.html"), encoding="utf-8").read()
    en = json.load(open(os.path.join(HERE, "strings", "en.json"), encoding="utf-8"))
    alternates = "\n".join('<link rel="alternate" hreflang="%s" href="%s">' % (lang, home(code)) for code, lang, _ in LANGS)
    alternates += '\n<link rel="alternate" hreflang="x-default" href="/">'
    problems = []
    for code, lang, name in LANGS:
        path = os.path.join(HERE, "strings", code + ".json")
        if not os.path.exists(path):
            problems.append(code + ": no strings file")
            continue
        s = json.load(open(path, encoding="utf-8"))
        missing = sorted(set(en) - set(s))
        extra = sorted(set(s) - set(en))
        if missing or extra:
            problems.append("%s: missing %s, unknown %s" % (code, missing, extra))
            continue
        items = "\n".join(
            '          <li><a href="%s" hreflang="%s" lang="%s"%s>%s</a></li>'
            % (home(c), l, l, ' aria-current="true"' if c == code else "", n) for c, l, n in LANGS)
        menu = ('<details class="langs">\n        <summary aria-label="%s">%s<span class="lc">%s</span></summary>\n'
                '        <ul>\n%s\n        </ul>\n      </details>'
                % (html.escape(s["lang_menu"] + ": " + name), GLOBE, LABEL.get(code, code.upper()), items))
        page = template
        for key, value in s.items():
            if key != "lang_menu":
                page = page.replace("{{%s}}" % key, value)
        page = (page.replace("{{lang}}", lang).replace("{{home}}", home(code)).replace("{{alternates}}", alternates)
                .replace("{{lang_menu}}", menu))
        page = page.replace("</head>", (REDIRECT % json.dumps([c for c, _, _ in LANGS if c != "en"]) + "\n</head>")
                            if code == "en" else "</head>")
        if "{{" in page:
            problems.append(code + ": unfilled " + page[page.index("{{"):page.index("{{") + 30])
            continue
        out = os.path.join(SITE, "index.html") if code == "en" else os.path.join(SITE, code, "index.html")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        open(out, "w", encoding="utf-8", newline="").write(page)
    for p in problems:
        print(p)
    print("built", len(LANGS) - len(problems), "of", len(LANGS))
    return not problems


if __name__ == "__main__":
    sys.exit(0 if build() else 1)
