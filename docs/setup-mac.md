# Mac ＋ Pi 5 操作步驟

> 這份是用 **Mac 當核網主機、Pi 5 當門鎖**時的步驟。所有指令都在 **Mac 的終端機**打，不用幫 Pi 接螢幕。
> 每一步寫了「要打什麼」、「會看到什麼」。第 1 節只在新 Mac 做一次，之後每次開工從第 2 節開始。
> 指令裡的 `$PI` 是門鎖 Pi 的 ssh 位址（`帳號@主機`），寫在專案根目錄的 `.env`（範本 `.env.example`）。先在專案資料夾打 `source .env`。
>
> ⚠️ **不要自己跑 `python -m doorlink.door_client`**（終端機按上鍵翻到的舊指令也不要用）：門鎖程式要在 Pi 5 上經 5G 切片跑，在 Mac 上跑一定逾時。開門鎖一律用 `bash mac/demo.sh up`，門鎖程式掛了用選單 `r`。

---

## 0. 東西清單

| 東西 | 在系統裡做什麼 |
| --- | --- |
| **Mac** | 核網主機。裡面的 VM（`core5g`）跑 5G 核網、基地台、邊緣辨識伺服器、通知伺服器 |
| **Pi 5**（ssh：`$PI`） | 門鎖。Pi Camera 拍門口，模擬 5G 手機把畫面送進核網 |
| **USB 繼電器＋電子鎖＋12V 轉接器** | 認出住戶時開鎖 3 秒。繼電器插 Pi 5 的 USB |
| **兩支 iPhone**（Linphone） | 屋主手機，收警報。**開熱點的那支以外**的手機才能登入 Linphone |
| **手機熱點** | Mac、Pi 5、手機都連同一個 |

**電子鎖接線**（轉接器最後才插電）：轉接器 ＋ → 繼電器 COM；繼電器 NO → 鎖紅線；鎖黑線 → 轉接器 −；二極體跨在鎖紅黑之間，**灰環接紅線**。NC 不接。

---

## 1. 第一次：新 Mac 安裝（只做一次，約 30～40 分鐘）

1. 裝 multipass：`brew install --cask multipass`
2. Mac 連上熱點，進到專案資料夾，帶著人臉資料包（`smartlock_home.tgz`：`face_feats.npz`、`id_map.txt`，**不放 git**）安裝：
```bash
cd 5g-door-access
bash mac/setup.sh en0 ~/smartlock_home.tgz
```
**會看到**：最後幾行有「**已匯入住戶：…**」、「VM 橋接位址 eth1 = 172.20.10.x」和「新的 Linphone 密碼」。**把位址和密碼記下來。**
（`en0` 是 Mac 的 Wi-Fi，不確定就先打 `multipass networks` 看。）

3. Pi 5 開機、連上同一個熱點後，讓 Mac 不用每次打密碼就能控制 Pi 5（會問一次 Pi 5 的密碼）：
```bash
ssh-copy-id "$PI"
```
4. Pi 5 第一次當門鎖，要裝 5G 模擬器（約 10 分鐘，會問 Pi 5 的密碼）。這台 Pi 5 已經裝過就跳過：
```bash
rsync -aR doorlink tools/record.py win/cam_server.py core/02_build_ueransim.sh core/05_verify.sh core/ue_watchdog.sh core/pi_install.sh core/pi_uninstall.sh "$PI":5g-door-access/
ssh -t "$PI" 'bash ~/5g-door-access/core/pi_install.sh'
```
5. **兩支手機的 Linphone**（Use SIP account）：

| 欄位 | 填 |
| --- | --- |
| Username | `owner` |
| Password | 第 2 步印出的密碼 |
| Domain | 第 2 步的 VM 位址（只填數字，不加 `sip:`、不加 `:5060`） |
| Transport | **UDP**（預設常是 TLS，**一定要改**，不然會一直跳回登入畫面） |

進階設定關掉 **Publish presence**。兩支用同一組帳號，警報會同時送到兩支。

---

## 2. 每次開工

1. 熱點打開，Mac、Pi 5、兩支手機都連同一個熱點。Pi 5 插電，等 1 分鐘。
2. 兩支手機打開 Linphone、**留在前景**，關掉自動鎖定（設定 → 螢幕顯示與亮度 → 自動鎖定 → 永不）。iPhone 的 Linphone 一到背景就會被登出。
3. 確認 Mac 連得到 Pi 5：
```bash
ssh "$PI" hostname
```
**會看到**：Pi 的主機名稱。
4. 開始：
```bash
bash mac/demo.sh up
```
每一步按 Enter 繼續（輸入 `s` 跳過那一步）：

| 腳本畫面 | 你要做的 | 正常會看到 |
| --- | --- | --- |
| 0. 開核網 VM | 等 | 「基地台連上 5G 核心網路」「邊緣辨識伺服器啟動」 |
| 1. Pi 門鎖上線 | 輸入 **Pi 5 的密碼** | 「門鎖拿到兩條切片」 |
| 校準 | 住戶站到鏡頭前 15 秒 | 燈號；**「認得出住戶 N/M 張」要 8 成以上** |
| 2. 主人手機 | 等兩支 Linphone 上線 | **兩支手機都收到**「門禁系統上線」 |

接著進入**選單**。

> **換熱點後一定要重跑 `bash mac/demo.sh up`**（demo 中途換也一樣）。腳本每次都會重新向熱點要 VM 位址、重產 5G 設定、傳到 Pi 5、Pi 的 Wi-Fi 省電也會自動關掉。位址變了腳本會提示，這時**兩支手機 Linphone 的 Domain 要手動改**成新位址（選單按 `i` 會顯示）。Pi 5 只會連它存過的熱點（第 7 節）。

---

## 3. 選單

| 按鍵 | 做什麼 |
| --- | --- |
| `1` | 情境一：證明畫面真的走 5G（抓 GTP-U 封包） |
| `2` | 情境二：住戶開門（電子鎖真的開 3 秒） |
| `3` | 情境三：陌生人在門口 → 手機通知（不鎖門） |
| `4` | 情境四：照片假冒 → 連試 5 次鎖定 5 分鐘 |
| `5` | 情境五：拔 Pi 5 的電源 → 手機收到「門鎖離線」 |
| `c` | 重新校準 |
| **`e`** | **新增住戶（人臉）**，見第 4 節 |
| `t` | 送測試訊息到手機 |
| `v` | 重開即時影像 |
| `i` | 顯示 Linphone 設定（帳號、密碼、Domain）和即時影像網址 |
| `r` | 重開 Pi 5 上的門鎖程式 |
| `q` | 離開選單，系統繼續跑（之後 `bash mac/demo.sh menu` 回來） |
| `d` | 收工（停服務，會問要不要關 Pi 和 VM） |

**不要用 Ctrl+C 離開**：用 `q` 或 `d`。Ctrl+C 會讓東西停在一半。

---

## 4. 新增住戶（在 VM 的門禁資料庫加人臉）

在選單按 **`e`**：
1. 輸入**名字**：只能英文、數字、減號，例如 `kiwi`。名字已經存在就是「補拍」，把新照片加到那個人身上。
2. 問「能開門嗎？」：直接 Enter = **master（會開門）**；輸入 `g` = **guest（認得但不開門）**。
3. 看到「請 ○○ 站到鏡頭前…」：那個人**正對 Pi 5 的鏡頭，慢慢左右、上下轉頭**，約 20 秒，拍滿 30 張。
4. 看到「新增住戶 ○○（編號 N，這次 30 張）」和「邊緣伺服器已讀入新住戶，門鎖程式重新上線」就完成了。
5. 按 `2`，讓新住戶站到鏡頭前，確認認得出來、門會開。

**這一步在幹嘛**：門鎖程式先讓出鏡頭，Pi 5 暫時開一個只給 VM 讀的畫面，VM 拍 30 張、算出人臉特徵寫進資料庫，再重開邊緣伺服器讀新名單。現有住戶不會被動到。

**要帶去別台 Mac**：在這台開著 VM 時跑 `bash mac/pack.sh`，新住戶會一起打包進 `smartlock_home.tgz`。

---

## 5. 情境要看什麼、會遇到什麼

| 情境 | 預期 | 要注意 |
| --- | --- | --- |
| 2 住戶開門 | 喀一聲、鎖舌縮進去 3 秒 | 臉約佔畫面一半、正對鏡頭、臉前方有光 |
| 3 陌生人 | 兩支手機收到「有不認得的人在門口」 | 陌生人站 2～3 秒**再走開**，走開 2 秒後才發通知 |
| 4 照片 | 「判定為照片」→ 拿開 2 秒再拿回，5 次後鎖 5 分鐘 | 照片**貼近鏡頭 10～20 cm**。**拿遠的照片會被當成真人開門**（已知限制）。2 分鐘沒鎖定腳本會自己往下 |
| 5 拔電 | 約 10 秒手機收到「門鎖離線」 | 插回去後要等 Pi 5 開機，腳本會重新上線（會問 Pi 5 密碼） |

---

## 6. 收工

選單按 `d`，它會停掉服務並問要不要關 Pi 和 VM。
只想自己關：
```bash
multipass stop core5g                                                        # 關 VM
ssh -t "$PI" 'sudo pkill -f [u]e_watchdog; sudo pkill -x nr-ue; sudo poweroff'   # 關 Pi 5（會問密碼）
```
等 Pi 5 綠燈不再閃再拔電。電子鎖的轉接器也拔掉。

---

## 7. 換熱點

Pi 5 只會自動連它存過的 Wi-Fi。新熱點要先加進去（會問 Pi 5 的密碼；原本存的 Wi-Fi 不會被改）：
```bash
ssh -t "$PI" 'sudo nmcli connection add type wifi ifname wlan0 con-name door-hotspot2 ssid <熱點名稱> wifi-sec.key-mgmt wpa-psk wifi-sec.psk <密碼> connection.autoconnect yes connection.autoconnect-priority 10'
```
- 熱點名稱有顏文字很難打：先把那支 iPhone 改成英文名字（設定 → 一般 → 關於本機 → 名稱）。
- 加的時候 Pi 5 要連得到（先留在舊熱點）。加完關掉舊熱點，Pi 5 會在 10～30 秒內改連新的。
- iPhone 要停在「個人熱點」頁面，別人才搜得到。

---

## 8. 出事了怎麼辦

| 你看到 | 原因 | 怎麼做 |
| --- | --- | --- |
| `ssh pi` 說 `Could not resolve hostname` | Pi 5 沒開好、不在同一個熱點，或剛換網路名稱還沒傳開 | 等 1 分鐘；確認 Pi 5 連的是同一個熱點（第 7 節） |
| Linphone 一直跳回登入畫面 | Transport 是 TLS，或 Domain 打錯 | 改成 **UDP**；Domain 只填 VM 位址數字 |
| 手機收不到警報 | Linphone 在背景被登出 | 切回前景；還不行就從多工畫面滑掉再開 |
| 手機收到「**門鎖程式沒有回應（網路仍在線）**」 | 熱點閃斷，門鎖程式等不到回覆就結束了 | 會在幾秒內自己重開（5G 和門鎖程式都會）；一分鐘還沒恢復再按 **`r`** |
| 換熱點後 5G 一直斷、一直重連 | VM 還在用舊熱點給的位址，跟新熱點上別台撞號 | 重跑 `bash mac/demo.sh up`（會重新要位址） |
| 「門鎖沒連上 5G」，Pi 的 `/tmp/ue.log` 寫 `no cells in coverage` | Pi 的 5G 模擬器版本和 VM 不同，或 5G 設定還是舊網路的 | 版本：`ssh "$PI" '~/UERANSIM/build/nr-ue --version'` 要是 v3.3.0，不是就重跑第 1 節第 4 步。設定：重跑 `bash mac/demo.sh up` |
| 一直不開門 | 背光、太遠、臉沒正對；或這個人登記時的鏡頭不同 | 往前、正對、臉前方補光；還是不行就按 `e` 用同一個名字**補拍** |
| 照片拿遠也開門 | 單鏡頭活體偵測的極限 | 已知限制，見 README |
| 電子鎖沒動，但繼電器有喀聲 | 轉接器沒電、線沒鎖緊、接到 NC | 照第 0 節接線檢查 |
| 冒煙、焦味、二極體發燙 | 二極體方向接反（短路） | **馬上拔轉接器**，灰環要朝鎖的紅線 |

---

## 9. 從 Pi 5 移除

```bash
ssh -t "$PI" 'bash ~/5g-door-access/core/pi_uninstall.sh'      # 移除 5G 模擬器、門禁程式、裝過的套件（Pi 上原有的專案不動）
ssh -t "$PI" 'sudo nmcli connection delete door-hotspot'       # 刪掉我們加的熱點設定（第 7 節加過的也一起刪）
```
`mac/pack.sh` 產生的 zip、`smartlock_home.tgz` 裡有住戶的人臉特徵，**不要放雲端或傳群組**，用完就刪。
