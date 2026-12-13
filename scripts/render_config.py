#!/usr/bin/env python3
"""Generate frigate/config.yml from the values in .env.

    python3 scripts/render_config.py            # read .env, write frigate/config.yml
    python3 scripts/render_config.py --check    # check only, don't write files

${VARIABLES} in the template frigate/config.yml.template come from .env:
- An empty variable in a list item (e.g. HOST_TAILSCALE_IP without Tailscale) drops the whole line
- An empty variable anywhere else is an error
Camera credentials are not written to the file: the template uses {FRIGATE_RTSP_USER} / {FRIGATE_RTSP_PASSWORD},
which Frigate reads from container env vars at startup (passed in from CAMERA_USER / CAMERA_PASSWORD
in docker-compose.yml).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VAR = re.compile(r"\$\{([A-Z0-9_]+)\}")


def read_env(path: Path) -> dict[str, str]:
    env = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def render(template: str, env: dict[str, str]) -> str:
    out, missing = [], set()
    for no, line in enumerate(template.splitlines(), 1):
        names = VAR.findall(line)
        empty = [n for n in names if not env.get(n)]
        if empty:
            if line.lstrip().startswith("- "):
                continue
            missing.update(f"{n}（第 {no} 行）" for n in empty)
            continue
        out.append(VAR.sub(lambda m: env[m.group(1)], line))
    if missing:
        raise SystemExit("请先在 .env 里填写：" + "、".join(sorted(missing)))
    return "\n".join(out) + "\n"


def main() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        raise SystemExit("找不到 .env：先 cp .env.example .env 并填写")
    text = render((ROOT / "frigate" / "config.yml.template").read_text(encoding="utf-8"), read_env(env_file))
    if "--check" in sys.argv:
        print("✓ frigate 配置可以生成")
        return
    target = ROOT / "frigate" / "config.yml"
    if target.exists() and target.read_text(encoding="utf-8") != text:
        target.with_suffix(".yml.prev").write_text(target.read_text(encoding="utf-8"), encoding="utf-8")
        print("旧配置已备份为 frigate/config.yml.prev")
    target.write_text(text, encoding="utf-8")
    print(f"✓ 已生成 {target.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
