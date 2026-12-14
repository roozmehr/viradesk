# ViraDesk server panel - MikroTik RouterOS 7.25+ setup
# Paste the whole block into Winbox > New Terminal.
# Creates: read-only REST user "vdpanel" (random password made on the router, never shown),
# veth-panel 172.31.250.4, container viradesk-panel (python:3.12-alpine), dst-nat tcp/8090.
{
:local pub "37.191.94.199"
:local mtport [/ip service get www port]
:local br [/interface bridge port get [find interface="veth-hbbs"] bridge]

# 1) read-only group + user (REST only from the containers subnet)
:if ([:len [/user group find name="vd-panel-ro"]] = 0) do={ /user group add name=vd-panel-ro policy=read,api,rest-api comment="ViraDesk panel (read-only)" }
:local pw [:rndstr length=32 from="ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"]
:if ([:len [/user find name="vdpanel"]] = 0) do={ /user add name=vdpanel group=vd-panel-ro address=172.31.250.0/24 password=$pw comment="ViraDesk panel" } else={ /user set [find name="vdpanel"] group=vd-panel-ro address=172.31.250.0/24 password=$pw }

# 2) network
:if ([:len [/interface veth find name="veth-panel"]] = 0) do={ /interface veth add name=veth-panel address=172.31.250.4/24 gateway=172.31.250.1 comment="ViraDesk panel" }
:if ([:len [/interface bridge port find interface="veth-panel"]] = 0) do={ /interface bridge port add bridge=$br interface=veth-panel }

# 3) folders + app file from GitHub
:do { /file add name=viradesk/panel type=directory } on-error={}
:do { /file add name=viradesk/panel-data type=directory } on-error={}
:do { /tool fetch url="https://github.com/roozmehr/viradesk/raw/master/server/panel/panel.py" dst-path="viradesk/panel/panel.py" } on-error={ :put "!! download of panel.py from GitHub failed - upload it manually to viradesk/panel/panel.py" }

# 4) mounts + env
/container mounts remove [find list="VD_PANEL"]
/container mounts add list=VD_PANEL src=/viradesk/panel dst=/app
/container mounts add list=VD_PANEL src=/viradesk/panel-data dst=/pdata
/container mounts add list=VD_PANEL src=/viradesk/data dst=/data
/container envs remove [find list="VD_PANEL"]
/container envs add list=VD_PANEL key=MT_URL value=("http://172.31.250.1:" . $mtport)
/container envs add list=VD_PANEL key=MT_USER value=vdpanel
/container envs add list=VD_PANEL key=MT_PASS value=$pw
/container envs add list=VD_PANEL key=PORT value=8090
/container envs add list=VD_PANEL key=TZ value="<+0330>-3:30"

# 5) container
:if ([:len [/container find name="viradesk-panel"]] = 0) do={ /container add name=viradesk-panel remote-image=python:3.12-alpine interface=veth-panel root-dir=/viradesk/panel-root mountlists=VD_PANEL envlists=VD_PANEL entrypoint=/usr/local/bin/python3 cmd=/app/panel.py start-on-boot=yes logging=yes comment="ViraDesk panel" }

# 6) port forward
:if ([:len [/ip firewall nat find comment="ViraDesk panel"]] = 0) do={ /ip firewall nat add chain=dstnat dst-address=$pub protocol=tcp dst-port=8090 action=dst-nat to-addresses=172.31.250.4 to-ports=8090 comment="ViraDesk panel" }

# 7) wait for image download, then start
:put "ViraDesk panel: downloading image, waiting up to 3 minutes..."
:local i 0
:local started false
:while ($i < 60 && !$started) do={
  :delay 3s
  :do { /container start [find name="viradesk-panel"]; :set started true } on-error={}
  :set i ($i + 1)
}
:if ($started) do={ :put "ViraDesk panel started: http://37.191.94.199:8090" } else={ :put "Not started yet - run: /container start [find name=viradesk-panel]" }
}
