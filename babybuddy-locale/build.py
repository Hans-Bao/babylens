"""Build Baby Buddy's bilingual (Chinese/English) Simplified Chinese locale.

Usage (from the project root):
    docker compose cp babybuddy:/app/www/public/locale/zh_HANS/LC_MESSAGES/django.po \
        babybuddy-locale/upstream/zh_HANS.django.po
    uv run --no-project --with polib python3 babybuddy-locale/build.py
    docker compose restart babybuddy

Rules:
- translations_zh.py first fills in missing translations and unifies terminology
- Short labels (menus, card titles, field names, buttons) are shown as "<Chinese> English"
- Sentences, hint text, entries with placeholders or HTML, and lowercase fragments are shown in Chinese only
- Just rerun after upgrading Baby Buddy; new entries show in English until translated
"""

import re
import subprocess
import sys
from pathlib import Path

import polib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from translations_zh import REPLACE, ZH  # noqa: E402

UPSTREAM = HERE / "upstream" / "zh_HANS.django.po"
OUT_DIR = HERE / "zh_HANS" / "LC_MESSAGES"
CJK = re.compile(r"[一-鿿]")


def is_label(msgid: str) -> bool:
    """Only short labels go bilingual: capitalised, no placeholders/HTML, not a sentence, at most 5 words."""
    return (
        msgid[:1].isupper()
        and len(msgid) <= 32
        and not any(c in msgid for c in "%{<")
        and not msgid.rstrip().endswith((".", "?", "!", ":", "：", "—"))
        and len(msgid.split()) <= 5
    )


def bilingual(msgid: str, zh: str) -> str:
    if is_label(msgid) and CJK.search(zh) and zh != msgid:
        return f"{zh} {msgid}"
    return zh


def main() -> None:
    po = polib.pofile(str(UPSTREAM))
    stats = {"total": 0, "translated": 0, "bilingual": 0, "untranslated": []}

    for e in po:
        if e.obsolete:
            continue
        stats["total"] += 1

        if e.msgid in ZH:
            zh = ZH[e.msgid]
        elif "fuzzy" in e.flags:
            zh = ""          # fuzzy translation is unreliable and not in the supplement table: leave empty -> English
        else:
            zh = e.msgstr_plural.get(0, "") if e.msgid_plural else e.msgstr
            for old, new in REPLACE:
                zh = zh.replace(old, new)

        if "fuzzy" in e.flags:
            e.flags.remove("fuzzy")

        if not zh:
            stats["untranslated"].append(e.msgid)
            text = ""
        else:
            stats["translated"] += 1
            text = bilingual(e.msgid, zh)
            if text != zh:
                stats["bilingual"] += 1

        if e.msgid_plural:
            e.msgstr_plural = {0: text}
        else:
            e.msgstr = text

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    po_path, mo_path = OUT_DIR / "django.po", OUT_DIR / "django.mo"
    po.save(str(po_path))
    # -c checks that placeholders match the original; fails outright on errors
    subprocess.run(["msgfmt", "-c", "-o", str(mo_path), str(po_path)], check=True)

    print(f"条目 {stats['total']}，已翻译 {stats['translated']}，"
          f"其中双语 {stats['bilingual']}，未翻译 {len(stats['untranslated'])}")
    for msgid in stats["untranslated"]:
        print("  未翻译:", msgid)
    print(f"已生成 {mo_path.relative_to(HERE.parent)}")


if __name__ == "__main__":
    main()
