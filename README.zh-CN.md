# BabyLens：用一台云台摄像头自动记录宝宝的睡眠、换尿布和喂奶

[English](README.md) | **中文**

> ⚠️ **安全提示**：BabyLens 不是医疗设备，也不是安全监护设备，不能代替大人看护。识别会出错、会漏记，断电断网时会停止工作。请始终遵循安全睡眠指南。

一套在家里服务器上用 Docker 运行的宝宝监控与记录系统。摄像头画面只在本地处理，不上云。

> 🤖 **想让 AI 带着装？** [Agensi 上的 BabyLens skill](https://www.agensi.io/skills/babylens) 会让你的 AI agent
> （Claude Code、Codex、Cursor 等）一步步带你完成选购硬件、安装、摄像头校准和 Tailscale 远程访问，每一步都先检查再继续。
> 本仓库的代码依然免费，采用 MIT 许可证。

- **睡眠自动记录**：识别宝宝在不在婴儿床上，再根据画面活动和哭声判断入睡、醒来，写进 [Baby Buddy](https://github.com/babybuddy/babybuddy)
- **换尿布自动记录**：宝宝被抱出床后，云台摄像头转到尿布台，识别到换尿布就记一笔（大小便由家长在手机上一键确认）
- **喂奶时段自动记录**：既不在床上也不在尿布台 = 喂奶 / 拍嗝，放回床上时记下这段时间（奶量由家长补）
- **哭声识别和记录**：Frigate 的 YAMNet 判断什么时候开始哭、什么时候停；可选的增值组件 [babycry](https://github.com/Hans-Bao/babycry) 确认是不是宝宝在哭，并结合照护记录（距上次喂奶、醒了多久、换尿布）给出可能原因。每次哭闹在 Baby Buddy 记一条「哭闹」笔记
- **手机快速录入页面**（quicklog）：一下记好喂奶、换尿布、泵奶、睡眠、洗澡；中英文切换；自动合并摄像头记录，不会重复
- **每日日报**：睡眠、喂奶、尿布与月龄公开参考范围对照（一般参考，不是医疗建议），近 7 天趋势，以及带来源的月龄说明
- **直播、录像、哭声检测**（Frigate），**Home Assistant** 传感器和开关

> 本仓库整理自一个实际在用的家庭部署：所有密码、Key、IP、主机名、宝宝信息都已移除，
> 需要部署方在 `.env` 里自行填写。

---

## 界面截图

演示数据，手机尺寸（390 px）。英文版见 [`docs/screenshots/`](docs/screenshots/)。

| 快速录入 | 最近 24 小时 | 宝宝日报 |
|---|---|---|
| <img src="docs/screenshots/quicklog-home-zh.png" width="260"> | <img src="docs/screenshots/quicklog-recent-zh.png" width="260"> | <img src="docs/screenshots/report-zh.png" width="260"> |

- **快速录入**：名字下面一行是摄像头判断的宝宝当前位置（婴儿床 / 尿布台 / 喂奶拍嗝）。点一下就记好；摄像头记的会标「摄像头记录」，之后可以确认或补全。
- **宝宝日报**：当天数据对照月龄公开参考范围、近 7 天睡眠图、带来源的参考说明。

## 目录

1. [系统架构](#一系统架构)
2. [硬件和环境要求](#二硬件和环境要求)
3. [快速开始](#三快速开始)
4. [配置参考（.env）](#四配置参考env)
5. [校准：预置位和画面区域](#五校准预置位和画面区域)
6. [各服务地址和接口](#六各服务地址和接口)
7. [工作原理](#七工作原理)
8. [迁移到你的环境：需要改什么](#八迁移到你的环境需要改什么)
9. [测试和调参工具](#九测试和调参工具)
10. [日常运维](#十日常运维)
11. [安全和隐私](#十一安全和隐私)
12. [已知限制](#十二已知限制)
13. [目录结构](#十三目录结构)

---

## 一、系统架构

```
 云台摄像头 ──RTSP──▶ Frigate ──────────────▶ 录像（本地盘 / NAS）
 (ONVIF 云台)          │ 转发子码流                哭声检测 ──MQTT──┐
     ▲                 ▼                                             │
     │  预置位    babywatch ◀────────────────────────────────────────┘
     └──MQTT──── (在床识别、睡眠推断、尿布台识别、宝宝在哪)
                       │ REST API 写记录          │ MQTT 状态 / 开关
                       ▼                          ▼
                  Baby Buddy ◀── quicklog     Home Assistant
                  (记录数据库)   (手机录入、日报)  (看板、自动化)
```

| 服务 | 作用 | 来源 |
|---|---|---|
| `frigate` | 摄像头接入、录像、直播、哭声检测、云台控制 | 官方镜像 |
| `mosquitto` | MQTT 消息总线 | 官方镜像 |
| `babywatch` | 本项目：画面推断（在床、睡眠、换尿布、喂奶时段），写记录 | `babywatch/` 自建 |
| `babybuddy` | 记录数据库和 Web 界面 | linuxserver 镜像 + `babybuddy-locale/` 中英双语语言包 |
| `quicklog` | 本项目：手机快速录入页面、日报、JSON 导入导出 | `quicklog/` 自建 |
| `homeassistant` | 看板、自动化（可选） | 官方镜像 |
| `zigbee2mqtt` | Zigbee 按钮、温湿度计（可选，`COMPOSE_PROFILES=zigbee` 才启动） | 官方镜像 |

**依赖关系**：只要 Baby Buddy + quicklog 就能手动记录；摄像头相关的自动记录需要 Frigate + Mosquitto + babywatch；
Home Assistant 和 Zigbee 都是可选的。

---

## 二、硬件和环境要求

| 项目 | 要求 | 原部署 |
|---|---|---|
| 服务器 | 能跑 Docker 的常开机器，4 核 / 8 GB 内存以上；babywatch 用 CPU 推理，不需要显卡 | Mac mini（Apple Silicon）+ Docker Desktop |
| 摄像头 | 支持 RTSP；要用尿布台功能还需要**云台 + ONVIF + 预置位** | TP-Link Tapo C230 |
| 摄像头位置 | 「婴儿床」预置位能看到整张床；「尿布台」预置位能看到换尿布垫，最好画面边上还露出一部分婴儿床 | — |
| 存储 | 连续录像约 5 GB/天（2.8K 主码流），按保留天数准备 | NAS |
| 网络 | 摄像头和服务器在同一局域网，摄像头 IP 固定 | 路由器 DHCP 保留 |
| 远程访问（可选） | Tailscale 等 VPN，**不要**把端口直接暴露到公网 | Tailscale |

具体买什么、落地支架怎么摆、闲置 Mac mini 的扩展方案，见 [`docs/HARDWARE.zh-CN.md`](docs/HARDWARE.zh-CN.md)。

---

## 三、快速开始

### 1. 只试用记录系统（不需要摄像头）

```bash
cp .env.mock .env
docker compose up -d babybuddy quicklog
```

1. 打开 `http://<服务器IP>:8000`，用 `admin / admin` 登录，**立刻改密码**，添加宝宝。
2. 用户设置里把**时区**改成你所在的时区（新账号默认 UTC），在 **API Key** 处生成 Key。
3. 把 Key 填进 `.env` 的 `BABYBUDDY_API_KEY`，执行 `docker compose up -d quicklog`。
4. 手机打开 `http://<服务器IP>:8090`，Safari「分享 → 添加到主屏幕」。

### 2. 完整部署

```bash
cp .env.example .env                 # 按注释填写，【必填】项必须填
python3 scripts/render_config.py     # 用 .env 生成 frigate/config.yml
docker compose up -d --build
```

然后按顺序完成：

1. **Baby Buddy**：同上第 1–3 步。
2. **摄像头**：在摄像头 App 里创建 RTSP/ONVIF 账号（填进 `.env`），保存两个预置位：`婴儿床`、`尿布台`（名字可改，见 `PRESET_CRIB` / `PRESET_TABLE`）。保存预置位后 `docker compose restart frigate` 让它读到。
3. **Frigate**：打开 `https://<服务器IP>:8971`，首次登录的管理员密码在 `docker compose logs frigate` 里。确认直播正常。
4. **校准**：见[第五节](#五校准预置位和画面区域)。
5. **Home Assistant（可选）**：`http://<服务器IP>:8123` → 添加 MQTT 集成，地址 `mosquitto`、端口 `1883`。babywatch 的传感器和开关会自动出现。
6. **验证**：`docker compose logs -f babywatch`，把宝宝放进 / 抱出婴儿床，日志里应依次出现「确认宝宝在婴儿床上」「转到尿布台」「宝宝在：…」。

分阶段的详细安装记录（含 Zigbee、智能插座、HACS）见 [`docs/INSTALL.md`](docs/INSTALL.md)。

### 3. 发布前自检

```bash
python3 scripts/check_secrets.py . --deny "宝宝名字" "你的主机名"
```

---

## 四、配置参考（.env）

所有配置都在 `.env`，模板是 `.env.example`（带注释），`.env.mock` 是可以直接跑起来的假配置。

| 变量 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `TZ` | ✓ | — | 时区，如 `Australia/Sydney` |
| `FRIGATE_MEDIA_DIR` | ✓ | — | 录像目录 |
| `BABYBUDDY_ORIGINS` | ✓ | — | 访问 Baby Buddy 的完整地址，逗号分隔（Django CSRF 校验用） |
| `CAMERA_USER` / `CAMERA_PASSWORD` | ✓ | — | 摄像头 RTSP / ONVIF 账号 |
| `CAMERA_HOST` | ✓ | — | 摄像头 IP（Frigate 拉流、babywatch 读云台朝向） |
| `ONVIF_PORT` | | `2020` | Tapo 是 2020，多数品牌是 80 |
| `HOST_LAN_IP` | ✓ | — | 服务器局域网 IP（Frigate WebRTC 候选地址） |
| `HOST_TAILSCALE_IP` | | 空 | 服务器 Tailscale IP，留空不加 |
| `BABYBUDDY_API_KEY` | 建议 | 空 | 空 = babywatch 只发 MQTT 不写记录，quicklog 不可用 |
| `BABYBUDDY_CHILD_ID` | | `1` | 宝宝编号 |
| `CRIB_ROI` | | `0,0,1,1` | 婴儿床在画面中的区域 `x,y,宽,高`（0~1） |
| `BABYWATCH_LOG_SLEEP` | | `1` | 自动写睡眠 |
| `TABLE_VISIT` | | `1` | 抱出床后转去尿布台；固定摄像头填 `0` |
| `PRESET_CRIB` / `PRESET_TABLE` | | `婴儿床` / `尿布台` | 预置位名字，必须和摄像头里一致 |
| `TABLE_ROI` | | `0.38,0.2,0.4,0.8` | 尿布台视角里换尿布垫的区域 |
| `TABLE_CRIB_ROI` | | `0,0,0.25,1` | 尿布台视角边上露出的婴儿床（识别"放回床上"） |
| `BABYWATCH_LOG_DIAPER` / `BABYWATCH_LOG_FEED` | | `1` | 自动写换尿布 / 喂奶时段 |
| `BABYWATCH_LOG_CRY` | | `1` | 把每次哭闹写成 Baby Buddy 笔记 |
| `BABYCRY_SRC` | | （空） | 可选组件 babycry 的源码目录；留空 = 不安装 |
| `QUICKLOG_PIN` | | 空 | 快速录入页面的 PIN |
| `COMPOSE_PROFILES` / `ZIGBEE_*` | | — | 启用 Zigbee2MQTT |

babywatch 还有几个一般不用改的变量（`SAMPLE_INTERVAL`、`PRESENCE_INTERVAL`、`STREAM_URL`、`FRIGATE_CAMERA`、`VISIT_DIR`），
见 `babywatch/app.py` 开头。

**Frigate 配置**：`frigate/config.yml` 由 `scripts/render_config.py` 从 `frigate/config.yml.template` 生成。
摄像头密码不会写进这个文件（模板里是 `{FRIGATE_RTSP_USER}` / `{FRIGATE_RTSP_PASSWORD}`，Frigate 运行时从环境变量读）。
改了 `.env` 里的 IP 后重新运行脚本并 `docker compose restart frigate`。

---

## 五、校准：预置位和画面区域

自动识别的准确度主要取决于这一步。

1. **婴儿床预置位**：画面里婴儿床尽量大、尽量完整。在 Frigate 直播页截一张图，量出床垫区域占画面的比例，填 `CRIB_ROI`（例如床在画面中间偏右：`0.3,0.15,0.6,0.8`）。保存后**不要再随手转摄像头**，转走了用预置位转回来。
2. **尿布台预置位**：换尿布垫完整在画面里，填 `TABLE_ROI`。如果画面某一边能露出婴儿床，把那一条填进 `TABLE_CRIB_ROI`，babywatch 靠它发现"大人把宝宝放回床上"；看不到也能用，只是要靠每 20 分钟回床看一眼和 1.5 小时超时兜底。
3. 改完 `docker compose up -d babywatch`。
4. 头几天每天对照录像检查一次自动记录，发现不对时用[第九节](#九测试和调参工具)的工具复核。

---

## 六、各服务地址和接口

| 服务 | 地址 | 说明 |
|---|---|---|
| quicklog | `http://<服务器IP>:8090` | 手机录入；`/report` 是日报 |
| Baby Buddy | `http://<服务器IP>:8000` | 默认 `admin / admin`，首次登录立刻改 |
| Frigate | `https://<服务器IP>:8971` | 自签证书，带登录 |
| Home Assistant | `http://<服务器IP>:8123` | |
| Zigbee2MQTT | `http://<服务器IP>:8080` | 可选 |
| MQTT | `127.0.0.1:1883` | 只绑定本机 |

**MQTT 主题（babywatch）**

| 主题 | 方向 | 内容 |
|---|---|---|
| `babywatch/state` | 发布 | `away` / `awake` / `asleep` |
| `babywatch/activity`、`babywatch/presence` | 发布 | 床内活动度、在床置信度（%） |
| `babywatch/in_crib/state`、`/set` | 发布 / 订阅 | 宝宝在床上；`ON`/`OFF` 手动纠正 |
| `babywatch/where` | 发布 | `{"where": "crib|table|arms", "label": …, "since": ISO 时间}` |
| `babywatch/table/state`、`/set` | 发布 / 订阅 | 摄像头是否对着尿布台；`ON` 转过去、`OFF` 转回 |
| `frigate/<camera>/ptz` | babywatch 发出 | `preset_<预置位名>` 转动云台 |

Home Assistant 通过 MQTT Discovery 自动创建：宝宝状态、婴儿床活动度、在床置信度、宝宝在哪（传感器），宝宝在床上、摄像头看尿布台（开关）。

**quicklog API**：`GET /api/state`、`GET /api/report?day=YYYY-MM-DD`，以及喂奶 / 换尿布 / 泵奶 / 睡眠 / 洗澡的写入接口（见 `quicklog/app.py`）。
设置了 PIN 时请求要带 `X-Pin` 头；`X-Lang: en` 返回英文错误信息。

---

## 七、工作原理

### 在床识别

- 每 60 秒用 **YOLOX-S + YuNet**（人体 + 人脸）在 `CRIB_ROI` 里打分。
- **宝宝自己出不了床**：只有"大人伸手进床 + 之后床里明显变样（≥ 12%）"才可能判成空床，而且要大模型 **YOLOX-X** 复核确认床里没有宝宝（包被、侧脸、夜视下 YOLOX-X 仍能认出，实测在床中位分 0.74，空床 ≤ 0.01）。掖被子、凑近看一眼都不会误判。
- 状态保存在 `data/babywatch/where.json`、`sleep.json`，重启后恢复。

### 睡眠

- 宝宝在床上时，每 0.5 秒比较床内画面变化，结合 Frigate 的哭声事件：安静一段时间 → 入睡，再次有明显动静或哭声 → 醒来。
- 只记录 ≥ 20 分钟的睡眠，备注「babywatch 自动记录」。白天 / 夜间按 Baby Buddy 站点设置的小睡时段区分。

### 尿布台和换尿布

```
在床 ──抱起──▶ 转到尿布台「看一眼」(最多 15 分钟) ──▶ 转回床 30 秒确认
                                                     ├─ 认出宝宝 → 只是掖被子，留在床
                                                     └─ 床空 → 回尿布台「守着」
守着：垫子上人体分 ≥ 0.5 连续 ≥ 60 秒 = 一次换尿布（每 5 秒检测，允许漏一次）
      画面边上婴儿床区域大幅变化 → 转回床确认「放回」(3 分钟内认出宝宝或床明显变样)
      每 20 分钟回床看一眼；离床超过 1.5 小时无论如何转回床
```

- 换尿布记成「小便」，备注含「尿布台摄像头」。前后 20 分钟内已有记录就不写。
- 家长在 quicklog 点小便 / 大便 / 都有时，20 分钟内有摄像头记录就**更新那一条**，撤销可还原。
- 每次去尿布台每 5 秒存一张图到 `data/babywatch/table/<时间>/`，结果写 `visits.jsonl`，用于复核。

### 宝宝在哪 / 喂奶时段

- 三个位置：婴儿床、尿布台、两处都不在（= 喂奶 / 拍嗝）。
- 放回床上时，把离床时间按换尿布切成几段，选包含手动瓶喂记录的那段（没有就选最长的），10 分钟～1.5 小时才算：
  已有一条只有时刻的瓶喂 → 补上开始 / 结束；已有带时长的喂奶 → 不动；都没有 → 新建一条奶量空着的瓶喂。
- 之后在 quicklog 点奶量会补进那一条。

### 哭声

- Frigate 的声音模型决定什么时候开始哭、什么时候停（一直在听、误报少）。开始 4 秒后、之后每 30 秒，babywatch 把最近
  6 秒声音交给 **babycry** 确认是不是宝宝在哭，并给可能原因排序。babycry 自己的验证：是否在哭 AUC 0.98；仅凭声音判断
  **为什么哭**和随机猜没有差别，所以原因主要来自照护记录，只作提示，不是诊断。
- 停了不到 2 分钟又哭算同一次。结束后在 Baby Buddy 写一条带「哭闹」标签的笔记；babycry 全程都没确认的（大人说话、电视）不记。
  快速录入页面列出（😭），日报统计次数、总时长、最长一次和夜里次数；Home Assistant 有「宝宝在哭」传感器。
- **修正原因（训练数据）**：在快速录入页面点哭闹记录，选实际原因（饿了、拍嗝、肚子不舒服、需要安抚、困了、其他，或**不是宝宝在哭**）。原因写回 Baby Buddy 笔记（`actual=…`），这次分析过的片段复制到 `data/babywatch/cry_dataset/`，`labels.jsonl` 记一行（实际 vs 预测原因、照护记录、片段名），用于重新训练 babycry。确认过的片段永久保留；日报会提示还有几次没确认。
- **babycry 是可选的增值组件。** 不装（默认）时哭闹照常按 Frigate 的检测记录，只是没有确认和原因提示（修正原因照样能用）。
  要启用：`git clone https://github.com/Hans-Bao/babycry ../babycry`，在 `.env` 里设 `BABYCRY_SRC=../babycry`，
  然后 `docker compose build babywatch && docker compose up -d babywatch`。
  分析过的片段在 `data/babywatch/cry/` 保留 14 天。
- Frigate 的声音检测可以在运行中被关掉，而且**重启后保持关闭**——如果一直没有哭声记录，先确认 MQTT
  `frigate/<camera>/audio/state` 是 `ON`。

### 日报

`quicklog/app.py` 统计当天数据，`quicklog/guide.py` 给出按月龄的公开参考范围（每条附来源）。
页面标明这只是一般参考，不是医疗建议。记录少于参考值时会说明可能没记全；当天没过完不对照全天总量。详见 [`docs/USAGE.md`](docs/USAGE.md)。

---

## 八、迁移到你的环境：需要改什么

| 你的情况 | 要改的地方 |
|---|---|
| **不是 Tapo 摄像头** | `frigate/config.yml.template` 里的 RTSP 路径（Tapo 是 `/stream1`、`/stream2`）、音频设置；`.env` 的 `ONVIF_PORT`。云台读朝向用的是标准 ONVIF `GetStatus` / `GetPresets`（`babywatch/ptz.py`），profile 名默认 `profile_1`，不同品牌可能要改 |
| **固定摄像头（无云台）** | `TABLE_VISIT=0`。睡眠和在床识别照常；换尿布、喂奶时段不会自动记录 |
| **两个摄像头**（床一个、尿布台一个） | 需要改代码：babywatch 目前假设同一台摄像头在两个预置位之间切换（`babywatch/diaper.py` 的 `TableVisit`）。可以把尿布台检测改成读第二路码流，去掉转动逻辑 |
| **摄像头名字不叫 nursery** | `frigate/config.yml.template` 的相机名和 go2rtc 流名，`docker-compose.yml` 里 babywatch 的 `STREAM_URL`、`FRIGATE_CAMERA` |
| **不在澳洲** | 在手机页面选所在地区（或在 `.env` 里设 `REGION=`），日报就会列出当地的喂养资料和联系电话，数据在 `quicklog/regions.json`（42 个地区，每条都附核实来源）。`quicklog/guide.py` 里的参考范围来自澳洲公开资料，页面上会标明只是一般参考、不是医疗建议；免疫规划日程只对澳洲显示，并且只列出日程上的日期。只给自己家用的话写在 `data/babylens/regions.local.json`（格式相同，升级不会覆盖）；想让大家都能用就改 `regions.json` 并提交，**每条保留来源链接** |
| **界面语言** | quicklog 内置中 / 英（`quicklog/static/app.js` 的 `I18N`）；babywatch 日志、Home Assistant 实体名、Baby Buddy 备注是中文，在 `babywatch/app.py` 里改 |
| **不用 Baby Buddy** | babywatch 写记录集中在 `babywatch/app.py` 的 `log_*` 函数，quicklog 通过 Baby Buddy REST API 读写，需要换成你的记录系统接口 |
| **服务器不是 Mac** | 无需改动；Linux 上可以给 Frigate 配硬件解码（见 Frigate 文档） |
| **宝宝长大了** | 3 个月后不再包裹、会翻身，在床识别会更容易；可用 `babywatch/tools/eval_presence.py` 重新评估阈值 |

---

## 九、测试和调参工具

```bash
# babywatch 单元测试（不需要摄像头）
cd babywatch && uv run --no-project --with-requirements requirements.txt --with pytest pytest -q tests

# quicklog 集成测试：需要一个一次性的 Baby Buddy（不要指向真实数据，测试会清空记录）
docker run -d --name bb-test -p 18000:8000 ghcr.io/linuxserver/babybuddy:latest
BABYBUDDY_URL=http://127.0.0.1:18000 BABYBUDDY_API_KEY=<测试实例的 Key> BABYBUDDY_CHILD_ID=1 \
  uv run --no-project --with fastapi --with httpx --with pytest pytest -q quicklog/tests
```

| 工具 | 用途 |
|---|---|
| `babywatch/tools/replay.py` | 把一段录像按 babywatch 的逻辑重放，看会写入哪些睡眠（改了判断逻辑后验证） |
| `babywatch/tools/eval_presence.py` | 用人工标注的截图评估在床识别准确率 |
| `scripts/check_secrets.py` | 分享 / 提交前扫描敏感信息 |
| `scripts/render_config.py --check` | 检查 `.env` 能否生成 Frigate 配置 |

用法见各文件开头的说明。

---

## 十、日常运维

| 事项 | 做法 |
|---|---|
| 查看判断过程 | `docker compose logs -f babywatch`；关键词：`确认宝宝在婴儿床上`、`转到尿布台`、`已写入 Baby Buddy`、`宝宝在：` |
| 识别错了 | 在 quicklog 或 Baby Buddy 里改 / 删记录；在床状态错了用 Home Assistant「宝宝在床上」开关或 MQTT `babywatch/in_crib/set` 纠正 |
| 重启 babywatch | 状态会恢复；尽量避开摄像头正对着尿布台的时候（换尿布分段信息不持久化） |
| 升级 | `docker compose pull && docker compose up -d --build`；Baby Buddy 升级后重新生成语言包（`docs/USAGE.md` 第一节） |
| 备份 | `.env`、`data/`（Baby Buddy 数据库在 `data/babybuddy/`）、`frigate/config.yml`、`zigbee2mqtt/`；改数据库前先复制一份 `db.sqlite3` |
| 磁盘 | 录像保留天数在 `frigate/config.yml.template` 的 `record` 段 |

---

## 十一、安全和隐私

- **不要把任何端口直接映射到公网**。远程访问用 Tailscale / WireGuard 等 VPN。
- `.env` 含摄像头密码和 API Key，已在 `.gitignore` 里排除；分享前运行 `scripts/check_secrets.py`。
- 画面推断完全在本地 CPU 上完成；模型在构建镜像时下载并校验 SHA-256（`babywatch/Dockerfile`）。
- `data/babywatch/table/` 保存了尿布台截图，包含宝宝影像，按需定期清理，不要随数据一起分享。
- Baby Buddy 默认账号 `admin / admin`，首次登录必须修改；给每位照护者建独立账号。
- MQTT 只绑定 `127.0.0.1`，允许匿名；如果要让局域网其他设备连接，请先开启账号密码。

---

## 十二、已知限制

- 画面看不出大小便：换尿布先记「小便」，需要家长确认。
- 分不清"抱着哄"和"喂奶"：离床时段都按喂奶记，不是喂奶的请删掉。放回床之前在 quicklog 里记了洗澡的，那段离床时间不会记成喂奶。
- YOLOX-X 也会认出大人：大人长时间趴在床边可能被当成宝宝。
- 尿布台视角只能看到婴儿床的一部分：放在看不到的那一侧时，要等每 20 分钟的回床检查才发现。
- 日报把记录和公开参考范围对照。对照结果只是一般参考，**不是医疗建议**。

---

## 十三、目录结构

```
.
├── README.md                 本文
├── .env.example              配置模板（正式部署）
├── .env.mock                 假配置（试用、自检）
├── docker-compose.yml
├── frigate/config.yml.template   Frigate 配置模板 → scripts/render_config.py 生成 config.yml
├── mosquitto/mosquitto.conf
├── zigbee2mqtt/configuration.yaml   首次启动会写入网络密钥，之后不要提交
├── babywatch/                画面推断服务
│   ├── app.py                主循环、MQTT、写 Baby Buddy
│   ├── detector.py           画面活动打分、睡眠状态机
│   ├── presence.py           在床识别（YOLOX-S / YuNet / YOLOX-X）、床内变化检测
│   ├── diaper.py             尿布台状态机、换尿布识别、宝宝在哪
│   ├── ptz.py                ONVIF 读云台朝向和预置位
│   ├── tests/  tools/
├── quicklog/                 手机录入 + 日报（FastAPI）
│   ├── app.py  guide.py  static/  tests/
├── babybuddy-locale/         Baby Buddy 中英双语语言包及生成脚本
├── scripts/                  render_config.py、check_secrets.py
└── docs/
    ├── INSTALL.md            分阶段安装记录（原部署：Mac mini + NAS + Tapo C230）
    └── USAGE.md              快速录入、尿布台摄像头、日报的使用说明
```

## 许可

本项目以 [MIT](LICENSE) 许可发布。`babybuddy-locale/` 中源自 Baby Buddy 翻译文件的内容沿用其 BSD-2-Clause 许可（见 `babybuddy-locale/LICENSE-BabyBuddy`）。

### 第三方组件


Frigate（MIT）、Baby Buddy（BSD-2-Clause）、Home Assistant（Apache-2.0）、Eclipse Mosquitto（EPL-2.0）、
Zigbee2MQTT（GPL-3.0）以各自镜像运行；模型：YOLOX（Apache-2.0，Megvii）、OpenCV Model Zoo 的 YOLOX-S（Apache-2.0）和 YuNet（MIT）。
