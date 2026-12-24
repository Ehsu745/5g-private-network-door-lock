# 開發紀錄：核網架設與邊緣推論（第 1～4 週）

對應規劃書縮減版的第 1 至 4 週：架核網、把辨識拆到邊緣端、門鎖流量改走 PDU session、量測延遲。

```
門鎖端（Pi 4 或筆電）                 核網主機（Linux）
┌──────────────────────┐          ┌─────────────────────────────────────┐
│ door_client          │          │ nr-gnb ── AMF/SMF（Open5GS）         │
│   │ 綁 uesimtun0     │  區網    │   │ GTP-U（lo, udp 2152）            │
│ nr-ue ───────────────┼──────────┼─► UPF ─ ogstun 10.45.0.1 ─ edge_server│
└──────────────────────┘ udp 4997 └─────────────────────────────────────┘
```

**現在的展示做法（Mac ＋ Pi 5 門鎖＋電子鎖）看 [setup-mac.md](setup-mac.md)。** 以下是第 1～4 週的開發紀錄，硬體還是 Pi 4、沒接電鎖。

邊緣辨識服務和 UPF 放在同一台主機，門鎖端直接連 UPF 的 ogstun 位址 `10.45.0.1`，不需要另外設 NAT。

## 目前狀態

| 部分 | 狀態 |
| --- | --- |
| `doorlink/`、`bench/` | 已測試（`make test` 13 項通過，loopback 上跑過兩種模式的量測） |
| `core/03_make_configs.sh`、`04` 的取值邏輯 | 已對 UERANSIM 上游實際設定檔測過 |
| 第 3、4 週 | 2026-11-17 Pi 4 當門鎖端經 PDU session 連到 VM 邊緣端，三種解析度量測完成（影像來源是照片，Pi 4 沒接相機、沒接 Arduino） |
| `core/` 全部腳本 | 2026-11-17 在 Mac（M4）上的 Multipass Ubuntu 24.04 arm64 VM 跑通：第 1 週完成判準達成，第 3 週路線用 stub 辨識器在 VM 內走 PDU session 跑過 |
| `doorlink/app_adapter.py` | 已接上 `smartlock` 套件（repo 內附）；純認臉；Pi 4（本機）與 VM（邊緣）都用真模型跑過 |

## 第 1 週：核網（核網主機）

需要一台 Ubuntu 22.04 或 24.04，實體機或 VM 皆可。VM 請用橋接網路，否則 Pi 連不進來。
WSL2 能不能用取決於它的 kernel 有沒有 SCTP，`make preflight` 會直接告訴你。
Mac（Apple Silicon）可以用 Multipass：`multipass launch 24.04 --name core5g --cpus 4 --memory 4G --disk 20G`，Open5GS 與 MongoDB 都有 arm64 版。
Pi 要連進來時 VM 需要橋接網路（見第 3 週）。

```bash
make preflight                    # 每一項都要 OK
make core                         # MongoDB + Open5GS，全部用預設設定
make ueransim                     # 編譯 gNB / UE 模擬器
make configs HOST_IP=<本機區網 IP>
make subscriber                   # 訂戶資料直接讀自 generated/ue.yaml
make gnb                          # 看到 "NG Setup procedure is successful"
```

另開終端機，先在同一台主機上測 UE（排除區網問題）。UE 要放進獨立的網路命名空間：
UE 與 UPF 同一個 kernel 時，UE 位址是本機位址，回程封包會被當成 martian 丟掉或直接本機遞交、不經 GTP，所以這裡不能用 `make ue`。

```bash
make ue-netns                     # 看到 "PDU Session establishment is successful"
make verify-netns                 # 在命名空間裡經門禁切片 ping 10.45.0.1
sudo tcpdump -i lo -n udp port 2152 -c 5    # ping 時要有雙向 GTP-U（127.0.0.1 ↔ 127.0.0.7）
```

命名空間裡也可以直接跑門鎖端，先在單機把第 3 週的路線走一遍：

```bash
make edge                         # 根命名空間，stub 辨識器
UE=$(sudo ip netns exec ue5g ip -4 -o addr | awk 'index($4, "10.45.") == 1 { sub("/.*", "", $4); print $4; exit }')
sudo ip netns exec ue5g sudo -u $USER python3 -m doorlink.door_client --mode edge --host 10.45.0.1 \
  --source-ip $UE --source synthetic:60000 --count 30
```

**完成判準**：`make verify` 通過，而且 tcpdump 看得到封包。

卡住時先看這三處：

- UE 一直 `PLMN selection failure` / 找不到 cell：`generated/ue.yaml` 的 `gnbSearchList` 與 `generated/gnb.yaml` 的 `linkIp` 必須是同一個位址；跨機時檢查防火牆有沒有擋 UDP 4997。
- 註冊被拒（`Registration reject`）：訂戶沒寫進去，重跑 `make subscriber`，再看 `journalctl -u open5gs-amfd -n 50`。
- gNB 連不上 AMF：`systemctl status open5gs-amfd`；`ss -lnS | grep 38412` 應該看到 AMF 在 127.0.0.5 監聽 SCTP。

## 第 2 週：拆出邊緣端（可與第 1 週同時進行，不需要核網）

介面只有一個：一張 JPEG 進，一個 `Verdict(unlock, face, gesture)` 出，定義在 `doorlink/recognizer.py`。
`doorlink/app_adapter.py` 直接呼叫 `smartlock.face.FaceRecognizer`（YuNet + SFace），本機與邊緣兩種模式用同一份。

**純認臉、單幀判定**：這個專案不做手勢，也不含原系統「人臉連續 8 幀」的狀態機。
開鎖條件：畫面裡剛好一張臉，而且是認得的 master；guest 與陌生人不開。`detail` 裡有 `face_ms`、`distance`。

**執行環境**：用 `SMARTLOCK_HOME` 指到人臉資料夾，裡面要有 `face_feats.npz`（或 `faces/`）、`id_map.txt`、`models/` 的 YuNet 與 SFace。
Python 只需要 OpenCV 4.8 以上與 numpy（不需要 MediaPipe）；`pip install -r requirements.txt` 即可。邊緣主機上也要有一份同樣的資料。

```bash
export SMARTLOCK_HOME=~/smartlock_home             # 人臉資料夾
PY=$SMARTLOCK_HOME/.venv/bin/python
make test PY=$PY
make edge PY=$PY RECOG=doorlink.app_adapter:create   # 邊緣端
$PY -m doorlink.door_client --mode edge --host <邊緣端區網 IP> --source rpicam --count 20   # 門鎖端，先走區網
```

影像來源：Pi 相機排線用 `--source rpicam`（Trixie 上 `cv2.VideoCapture` 讀不到排線相機），USB 鏡頭或筆電用 `camera`。
Pi 4 目前沒接鏡頭，可以先用 `--source dir:<放 JPEG 的資料夾>` 跑。

**完成判準**：master 站到鏡頭前，門鎖端印出 `unlock=1` 與人名。

## 第 3 週：門鎖流量改走 PDU session

在 Pi 4 上 `make ueransim`，把核網主機產生的 `core/generated/ue.yaml` 複製過去，然後：

```bash
make ue                           # Pi 4 上
make verify
make bench-edge COUNT=20 PY=$PY SOURCE=rpicam   # 自動把來源位址綁到門禁切片（10.45.x）
```

UERANSIM 會替 UE 位址加 policy route，所以 client 只要綁來源位址就會走通道，不必 root。
Pi 4（4 GB）實測編譯約 9 分鐘。Pi OS Trixie 沒有 `/etc/iproute2/rt_tables`，`make ueransim` 會補上；少了它 `make ue` 會出現 `TUN configuration failure`。
Pi 4 上編譯不過的話，保底做法是 UE 跑在筆電、筆電同時當門鎖端。

實際開鎖：加上 `--serial /dev/ttyACM0`，預設送 `unlock\n`（Arduino sketch 認這個指令）。
門鎖還沒接時改加 `--sim`：判定開鎖就印出「開鎖 [UNLOCKED]」，8 秒後自動上鎖（`--unlock-seconds` 可改）。
**注意**：這會真的開鎖，而且只憑單幀人臉，沒有原系統的手勢、多幀確認與重新允許開鎖（沒臉 3 秒）的規則，只在量測或展示時用。

**完成判準**：`bench-edge` 執行時核網主機的 tcpdump 有 GTP-U 封包，而且門鎖會開。

## 第 4 週：量測

```bash
for w in 320 640 1280; do
  make bench-local WIDTH=$w PY=$PY SOURCE=rpicam RECOG=doorlink.app_adapter:create   # 推論在 Pi 4 上
  make bench-edge  WIDTH=$w PY=$PY SOURCE=rpicam
done
make report                       # 輸出 Markdown 表格，可直接貼進報告
```

每筆記錄 `capture / encode / net / infer / e2e` 五個耗時，全部用門鎖端的單調時鐘；
邊緣端只回報自己的處理時間，`net = 往返時間 - 邊緣端處理時間`，兩台機器不需要對時。

要寫進報告的限制：

- 無線段是模擬的，`net` 不含空中介面延遲。
- 本機模式的推論跑在 Pi 4（Pi 4 上人臉辨識約 126 ms），不是正式門鎖用的 Pi 5。
- 量的是單幀人臉判定，不是從站到門口到開鎖的完整時間（原系統要人臉 8 幀 + 手勢 5 幀）。
- 本機模式也經過 JPEG 編解碼，以便兩種模式吃到完全相同的輸入；原本的本機流程沒有這段，所以本機的數字略為偏高，偏差量就是 `encode` 欄加上解碼時間。
