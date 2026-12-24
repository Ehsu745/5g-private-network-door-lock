# 5G 專網智慧門禁

*A face-recognition door lock running over a private 5G network (Open5GS + UERANSIM) with edge inference, network slicing and SIP alerts.*

門鎖端（Raspberry Pi 5）把門口畫面經 **5G 專網**送到**邊緣伺服器**辨識，認出住戶就由 USB 繼電器開電子鎖；陌生人、照片假冒、門鎖斷線則用 **SIP 訊息**通知屋主手機。所有資料都留在場域內，不經外部雲端。

```
門鎖端 Raspberry Pi 5                          核網主機（Mac 上的 Ubuntu VM）
┌───────────────────────────┐                 ┌──────────────────────────────────────────┐
│ Pi Camera → door_client   │                 │ UERANSIM gNB ── Open5GS（AMF/SMF/UPF）    │
│   │ 門禁切片 10.45.0.200   │   Wi-Fi 熱點     │                  │                       │
│   │ 影像切片 10.46.x       │ ───────────────►│   ogstun  → edge_server（辨識、活體、保全）│
│ UERANSIM nr-ue            │   RLS / GTP-U   │   ogstun2 → 影像切片（即時畫面）          │
│ USB 繼電器 → 12V 電子鎖    │                 │   MongoDB 門禁資料庫 · Kamailio SIP       │
└───────────────────────────┘                 └───────────────┬──────────────────────────┘
                                                              │ SIP MESSAGE
                                                              ▼
                                                    屋主手機（Linphone）
```

## 功能

- **5G 身分**：門鎖是一個 5G UE（SUPI），核網配固定 IP；邊緣端用來源 IP 對回 SUPI，未登記的裝置一律拒絕。
- **兩條網路切片**：門禁切片傳辨識用畫面，影像切片傳監視畫面，彼此隔離。
- **邊緣辨識**：YuNet 偵測、SFace 比對，住戶資料存在 MongoDB，可現場新增住戶。
- **活體偵測**：MiniFASNet 判斷是不是照片或螢幕；連續失敗會鎖定該門 5 分鐘。
- **通知**：陌生人、照片假冒、鎖定、門鎖離線（約 10 秒內發現）都用 SIP 送到手機，附即時畫面連結。
- **自動恢復**：熱點閃斷時看門狗重連 5G，門鎖程式掛掉 3 秒內重開。

## 成果（實機）

| 項目 | 結果 |
| --- | --- |
| 住戶認出開門 | 445 / 446 |
| 陌生人誤開門 | 0 / 378 |
| 邊緣模式延遲（640 寬，Pi 4 實測） | 端到端中位數 42 ms，本機推論 142 ms |

延遲細節見 [docs/results.md](docs/results.md)。

## 已知限制

- **照片拿遠會被當成真人**：單鏡頭活體偵測分不出來。未來可改用雙鏡頭或紅外線。
- iPhone 的 Linphone 進背景就會登出，通知要手機留在前景才收得到。
- 核網跑在模擬器（UERANSIM）上，SIM 金鑰以明文放在設定檔。

## 怎麼跑

| 文件 | 內容 |
| --- | --- |
| [docs/setup-mac.md](docs/setup-mac.md) | Mac 當核網主機、Pi 5 當門鎖的完整步驟（主要做法） |
| [docs/setup-windows.md](docs/setup-windows.md) | Windows 版（Hyper-V VM，可用筆電鏡頭模擬門鎖） |
| [docs/development.md](docs/development.md) | 從零架核網、拆邊緣端、量測的開發紀錄 |

```bash
cp .env.example .env               # 填門鎖 Pi 的 ssh 位址
bash mac/setup.sh en0 <人臉資料包.tgz>   # 第一次：建 VM、裝核網
bash mac/demo.sh up                # 每次：開核網、門鎖上線、進選單
python3 -m unittest discover -s tests   # 不需要核網的測試
```

人臉資料（`face_feats.npz`、`id_map.txt`）、錄影和 `.env` 都不在 repo 裡。

## 目錄

| 路徑 | 內容 |
| --- | --- |
| `doorlink/` | 門鎖端、邊緣伺服器、活體、保全、SIP、門禁資料庫 |
| `smartlock/` | 人臉偵測與辨識模組 |
| `core/` | 核網安裝、UERANSIM 設定、切片、看門狗 |
| `mac/`、`win/` | 安裝與展示腳本 |
| `bench/`、`runs/` | 延遲量測腳本與原始數據 |
| `models/` | YuNet、MiniFASNet 模型（SFace 第一次執行自動下載） |

## 來源

`smartlock/` 的人臉辨識模組改寫自我參與的智慧門鎖專題 [smart-door-lock](https://github.com/Ehsu745/smart-door-lock)。模型：YuNet、SFace（OpenCV Zoo，Apache-2.0），MiniFASNet（facenox/face-antispoof-onnx，Apache-2.0）。
