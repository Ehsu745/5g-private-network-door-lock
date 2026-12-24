# 常用指令。HOST_IP＝核網主機的區網 IP；UE_IP＝門鎖端門禁切片（10.45.x）的位址；EDGE＝邊緣端位址。
# 用真辨識器時：export SMARTLOCK_HOME=<smart-door-lock 資料夾>，PY 改成它的 .venv/bin/python。
PY      ?= python3
EDGE    ?= 10.45.0.1
PORT    ?= 5600
SOURCE  ?= camera
WIDTH   ?= 640
COUNT   ?= 200
RECOG   ?= stub:60
UE_IP   ?= $(shell ip -4 -o addr | awk 'index($$4, "10.45.") == 1 { sub("/.*", "", $$4); print $$4; exit }')

.PHONY: test preflight core ueransim configs subscriber gnb ue ue-watch ue-netns verify verify-netns edge bench-edge bench-local report

test:            ## 不需要核網的自我測試
	$(PY) -m unittest discover -s tests

preflight:       ## 檢查主機能否跑核網
	bash core/00_preflight.sh
core:            ## 安裝 MongoDB 與 Open5GS
	bash core/01_install_core.sh
ueransim:        ## 編譯 UERANSIM
	bash core/02_build_ueransim.sh
configs:         ## make configs HOST_IP=192.168.x.x
	bash core/03_make_configs.sh $(HOST_IP)
subscriber:      ## 註冊 UE 訂戶
	bash core/04_add_subscriber.sh
gnb:
	bash core/run_gnb.sh
ue:
	bash core/run_ue.sh
ue-watch:        ## 門鎖端：起 UE 並在斷線時自動重啟
	sudo bash core/ue_watchdog.sh $(EDGE)
ue-netns:        ## 核網主機單機測試：UE 放進命名空間 ue5g
	bash core/run_ue_netns.sh
verify:
	bash core/05_verify.sh $(EDGE)
verify-netns:
	sudo ip netns exec ue5g bash core/05_verify.sh $(EDGE)

edge:            ## 啟動邊緣辨識服務
	$(PY) -m doorlink.edge_server --port $(PORT) --recognizer $(RECOG)
bench-edge:      ## 邊緣模式量測（流量綁門禁切片的位址）
	$(PY) -m doorlink.door_client --mode edge --host $(EDGE) --port $(PORT) --source-ip $(UE_IP) \
	  --source $(SOURCE) --width $(WIDTH) --count $(COUNT) --label edge-$(WIDTH) --csv runs/edge-$(WIDTH).csv --quiet
bench-local:     ## 本機模式量測
	$(PY) -m doorlink.door_client --mode local --recognizer $(RECOG) \
	  --source $(SOURCE) --width $(WIDTH) --count $(COUNT) --label local-$(WIDTH) --csv runs/local-$(WIDTH).csv --quiet
report:          ## 彙整 runs/ 下所有量測
	$(PY) bench/analyze.py runs/*.csv --warmup 10
