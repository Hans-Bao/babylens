# babycry 未安装（占位目录）

babycry 是可选的增值组件：Frigate 听到哭声时确认是不是宝宝在哭，并结合照护记录给出可能原因。

- 没装：哭闹照常按 Frigate 的检测记录，只是没有确认和原因提示。
- 安装：`git clone https://github.com/Hans-Bao/babycry ../babycry`，在 `.env` 里设 `BABYCRY_SRC=../babycry`，然后
  `docker compose build babywatch && docker compose up -d babywatch`。

babycry is an optional add-on. Without it, crying is logged from Frigate's detection only (no confirmation,
no reason hints). To enable it: `git clone https://github.com/Hans-Bao/babycry ../babycry`, set
`BABYCRY_SRC=../babycry` in `.env` and rebuild babywatch.
