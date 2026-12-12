"""生成 Baby Buddy 的中英双语简体中文语言包。

用法（在项目根目录）：
    docker compose cp babybuddy:/app/www/public/locale/zh_HANS/LC_MESSAGES/django.po \
        babybuddy-locale/upstream/zh_HANS.django.po
    uv run --no-project --with polib python3 babybuddy-locale/build.py
    docker compose restart babybuddy

规则：
- 先用 translations_zh.py 补全缺失翻译、统一术语
- 短标签（菜单、卡片标题、字段名、按钮）显示为 "中文 English"
- 句子、提示文字、带占位符或 HTML 的条目、小写片段只显示中文
- Baby Buddy 升级后重新执行即可；新增的条目在补译前会显示英文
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
    """短标签才做双语：大写开头、不含占位符/HTML、不是句子、不超过 5 个词。"""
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
            zh = ""          # 模糊翻译不可靠，且不在补译表里：留空，显示英文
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
    # -c 会校验占位符是否与原文一致，有错误直接失败
    subprocess.run(["msgfmt", "-c", "-o", str(mo_path), str(po_path)], check=True)

    print(f"条目 {stats['total']}，已翻译 {stats['translated']}，"
          f"其中双语 {stats['bilingual']}，未翻译 {len(stats['untranslated'])}")
    for msgid in stats["untranslated"]:
        print("  未翻译:", msgid)
    print(f"已生成 {mo_path.relative_to(HERE.parent)}")


if __name__ == "__main__":
    main()
