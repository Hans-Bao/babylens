#!/usr/bin/env python3
"""Scan for sensitive information before publishing / sharing.

    python3 scripts/check_secrets.py [dir] [--deny string ...]

Exits with an error (exit code 1) if it finds any of:
- Files that shouldn't be there: .env, databases, Frigate secrets, the data/ directory, recordings and snapshots
- Real IPv4 addresses (only 127.0.0.1, 0.0.0.0 and documentation ranges 192.0.2.x / 198.51.100.x /
  203.0.113.x are allowed)
- Tailscale hostnames (xxx.tailXXXX.ts.net), email addresses
- Assignments that look like real secrets (KEY / PASSWORD / TOKEN / SECRET / PIN = non-placeholder)
- Strings passed via --deny (e.g. the baby's name, home hostnames)
"""

from __future__ import annotations

import argparse
import ipaddress
import re
import sys
from pathlib import Path

BAD_NAMES = {".env", "db.sqlite3", "frigate.db", "backup.db", ".jwt_secret", "where.json", "sleep.json",
             "visits.jsonl"}
BAD_SUFFIX = (".db", ".db-wal", ".db-shm", ".sqlite3", ".mp4", ".jpg", ".jpeg", ".bak")
BAD_DIRS = {"data", "__pycache__", ".pytest_cache", "recordings", "clips", "exports"}
SKIP_SCAN = {".mo", ".png", ".onnx", ".svg"}   # binaries / icons, not scanned as text

IPV4 = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(?![\w.])")
SAFE_NETS = [ipaddress.ip_network(n) for n in
             ("127.0.0.0/8", "0.0.0.0/32", "192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]
TAILNET = re.compile(r"[a-z0-9-]+\.tail[0-9a-f]{4,}\.ts\.net", re.I)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
EMAIL_OK = re.compile(r"@(example\.(com|org|net)|users\.noreply\.github\.com)$", re.I)
SECRET = re.compile(r"^\s*([A-Z0-9_]*(?:API_KEY|PASSWORD|TOKEN|SECRET|PIN))\s*=\s*(\S+)\s*$")
PLACEHOLDER = re.compile(r"^$|change|example|your|xxx|mock|<|\$\{|\{", re.I)


def scan(root: Path, deny: list[str]) -> list[str]:
    problems = []
    deny = [d for d in deny if d]
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if ".git" in rel.parts:   # repository internals
            continue
        if any(part in BAD_DIRS for part in rel.parts[:-1] if path.is_file()) or \
                (path.is_dir() and path.name in BAD_DIRS):
            if path.is_dir():
                problems.append(f"{rel}/：不该出现的目录")
            continue
        if not path.is_file():
            continue
        if path.name in BAD_NAMES or path.name.endswith(BAD_SUFFIX) or ".bak-" in path.name:
            problems.append(f"{rel}：不该出现的文件")
            continue
        if path.suffix in SKIP_SCAN:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        upstream = "upstream" in rel.parts   # translator emails in upstream Baby Buddy translations are public
        for no, line in enumerate(text.splitlines(), 1):
            where = f"{rel}:{no}"
            for ip in IPV4.findall(line):
                try:
                    addr = ipaddress.ip_address(ip)
                except ValueError:
                    continue
                if not any(addr in n for n in SAFE_NETS):
                    problems.append(f"{where}：IP 地址 {ip}")
            if TAILNET.search(line):
                problems.append(f"{where}：Tailscale 主机名")
            for mail in EMAIL.findall(line):
                if not upstream and not EMAIL_OK.search(mail):
                    problems.append(f"{where}：邮箱 {mail}")
            m = SECRET.match(line) if path.suffix not in (".py", ".js") else None   # config files only
            if m and not PLACEHOLDER.search(m.group(2)) and path.name != ".env.mock":
                problems.append(f"{where}：{m.group(1)} 像是真实值")
            for d in deny:
                if re.search(rf"(?<![A-Za-z0-9]){re.escape(d)}(?![A-Za-z0-9])", line):
                    problems.append(f"{where}：包含敏感字符串（第 {deny.index(d) + 1} 个 --deny）")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("root", nargs="?", default=".")
    ap.add_argument("--deny", nargs="*", default=[])
    args = ap.parse_args()
    problems = scan(Path(args.root).resolve(), args.deny)
    for p in problems:
        print("✗", p)
    print("✓ 没发现敏感信息" if not problems else f"共 {len(problems)} 处，请处理后再分享")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
