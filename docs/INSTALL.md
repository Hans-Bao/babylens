# 宝宝监控系统：依赖关系与安装流程

这是原部署的分阶段安装记录（Mac mini + Docker Desktop + NAS + Tapo C230，澳洲），供参考。快速部署步骤和配置说明以根目录 README.md 为准。

---

## 一、配件清单

| 配件 | 型号 | 用途 |
|---|---|---|
| 摄像头 | Tapo C230 | 画面、夜视、哭声来源、双向语音 |
| Zigbee 协调器 | SMLIGHT SLZB-06P7U（或 06U，Wi-Fi 模式） | 所有 Zigbee 传感器和按钮的入口 |
| 温湿度计 | Sonoff SNZB-02D | 婴儿房温湿度告警 |
| 无线按钮 × 2 | Sonoff SNZB-01P | 床边一键记录喂奶、换尿布 |
| 智能插座 | Tapo P110M | 控制夜灯、白噪音机或风扇 |
| 已有 | Mac mini、NAS、路由器 | 服务器、录像存储、网络 |

---

## 二、依赖关系

### 数据流

```
                    ┌──────────── 家里 2.4 GHz Wi-Fi ────────────┐
                    │                    │                       │
              Tapo C230           SLZB 协调器               Tapo P110M
                    │ RTSP               │ TCP 6638              │ 局域网
                    ▼                    ▼                       │
   NAS ◀─录像── Frigate          Zigbee2MQTT ◀─Zigbee─ 按钮、温湿度计
                    │  子码流            │                       │
                    ├──▶ babywatch      │                       │
                    │       │            │                       │
                    ▼       ▼            ▼                       │
              ═══════════ Mosquitto（MQTT 消息总线）═══════════   │
                                   │                             │
                                   ▼                             ▼
          Baby Buddy ◀──────▶ Home Assistant ◀───────────────────┘
          （记录）              （中枢：推送、看板、自动化）
                                   │
                         Tailscale │ 外网访问
                                   ▼
                              你的手机
```

### 每个组件依赖什么、缺了影响什么

| 组件 | 依赖 | 缺了它会怎样 |
|---|---|---|
| Mac mini + Docker Desktop | 不睡眠、开机自动登录 | 整套系统停摆 |
| NAS 挂载 | Mac 登录后自动挂载 | Frigate 没法录像（直播和检测不受影响） |
| Mosquitto | Docker | 各组件之间无法通信，自动化全部失效 |
| Tapo C230 | 2.4 GHz Wi-Fi、Tapo App 建摄像头账号 | 没有画面、录像、哭声检测 |
| Frigate | 摄像头、Mosquitto、NAS | 没有录像和哭声检测；babywatch 也拿不到画面 |
| babywatch | Frigate、Mosquitto；Baby Buddy（可选） | 没有自动睡眠判断，其他都正常 |
| Home Assistant | Mosquitto | 没有手机推送、看板和自动化 |
| Baby Buddy | 无（独立运行） | 没有喂养/睡眠/尿布记录 |
| SLZB 协调器 + Zigbee2MQTT | Wi-Fi、Mosquitto | 按钮和温湿度计不可用，摄像头链路不受影响 |
| 按钮、温湿度计 | 协调器 | 只影响自己 |
| Tapo P110M | Wi-Fi、Home Assistant | 只影响自己；不依赖协调器 |
| Tailscale | Mac 和手机都装 | 只能在家看，在公司看不了 |

**要点：** 摄像头链路（C230 → Frigate → 手机）和 Zigbee 链路（协调器 → 按钮/传感器）互不依赖，哪个先到货就先装哪个。Home Assistant 和 Baby Buddy 什么硬件都不需要，**今天就能装，可以马上开始记录喂养**。

---

## 三、安装流程

按阶段进行，每个阶段结束都能独立使用。

### 阶段 0：准备 Mac mini（现在就做，不需要任何配件）

1. **防止睡眠**：系统设置 → 能耗，打开「显示器关闭时防止自动进入睡眠」和「断电后自动启动」。
2. **开机自动登录**：系统设置 → 用户与群组 →「自动以此身份登录」。Docker Desktop 只有用户登录后才会启动。
   - 如果开了 FileVault，这个选项不可用。那么停电重启后，需要你手动登录一次 Mac，系统才会恢复。
3. **Docker Desktop**：设置 → General，勾选「Start Docker Desktop when you sign in」。
4. **自动挂载 NAS**：在 Finder 里连接 NAS 共享（`smb://NAS地址/共享名`），然后在系统设置 → 通用 → 登录项里把这个共享加进去。在共享里新建一个 `frigate` 文件夹。
5. **验证 Docker 能写入 NAS**（把路径换成你的）：
   ```bash
   docker run --rm -v /Volumes/共享名/frigate:/t alpine sh -c 'touch /t/test && ls -la /t'
   ```
   能看到 `test` 文件就说明没问题，然后在 Finder 里把它删掉。
6. **路由器**：查看 2.4 GHz Wi-Fi 当前用的信道，在设置里**固定**成一个信道（不要用"自动"），记下来，阶段 4 要用。

### 阶段 1：先跑起记录系统（现在就做）

1. 在项目目录下：
   ```bash
   cp .env.example .env
   ```
   先只填 `TZ`（例如 `Australia/Sydney`）和 `BABYBUDDY_ORIGINS`，其他留空。
2. 只启动不依赖硬件的三个服务：
   ```bash
   docker compose up -d mosquitto homeassistant babybuddy
   ```
3. **Baby Buddy**：打开 `http://Mac的IP:8000`，用 `admin / admin` 登录，**立刻改密码**，然后添加宝宝信息。从现在起就可以用手机浏览器记录喂养、换尿布和睡眠了。
4. **Home Assistant**：打开 `http://Mac的IP:8123`，按向导建账号，位置选你家。
5. **连接 MQTT**：Home Assistant → 设置 → 设备与服务 → 添加集成 → MQTT，地址填 `mosquitto`，端口 `1883`，账号密码留空。
6. **安装 HACS**（用来装 Frigate 和 Baby Buddy 集成）：
   ```bash
   docker compose exec homeassistant bash -c "wget -O - https://get.hacs.xyz | bash -"
   docker compose restart homeassistant
   ```
   然后在 Home Assistant 里添加集成 → HACS，按提示用 GitHub 账号授权。
7. **接入 Baby Buddy**：HACS 里搜索安装 "Baby Buddy"，重启 Home Assistant，添加集成：
   - 地址填 `http://babybuddy`，端口 `8000`
   - API Key 在 Baby Buddy 右上角用户菜单 → 设置里获取
   - 把同一个 API Key 也填进 `.env` 的 `BABYBUDDY_API_KEY`，babywatch 之后会用它自动写入睡眠记录
8. **手机 App**：在 App Store 装 Home Assistant 官方 App，登录你的实例，允许推送通知。

### 阶段 2：摄像头（C230 到货后）

1. **安装位置**：用盒内底座倒装在天花板上，或装在床斜上方的墙面高处，离床至少 1 米，电源线用线槽固定在宝宝够不到的地方。倒装的话在 Tapo App 里打开画面翻转。
2. **配网**：用 Tapo App 添加摄像头，连 2.4 GHz Wi-Fi。不需要插 SD 卡。
3. **建摄像头账号**：Tapo App → 摄像头设置 → 高级设置 → 摄像头账户，建一个独立的账号和密码（不是 TP-Link 登录账号）。
4. **固定 IP**：在路由器里给摄像头绑定固定 IP。
5. **VLC 验证**：在 Mac 上用 VLC 打开网络串流：
   - `rtsp://摄像头IP:554/stream1`（主码流）
   - `rtsp://摄像头IP:554/stream2`（子码流）

   能出画面再继续。在 VLC 的「窗口 → 媒体信息 → 编解码器」里记下：
   - `stream2` 的分辨率
   - `stream1` 的编码（H.264 还是 H.265）
6. **修改配置**：
   - `.env`：填 `CAMERA_USER`、`CAMERA_PASSWORD`、`CAMERA_HOST`、`HOST_LAN_IP`、`FRIGATE_MEDIA_DIR`
   - 生成 Frigate 配置：`python3 scripts/render_config.py`
   - `stream2` 不是 640x360 的话，改 `frigate/config.yml.template` 里 `detect` 下的 `width` 和 `height`
   - `stream1` 是 H.265 的话，在 Tapo App 里改成 H.264（如果有这个选项）
7. **启动全部服务**：
   ```bash
   docker compose up -d --build
   ```
8. **登录 Frigate**：打开 `https://Mac的IP:8971`（浏览器会提示证书不受信任，继续访问即可）。初始管理员密码在日志里：
   ```bash
   docker compose logs frigate | grep -i password
   ```
9. **接入 Home Assistant**：HACS 里搜索安装 "Frigate"，重启后添加集成，地址填 `http://frigate:5000`。
10. **检查录像**：几分钟后，NAS 的 `frigate/recordings` 目录下应该出现视频文件。

### 阶段 3：校准（摄像头装好后的头几天）

1. **划定婴儿床区域**：截一张 Frigate 里的画面，量出床垫占画面的比例（x,y,宽,高，0~1），填进 `.env` 的 `CRIB_ROI`。改完执行 `docker compose up -d babywatch`。之后不要再转动摄像头云台，否则区域会对不上。
2. **调哭声阈值**：在 Frigate 里打开摄像头的调试页，观察音量数值：
   - 安静时（开着白噪音机）是多少
   - 宝宝哭的时候是多少

   把 `frigate/config.yml.template` 里的 `min_volume` 设在两者之间，重新运行 `python3 scripts/render_config.py`，然后 `docker compose restart frigate`。
3. **观察睡眠判断**：在 Home Assistant 里看「宝宝状态」和「婴儿床活动度」两个实体，和实际情况对照几天，不准的话用 `babywatch/tools/replay.py` 对照录像复核、调参数。
4. **在床状态是自动识别的**：识别错时可以临时用 Home Assistant 的「宝宝在床上」开关纠正。

### 阶段 4：外网访问（随时可做）

1. 在 Mac mini 和手机上都安装 Tailscale，用同一个账号登录。
2. 在 Tailscale 管理后台打开 MagicDNS，记下 Mac 的主机名和 `100.x.x.x` 地址。
3. 编辑 `frigate/config.yml`，取消 `MAC_TAILSCALE_IP` 那行的注释并填入 Tailscale IP，然后 `docker compose restart frigate`。
4. 把 Tailscale 地址加进 `.env` 的 `BABYBUDDY_ORIGINS`，然后 `docker compose up -d babybuddy`。
5. Home Assistant → 设置 → 系统 → 网络，「外部地址」填 `http://Mac主机名.你的tailnet.ts.net:8123`。
6. 测试：手机关掉 Wi-Fi 用 5G，打开 Home Assistant App 和 Frigate 页面，能看到直播就成功了。

不要在路由器上做端口转发，所有外网访问都走 Tailscale。

### 阶段 5：Zigbee 协调器和传感器（协调器到货后）

1. **接线（推荐有线）**：网线接路由器或交换机。交换机支持 PoE 的话一根网线就能供电；不支持就再插 USB-C 接 5V 手机充电头（只供电）。插上网线后会自动通过 DHCP 拿到 IP，不需要配网。
   - 没法拉网线时才用 Wi-Fi：只插 USB-C 电源，它会开一个配置热点，手机连上后填家里 2.4 GHz Wi-Fi（以说明书为准）。Wi-Fi 模式不如有线稳定。
   - 不要用 USB 接 Mac：Docker Desktop 的容器用不了 Mac 的 USB 设备。
   - 位置：和路由器、Wi-Fi 天线、USB 3 设备隔开 1 米左右（可以用短网线或 USB 延长线）。离宝宝房太远的话，之后加一个 Zigbee 智能插座做中继。
2. **找到 IP**：路由器的设备列表里找 `SLZB-06P7U`，或浏览器打开 `http://slzb-06p7u.local`。
3. **固定 IP**：在路由器里给协调器绑定固定 IP（DHCP 保留）。
4. **协调器网页设置**：浏览器打开 `http://协调器IP`：
   - 先升级固件：系统固件（SLZB-OS）和 Zigbee 固件都升到最新；Zigbee 固件选 **coordinator（协调器）**，不要选 router 或 Thread
   - 工作模式选 **Zigbee 协调器 + LAN（以太网）**，不要选 USB
   - 设置里打开网页登录密码
5. **选 Zigbee 信道**：编辑 `zigbee2mqtt/configuration.yaml` 里的 `channel`：
   - 路由器 2.4 GHz 在 1–8 信道 → 用 `25`
   - 路由器 2.4 GHz 在 9–13 信道 → 用 `15`

   **必须在配对任何设备之前定好**，之后再改需要全部重新配对。
6. **填 `.env`**：
   - 取消 `COMPOSE_PROFILES=zigbee` 的注释
   - 填 `ZIGBEE_COORDINATOR_IP`
   - `ZIGBEE_ADAPTER` 保持 `zstack`（买的是 06P7U 或 06U 的话）
7. **启动**：
   ```bash
   docker compose up -d
   docker compose logs -f zigbee2mqtt
   ```
   日志里出现 "Zigbee2MQTT started" 就说明连上了。
8. **备份密钥**：启动后 `zigbee2mqtt/configuration.yaml` 里的 `GENERATE` 会变成随机密钥。把整个 `zigbee2mqtt` 目录复制一份到 NAS，丢了它所有设备都要重新配对。
9. **配对设备**：打开 `http://Mac的IP:8080`，点「允许加入」，然后：
   - 按钮：长按按钮约 5 秒，直到指示灯快闪
   - 温湿度计：长按背面配对键约 5 秒
   - 具体操作以各自说明书为准

   设备出现后改个好认的名字（例如"床边按钮-喂奶"）。它们会自动出现在 Home Assistant 里。
10. **检查信号**：在 Zigbee2MQTT 的网络地图里看每个设备的信号质量（LQI）。数值很低或经常掉线的话，挪一下协调器的位置，或者在中间加一个 Zigbee 智能插座做中继。

### 阶段 6：智能插座（P110M，随时可做）

1. 用 Tapo App 配网，在路由器里绑定固定 IP。
2. Home Assistant → 添加集成 → "TP-Link Smart Home"，输入插座 IP，按提示填 TP-Link 账号。
3. 不要用 Matter 方式接入，Mac 上的 Docker 环境跑 Matter 很麻烦。

### 阶段 7：自动化（全部到货后）

可以在 Home Assistant 里继续加的自动化（本项目未包含）：

- 哭声持续一段时间后推送到手机，附带画面截图
- 按床边按钮记录喂奶、换尿布到 Baby Buddy
- 距上次喂奶超过设定时间提醒
- 婴儿房温度过高或过低时推送
- 夜里检测到宝宝醒来时自动打开夜灯插座

---

## 四、日常维护

| 事项 | 怎么做 |
|---|---|
| 更新所有容器 | `docker compose pull && docker compose up -d --build` |
| 查看某个服务日志 | `docker compose logs -f 服务名` |
| 停电或重启后 | 确认 NAS 已挂载（Finder 里能看到），然后 `docker compose ps` 检查所有服务都在运行；Frigate 没在录像就 `docker compose restart frigate` |
| 需要备份的目录 | `.env`、`frigate/`、`zigbee2mqtt/`、`data/`（录像本身已经在 NAS 上） |

## 五、各服务地址

| 服务 | 地址 | 用途 |
|---|---|---|
| Home Assistant | `http://Mac的IP:8123` | 主入口，手机 App 也连这里 |
| Frigate | `https://Mac的IP:8971` | 直播、录像回放 |
| Baby Buddy | `http://Mac的IP:8000` | 喂养、睡眠、尿布记录和统计 |
| Zigbee2MQTT | `http://Mac的IP:8080` | 配对和管理 Zigbee 设备 |

在外面时，把 `Mac的IP` 换成 Tailscale 主机名。
