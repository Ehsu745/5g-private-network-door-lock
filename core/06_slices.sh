#!/usr/bin/env bash
# 核網主機：把 Open5GS 改成雙切片，可重複執行。
#   切片 A 門禁 sst 1 / sd 000001 / DNN door → 10.45.0.0/16，UPF 介面 ogstun（閘道 10.45.0.1，門禁 API）
#   切片 B 影像 sst 1 / sd 000002 / DNN cctv → 10.46.0.0/16，UPF 介面 ogstun2（閘道 10.46.0.1）
# 並加 iptables 白名單（DOOR_UE 鏈）：UE 從兩個切片進到核網主機，只能碰到自己切片該碰的服務；
# 反過來（DOOR_EDGE 鏈）門禁 API 和影像串流也只收切片進來的連線，區網連不到。
# 只 bind 某個位址擋不住，因為 Linux 是 weak host model：任何介面進來的封包都能送到本機任一位址，
# 例如 UE 指定區網 IP 就能連到 Kamailio（5060）或快照（8080）。
#   門禁切片（ogstun）：只到 10.45.0.1 的門禁 API（TCP 5600）與 ping
#   影像切片（ogstun2）：只到自己的閘道 10.46.0.1
# 用法：bash core/06_slices.sh        （改設定、建 ogstun2、加防火牆、重啟 Open5GS）
#       bash core/06_slices.sh fw     （只加防火牆；iptables 重開機會消失，VM 每次開機後跑一次）
set -euo pipefail

fw() {
  sudo iptables -D INPUT -i ogstun2 -d 10.45.0.1 -j DROP 2>/dev/null || true   # 舊版的單條規則，白名單已涵蓋
  sudo iptables -N DOOR_UE 2>/dev/null || sudo iptables -F DOOR_UE
  sudo iptables -C INPUT -i ogstun+ -j DOOR_UE 2>/dev/null || sudo iptables -I INPUT -i ogstun+ -j DOOR_UE
  sudo iptables -A DOOR_UE -i ogstun  -d 10.45.0.1 -p tcp --dport 5600 -j ACCEPT
  sudo iptables -A DOOR_UE -i ogstun  -d 10.45.0.1 -p icmp -j ACCEPT
  sudo iptables -A DOOR_UE -i ogstun2 -d 10.46.0.1 -p tcp --dport 5700 -j ACCEPT   # 影像串流（cctv.py）
  sudo iptables -A DOOR_UE -i ogstun2 -d 10.46.0.1 -p icmp -j ACCEPT
  sudo iptables -A DOOR_UE -j DROP
  # 反方向：門禁 API、影像串流只收切片進來的連線。區網（熱點上的其他裝置）能直接連 eth1:5600，
  # 連不進門禁（對不到 SUPI 會被拒），但每次連線都會發 unknown_device 警報，可以拿來灌屋主的手機
  sudo iptables -N DOOR_EDGE 2>/dev/null || sudo iptables -F DOOR_EDGE
  sudo iptables -C INPUT -p tcp -m multiport --dports 5600,5700 -j DOOR_EDGE 2>/dev/null ||
    sudo iptables -I INPUT -p tcp -m multiport --dports 5600,5700 -j DOOR_EDGE
  sudo iptables -A DOOR_EDGE -i lo -j RETURN
  sudo iptables -A DOOR_EDGE -i ogstun  -p tcp --dport 5600 -j RETURN
  sudo iptables -A DOOR_EDGE -i ogstun2 -p tcp --dport 5700 -j RETURN
  sudo iptables -A DOOR_EDGE -j DROP
  echo "防火牆：UE 只能到門禁 API（切片 A，TCP 5600）與影像串流（切片 B，TCP 5700）；這兩個埠不收區網的連線"
}
[ "${1:-}" = fw ] && { fw; exit; }

cfg=/etc/open5gs
for f in amf smf upf nssf; do
  [ -f "$cfg/$f.yaml.orig" ] || sudo cp "$cfg/$f.yaml" "$cfg/$f.yaml.orig"   # 只備份第一次的原檔
done

sudo python3 - "$cfg" <<'EOF'
import sys, yaml
cfg = sys.argv[1]
A = {"sst": 1, "sd": "000001"}
B = {"sst": 1, "sd": "000002"}
def edit(name, fn):
    p = f"{cfg}/{name}.yaml"
    d = yaml.safe_load(open(p))
    fn(d[name])
    yaml.safe_dump(d, open(p, "w"), sort_keys=False)

def amf(c):
    for p in c["plmn_support"]:
        p["s_nssai"] = [A, B]
def smf(c):
    c["session"] = [{"subnet": "10.45.0.0/16", "gateway": "10.45.0.1", "dnn": "door"},
                    {"subnet": "10.46.0.0/16", "gateway": "10.46.0.1", "dnn": "cctv"}]
    c["info"] = [{"s_nssai": [dict(A, dnn=["door"]), dict(B, dnn=["cctv"])]}]
def upf(c):
    c["session"] = [{"subnet": "10.45.0.0/16", "gateway": "10.45.0.1", "dnn": "door", "dev": "ogstun"},
                    {"subnet": "10.46.0.0/16", "gateway": "10.46.0.1", "dnn": "cctv", "dev": "ogstun2"}]
def nssf(c):
    uri = c["sbi"]["client"]["nsi"][0]["uri"]   # NRF
    c["sbi"]["client"]["nsi"] = [{"uri": uri, "s_nssai": A}, {"uri": uri, "s_nssai": B}]

for name, fn in (("amf", amf), ("smf", smf), ("upf", upf), ("nssf", nssf)):
    edit(name, fn)
EOF

# ogstun2：照套件建 ogstun 的方式交給 systemd-networkd，重開機會自己建
sudo tee /etc/systemd/network/99-open5gs-cctv.netdev >/dev/null <<'EOF'
[NetDev]
Name=ogstun2
Kind=tun
EOF
sudo tee /etc/systemd/network/99-open5gs-cctv.network >/dev/null <<'EOF'
[Match]
Name=ogstun2

[Network]
Address=10.46.0.1/16

[Link]
MTUBytes=1400
RequiredForOnline=false
EOF
sudo systemctl restart systemd-networkd
for _ in 1 2 3 4 5; do ip addr show ogstun2 2>/dev/null | grep -q 10.46.0.1 && break; sleep 1; done
ip -br addr show ogstun2

fw
sudo systemctl restart open5gs-nssfd open5gs-amfd open5gs-smfd open5gs-upfd
sleep 2
systemctl is-active open5gs-nssfd open5gs-amfd open5gs-smfd open5gs-upfd
echo "接著：bash core/03_make_configs.sh <IP> && bash core/04_add_subscriber.sh，再重啟 gNB 與 UE"
