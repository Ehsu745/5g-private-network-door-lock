#!/usr/bin/env bash
# 核網主機：架 Kamailio 當場域內的 SIP 伺服器（課程 Lab 5-3 附錄「不使用 SIM 卡」的作法），
# 保全警示用 SIP MESSAGE 送到主人手機的 Linphone，不經外部伺服器。可重跑。
#
# 跟講義不同的地方：用 Ubuntu 套件（5.7.4）不自己編；帳號存在 db_text（/etc/kamailio/dbtext），不裝 MySQL。
# 開 WITH_AUTH：註冊與送訊息都要密碼。use_domain 是 0，所以手機的 SIP 網域填核網主機的 IP 即可，換網路 IP 變了帳號照用。
# shortcut: Kamailio 預設設定對「寄件網域不是本機」的訊息不驗證，同網段的人可以偽造警示；正式部署要改成一律驗證。
#
# 帳號：owner（主人手機）、doorbot（邊緣服務送警示用），密碼隨機產生，存在 ~/door_sip.env（權限 600）。
# 用法：bash core/07_sip.sh
set -euo pipefail
env_file="$HOME/door_sip.env"

sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q kamailio >/dev/null

sudo tee /etc/kamailio/kamailio-local.cfg >/dev/null <<'EOF'
# 由 core/07_sip.sh 產生：kamailio.cfg 會 import 這個檔
#!define WITH_AUTH
#!define DBURL "text:///etc/kamailio/dbtext"
loadmodule "db_text.so"
EOF

sudo sed -i -E 's|^#? *DBENGINE=.*|DBENGINE=DBTEXT|; s|^#? *DB_PATH=.*|DB_PATH="/etc/kamailio/dbtext"|' /etc/kamailio/kamctlrc
if [ ! -d /etc/kamailio/dbtext ]; then
  sudo cp -r /usr/share/kamailio/dbtext/kamailio /etc/kamailio/dbtext
  sudo chown -R kamailio:kamailio /etc/kamailio/dbtext
  sudo chmod 700 /etc/kamailio/dbtext   # 密碼是明文（calculate_ha1）
fi

if [ ! -f "$env_file" ]; then
  umask 077
  cat > "$env_file" <<EOF
# 邊緣服務送警示用；OWNER_PASS 給主人手機的 Linphone
DOOR_SIP_SERVER=127.0.0.1:5060
DOOR_SIP_USER=doorbot
DOOR_SIP_PASS=$(openssl rand -hex 12)
DOOR_SIP_TO=owner
OWNER_PASS=$(openssl rand -hex 6)
EOF
fi
# shellcheck disable=SC1090
. "$env_file"
for u in doorbot owner; do
  pass=$([ "$u" = owner ] && echo "$OWNER_PASS" || echo "$DOOR_SIP_PASS")
  sudo kamctl rm "$u" >/dev/null 2>&1 || true
  sudo SIP_DOMAIN=door.local kamctl add "$u" "$pass" >/dev/null
done
sudo chown -R kamailio:kamailio /etc/kamailio/dbtext

sudo kamailio -c -f /etc/kamailio/kamailio.cfg >/dev/null 2>&1 || { sudo kamailio -c -f /etc/kamailio/kamailio.cfg; exit 1; }
sudo systemctl restart kamailio
sleep 1
systemctl is-active kamailio
sudo ss -lunp | grep -q ':5060 ' && echo "Kamailio 聽 UDP 5060"
echo "帳號：owner、doorbot（密碼在 $env_file）"
echo "主人手機 Linphone：使用 SIP 帳號，使用者名稱 owner、密碼 = $env_file 的 OWNER_PASS、網域 = 核網主機的區網 IP、傳輸 UDP"
