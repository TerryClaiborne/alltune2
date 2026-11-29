# AllTune2

### One dashboard for AllStarLink 3 and your digital networks

AllTune2 is a browser-based radio control center for **Debian 13 (ASL3)** on **ARM64/aarch64** (including compatible Raspberry Pi systems) and **AMD64/x86_64**. It lets you manage BrandMeister, TGIF, M17, IPSC3, YSF, D-Star, P25, NXDN, AllStarLink, and EchoLink from one place, with saved Favorites, Live Status, spoken audio alerts, and Local Monitor / Transceive controls.

**AllTune2 does not replace AllStarLink, Asterisk, Analog_Bridge, or your existing DVSwitch installation.** BrandMeister uses the native **BMTD** backend, TGIF uses the native **TGIFD** backend, M17 uses the native **M17D** backend, and IPSC3 uses the native **IPSC3D** backend. These paths do not use STFU, HBLink, or the old MMDVM_Bridge DMR sections. YSF, D-Star, P25, and NXDN still depend on your already-working DVSwitch / MMDVM_Bridge setup.

<p align="center"><a href="screenshot.png"><img src="screenshot.png" alt="AllTune2 dark dashboard" width="850"></a></p>
<p align="center"><em>Dark dashboard</em></p>

<p align="center"><a href="screenshot-light.png"><img src="screenshot-light.png" alt="AllTune2 light dashboard" width="850"></a></p>
<p align="center"><em>Light dashboard</em></p>

## Requirements

- A working **AllStarLink 3** node and a configured private digital-audio node.
- **Analog_Bridge** running with a working local audio path.
- Apache and PHP for the web dashboard.
- For **YSF, D-Star, P25, and NXDN**, the underlying DVSwitch/MMDVM_Bridge modes must already work before you enable them in AllTune2.
- Correct BrandMeister, TGIF, and/or IPSC3 credentials for the networks you use.

Do not change a working `/opt/MMDVM_Bridge/MMDVM_Bridge.ini` `[General] Id` just because BMTD and TGIFD use separate backends. Leave the existing ID alone if YSF, D-Star, P25, or NXDN are already working.

## Install

For a new installation:

```bash
cd /var/www/html
sudo git clone https://github.com/TerryClaiborne/alltune2.git alltune2
cd /var/www/html/alltune2
sudo ./setup_alltune2.sh
```

The installer detects architecture, selects the matching BMTD/TGIFD/M17D/IPSC3D binaries, installs required runtime packages such as Codec2 for M17D, creates missing local config files from examples (preserving any that already exist), sets helper permissions and sudoers rules, configures Apache protections, and runs basic runtime checks. It may take longer on slower hardware such as a Raspberry Pi 3.

After setup, review and edit the live configuration files listed below before connecting.

## Update

For an ordinary application-code update:

```bash
cd /var/www/html/alltune2
sudo git pull origin main
```

If the update includes backend binaries, helpers, installer changes, Apache rules, permissions, or sudoers, run setup afterward:

```bash
cd /var/www/html/alltune2
sudo git pull origin main
sudo ./setup_alltune2.sh
```

## Apache Logging After ASL3 Updates

ASL3 appliance updates may replace Apache site configurations and remove shared access-log polling filters. After an ASL3 appliance update, rerun the AllTune2 installer to restore shared filtering while preserving normal request logging:

```bash
cd /var/www/html/alltune2
sudo ./setup_alltune2.sh
```

## Configure AllTune2

Live configuration lives under `/var/www/html/alltune2`. Replace the example values with your own node numbers, IDs, callsign, server, and credentials. Ordinary spaces around `=` are accepted, but keep embedded options such as `StartRef=9990;RelinkTime=60` intact and free of extra spaces.

| File | Purpose | Example file |
|---|---|---|
| `config.ini` | Main node, private digital node, optional networks, web login | `config.ini.example` |
| `bmtd/config/bmtd.ini` | BrandMeister credentials, BMTD identity, TLV ports | `bmtd/config/bmtd.ini.example` |
| `tgif/config/tgifd.ini` | TGIF security key, TGIFD identity, TLV ports | `tgif/config/tgifd.ini.example` |
| `m17d/config/m17d.ini` | M17D identity, private-node settings, USRP ports, audio/runtime paths | `m17d/config/m17d.ini.example` |
| `ipsc3/config/ipsc3d.ini` | IPSC3 credentials, IPSC3D identity, server selection, TLV/private-node settings | `ipsc3/config/ipsc3d.ini.example` |

### 1. Main settings — `config.ini`

File: `/var/www/html/alltune2/config.ini`

| Setting | Meaning | Example |
|---|---|---|
| `MYNODE` | Your public/main AllStarLink node | `"YOUR_NODE"` |
| `DVSWITCH_NODE` | Your private digital-audio node | `"YOUR_PRIVATE_NODE"` |
| `DSTAR_ENABLED` | Show D-Star only when it already works | `0` or `1` |
| `P25_ENABLED` | Show P25 only when it already works | `0` or `1` |
| `NXDN_ENABLED` | Show NXDN only when it already works | `0` or `1` |
| `ALLTUNE2_AUTH_ENABLED` | Optional web login (`1` = enabled) | `0` or `1` |
| `ALLTUNE2_ADMIN_USER` | Single admin username | `"admin"` |
| `ALLTUNE2_ADMIN_PASSWORD_HASH` | Password hash (never plaintext) | Created by setup |

Example starter block:

```ini
MYNODE="YOUR_NODE"
DVSWITCH_NODE="YOUR_PRIVATE_NODE"
DSTAR_ENABLED=0
P25_ENABLED=0
NXDN_ENABLED=0
ALLTUNE2_AUTH_ENABLED=0
ALLTUNE2_ADMIN_USER="admin"
ALLTUNE2_ADMIN_PASSWORD_HASH=""
```

Enable D-Star, P25, or NXDN only after those modes already work on your base system.

### 2. BrandMeister — `bmtd.ini`

File: `/var/www/html/alltune2/bmtd/config/bmtd.ini`

Change only the station-specific values. Do not remove other sections from the supplied example.

| Section | Setting | Purpose / example |
|---|---|---|
| `[brandmeister]` | `host` | BrandMeister master, e.g. `3104.repeater.net` |
| `[brandmeister]` | `port` | Typically `54006` |
| `[brandmeister]` | `password` | BrandMeister Hotspot Security / SelfCare password |
| `[identity]` | `dmr_id` | Your base/gateway DMR ID |
| `[identity]` | `hotspot_radio_id` | Your BrandMeister hotspot ID |
| `[identity]` | `callsign` | Your callsign |
| `[private_node]` | `mynode` | Must match `MYNODE` in `config.ini` |
| `[private_node]` | `private_node` | Must match `DVSWITCH_NODE` in `config.ini` |
| `[private_node]` | `autoload_mode` | Normally `transceive` |
| `[tlv]` | `rx_port` / `tx_port` | Example `31103` / `31100` — keep unless your Analog_Bridge ports differ |

Representative values (not a complete replacement file):

```ini
[brandmeister]
host=3104.repeater.net
port=54006
password=YOUR_BRANDMEISTER_HOTSPOT_PASSWORD

[identity]
dmr_id=YOUR_DMR_ID
hotspot_radio_id=YOUR_BRANDMEISTER_HOTSPOT_ID
callsign=YOUR_CALLSIGN

[private_node]
mynode="YOUR_ALLSTAR_NODE"
private_node="YOUR_DVSWITCH_NODE"
autoload_mode=transceive

[tlv]
rx_port=31103
tx_host=127.0.0.1
tx_port=31100
```

**BrandMeister hotspot ID:** A common example is base DMR ID `1234567` with the `11` suffix, giving hotspot ID `123456711`. Enter the hotspot ID registered for your BrandMeister connection; do not substitute your TGIF hotspot ID.

### 3. TGIF — `tgifd.ini`

File: `/var/www/html/alltune2/tgif/config/tgifd.ini`

Change only the station-specific values. Preserve the remaining sections.

| Section | Setting | Purpose / example |
|---|---|---|
| `[identity]` | `callsign` | Your callsign |
| `[identity]` | `dmr_id` | Your base/gateway DMR ID |
| `[identity]` | `hotspot_radio_id` | TGIF hotspot ID; often BrandMeister hotspot ID + 1 |
| `[tgif]` | `security_key` | TGIF Hotspot Security Key (not website password) |
| `[tgif]` | `startup_tg` | Example `9990` or `9050` |
| `[tgif]` | `options` | Matching reflector string, e.g. `StartRef=9990;RelinkTime=60` |
| `[private_node]` | `mynode` / `private_node` | Must match `config.ini` |
| `[private_node]` | `autoload_mode` | Normally `transceive` |
| `[tlv]` | `inbound_slot` | Keep `2` |
| `[mmdvm]` | `slots` | Keep `2` (metadata only; not an MMDVM_Bridge dependency) |

Representative values:

```ini
[identity]
callsign=YOUR_CALLSIGN
dmr_id=YOUR_GATEWAY_DMR_ID
hotspot_radio_id=YOUR_TGIF_HOTSPOT_ID

[tgif]
security_key="YOUR_TGIF_HOTSPOT_SECURITY_KEY"
startup_tg=9990
options=StartRef=9990;RelinkTime=60

[private_node]
mynode="YOUR_ALLSTAR_NODE"
private_node="YOUR_DVSWITCH_NODE"
autoload_mode=transceive

[tlv]
rx_port=31103
tx_host=127.0.0.1
tx_port=31100
inbound_slot=2

[mmdvm]
slots=2
```

**TGIF hotspot ID:** In the AllTune2 example, the TGIF hotspot ID is the BrandMeister hotspot ID **+1**: base DMR ID `1234567` → BrandMeister hotspot ID `123456711` → TGIF hotspot ID `123456712`. Enter `123456712` as `hotspot_radio_id` only if that is the ID assigned or configured for your TGIF connection; otherwise use your actual TGIF hotspot ID.

When changing the startup talkgroup, keep `startup_tg` and the `StartRef` value inside `options` consistent.

### 4. M17 — `m17d.ini`

File: `/var/www/html/alltune2/m17d/config/m17d.ini`

The installer creates this file from the supplied example when it is missing and attempts to populate the callsign, main AllStarLink node, and private digital node from the existing AllTune2 / DVSwitch configuration. Preserve the remaining supplied settings unless your local audio path requires something different.

| Section | Setting | Purpose / example |
|---|---|---|
| `[identity]` | `callsign` | Your callsign |
| `[private_node]` | `mynode` | Must match `MYNODE` in `config.ini` |
| `[private_node]` | `private_node` | Must match `DVSWITCH_NODE` in `config.ini` |
| `[private_node]` | `asterisk_bin` | Normally `/usr/sbin/asterisk` |
| `[private_node]` | `analog_bridge_service` | Normally `analog_bridge` |
| `[usrp]` | `host` | Normally `127.0.0.1` |
| `[usrp]` | `listen_port` / `send_port` | Normally `34001` / `32001` |
| `[audio]` | `rx_gain` | M17 receive gain; supplied default is `2.5` |
| `[audio]` | `tx_gain` | M17 transmit gain; default is `1.0` |
| `[audio]` | `agc_enabled` | Optional receive AGC; default is `false` |
| `[logging]` | `log_file` | Production M17D log path |
| `[runtime]` | `ready_file` / `retune_file` / `retune_ack_file` / `state_file` | Runtime coordination/state paths; keep the supplied production paths |

Representative values:

```ini
[identity]
callsign=YOUR_CALLSIGN

[private_node]
mynode=YOUR_ALLSTAR_NODE
private_node=YOUR_DVSWITCH_NODE
asterisk_bin=/usr/sbin/asterisk
analog_bridge_service=analog_bridge

[usrp]
host=127.0.0.1
listen_port=34001
send_port=32001

[audio]
rx_gain=2.5
tx_gain=1.0
agc_enabled=false

[logging]
log_file=/var/www/html/alltune2/logs/m17d.log
packet_debug=false

[runtime]
ready_file=/run/alltune2-m17-ready
retune_file=/run/alltune2-m17-retune
retune_ack_file=/run/alltune2-m17-retune-ack
state_file=/var/www/html/alltune2/run/alltune2-m17d.state
```

**Note:** AllTune2 supports native M17 operation. M17-DMR cross-mode operation is not supported.

M17D temporarily uses the configured Analog_Bridge USRP audio path while connected. Leave a working `/opt/Analog_Bridge/Analog_Bridge.ini` unchanged; AllTune2 does not require an M17-specific edit to that file.

### 5. IPSC3 — `ipsc3d.ini`

File: `/var/www/html/alltune2/ipsc3/config/ipsc3d.ini`

The installer creates this file from the supplied example when it is missing and attempts to populate the callsign, gateway DMR ID, hotspot/repeater ID, main AllStarLink node, and private digital node from the existing AllTune2 / DVSwitch configuration. Review the selected server and security key before connecting.

| Section | Setting | Purpose / example |
|---|---|---|
| `[identity]` | `callsign` | Your callsign |
| `[identity]` | `dmr_id` | Your base/gateway DMR ID |
| `[identity]` | `hotspot_radio_id` | Separate repeater/hotspot ID used by the local digital path |
| `[ipsc3]` | `server` | Selects one of the supplied server sections, e.g. `us` |
| `[ipsc3]` | `host` / `port` | Active IPSC3 server address and port |
| `[ipsc3]` | `security_key` | IPSC3 network security key |
| `[ipsc3]` | `startup_tg` | Initial talkgroup, e.g. `777` |
| `[ipsc3]` | `default_slot` | Default slot used by IPSC3D |
| `[private_node]` | `mynode` / `private_node` | Must match `config.ini` |
| `[private_node]` | `autoload_mode` | Normally `transceive` |
| `[tlv]` | `rx_port` / `tx_port` | Normally `31103` / `31100` |
| `[tlv]` | `inbound_slot` | Keep the supplied value unless your local configuration requires otherwise |
| `[mmdvm]` | `slots` | Metadata used by IPSC3D; keep the supplied value unless required otherwise |

Representative values (not a complete replacement file):

```ini
[identity]
callsign=YOUR_CALLSIGN
dmr_id=YOUR_GATEWAY_DMR_ID
hotspot_radio_id=YOUR_HOTSPOT_RADIO_ID

[ipsc3]
host=us.ipsc3.net
port=55555
security_key=PASSWORD
startup_tg=777
default_slot=1
options=
server=us

[private_node]
enabled=true
asterisk_bin=/usr/sbin/asterisk
mynode=YOUR_ALLSTAR_NODE
private_node=YOUR_DVSWITCH_NODE
autoload_mode=transceive

[tlv]
rx_port=31103
tx_host=127.0.0.1
tx_port=31100
timeout_ms=500
inbound_slot=2
```

Keep `dmr_id` and `hotspot_radio_id` as separate values. IPSC3D uses the gateway DMR ID for the network/session identity and the hotspot/repeater ID for the local digital-radio metadata path.

### Backends and architectures

| Network | ARM64/aarch64 binary | AMD64/x86_64 binary |
|---|---|---|
| BrandMeister (BMTD) | `bmtd/bin/bmtd` | `bmtd/bin/bmtdamd` |
| TGIF (TGIFD) | `tgif/bin/tgifd` | `tgif/bin/tgifdamd` |
| M17 (M17D) | `m17d/bin/m17d-arm64` | `m17d/bin/m17amd64` |
| IPSC3 (IPSC3D) | `ipsc3/bin/ipsc3d-arm64` | `ipsc3/bin/ipsc3d-amd64` |

The installer selects the correct binary for the machine. ARM64 and AMD64 binaries are required whenever private native backend code changes.

## Open the dashboard

On your local network:

```text
http://YOUR_NODE_IP/alltune2/public/
```

For remote access, prefer Tailscale or another VPN you control. If you expose the dashboard publicly, use a hostname or DDNS name with a trusted HTTPS certificate (for example Let’s Encrypt) and keep web login enabled. A DDNS name alone does not create a trusted certificate.

## Web login and security

AllTune2 can run without login (`ALLTUNE2_AUTH_ENABLED=0`) or with a single-admin password (`ALLTUNE2_AUTH_ENABLED=1`). When login is enabled, logged-out users see the dashboard, status, and Favorites in View Only mode; connect, disconnect, DTMF, and Favorites editing require sign-in.

Set or change the password (the script stores a hash, never plaintext):

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --set-admin-password
```

Disable login when appropriate for a controlled private network:

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --disable-auth
```

Normal setup and update leave existing authentication settings unchanged. The installer also applies Apache protections that block direct browser access to config, log, helper, and data files while allowing the public dashboard and API.

## Using AllTune2

1. Select the network and choose **Transceive** or **Local Monitor** where applicable.
2. Enter a target manually or load a Favorite.
3. Press **Connect** and confirm in Live Status.
4. Use **Disconnect**, **Disconnect DVSwitch**, or **Disconnect All** as needed.

| Network | Target and notes |
|---|---|
| **BrandMeister** | Talkgroup number or Favorite. Private calls: append one `#` to a DMR ID. Select another TG and Connect to change. |
| **TGIF** | Talkgroup number or Favorite. Select another TG and Connect to change. |
| **M17** | Reflector and module selection or Favorite. M17D uses the native M17 backend and the configured private-node audio path. |
| **IPSC3** | Talkgroup number or Favorite. Select another TG and Connect to change; the active IPSC3 server is selected in `ipsc3d.ini`. |
| **YSF** | Room or reflector that already works on the base system. |
| **D-Star** | Reflector; requires `DSTAR_ENABLED=1` and a working base mode. |
| **P25** | Destination; requires `P25_ENABLED=1` and a working base mode. |
| **NXDN** | Destination; requires `NXDN_ENABLED=1` and a working base mode. |
| **AllStarLink** | Node number. Additional direct AllStarLink connections can be stacked. |
| **EchoLink** | Mapped target: `3` + six-digit EchoLink node (example `3001234`). |

**EchoLink safeguards:** AllTune2 allows only one dashboard-initiated outbound EchoLink direct link at a time. Incoming EchoLink connections are not limited by this rule. An outbound mode change can be blocked while another EchoLink connection is active to avoid interrupting it or triggering unsafe resets.

### Connected nodes and modes

In **Live Status → Connected Nodes**, click the **Transceive** or **Local Monitor** label on an eligible AllStarLink, EchoLink, or private DVSwitch row to change the mode on your side (including incoming links). Local Monitor lets you hear the remote station without sending your transmitted audio back. Raw IAX channels, Web Transceiver connections, and named app_rpt/IAX clients do not have this control.

**Disconnect DVSwitch** removes the private digital-audio link without restarting Asterisk. **Disconnect All** performs a broader reset and restarts Asterisk.

Spoken browser alerts announce supported connect and disconnect events. When the standalone AllStar View application is installed, a navigation button appears.

### Favorites

Search, sort, save, edit, and load Favorites for any supported network. The dashboard **Save Favorite** button detects an existing entry with the same target and mode so you can update it instead of creating a duplicate.

When an AllStarLink or EchoLink node is connected, a star appears in Live Status:
- `☆` — not yet saved; click to add it.
- `★` — already saved; click to edit it.

Your personal list is stored at `/var/www/html/alltune2/data/favorites.txt`. A neutral example is provided at `data/favorites.example.txt`. Do not commit your live Favorites file.

## Troubleshooting

| Problem | Check first |
|---|---|
| **BrandMeister does not connect** | `config.ini`, `bmtd/config/bmtd.ini`, `logs/bmtd.log`. Run `sudo /var/www/html/alltune2/bmtd/alltune2-bmtd-helper.sh status`. Verify host, port, password, DMR ID, and hotspot ID. |
| **TGIF does not connect or inbound audio is unreliable** | `tgif/config/tgifd.ini`, `logs/tgifd.log`. Run `sudo /var/www/html/alltune2/tgif/alltune2-tgifd-helper.sh status`. Confirm `security_key`, IDs, `startup_tg`/`options`, and `[tlv] inbound_slot=2`. |
| **M17 does not connect or audio is missing** | `m17d/config/m17d.ini`, `logs/m17d.log`. Run `sudo /var/www/html/alltune2/m17d/alltune2-m17d-helper.sh status`. Confirm callsign, node values, USRP ports, Codec2 runtime, and that Analog_Bridge is healthy when M17D is inactive. |
| **IPSC3 does not connect or audio/identity is wrong** | `ipsc3/config/ipsc3d.ini`, `logs/ipsc3d.log`. Run `sudo /var/www/html/alltune2/ipsc3/alltune2-ipsc3d-helper.sh status`. Confirm server/security key, gateway DMR ID, separate hotspot/repeater ID, node values, and TLV settings. |
| **YSF / D-Star / P25 / NXDN missing** | Confirm the base MMDVM_Bridge/DVSwitch mode works, the enable flag is set, node values are correct, and `/opt/MMDVM_Bridge/dvswitch.sh` exists. |
| **Choppy or broken audio** | Restart Analog_Bridge after disconnecting active calls: `sudo systemctl restart analog_bridge`. |
| **Login not working** | Review the auth lines in `config.ini` and use `--set-admin-password`. Do not hand-edit the hash. |
| **HTTPS certificate warning** | Confirm the browser hostname matches the certificate and that ports 80/443 reach the node rather than the router. |
| **After an update** | Check the release notes. Rerun `sudo ./setup_alltune2.sh` if helpers, binaries, permissions, or Apache rules changed. |

### Keep your local data private

Do not commit live configuration, credentials, state, or personal Favorites:

- `/var/www/html/alltune2/config.ini`
- `/var/www/html/alltune2/bmtd/config/bmtd.ini`
- `/var/www/html/alltune2/tgif/config/tgifd.ini`
- `/var/www/html/alltune2/m17d/config/m17d.ini`
- `/var/www/html/alltune2/ipsc3/config/ipsc3d.ini`
- `/var/www/html/alltune2/data/favorites.txt`

Do not change these underlying files unless required for your already-working DVSwitch system: `/opt/Analog_Bridge/Analog_Bridge.ini`, `/opt/MMDVM_Bridge/DVSwitch.ini`, `/opt/MMDVM_Bridge/MMDVM_Bridge.ini`.

---

**Release history and upgrade-specific notes are documented with each [GitHub release](https://github.com/TerryClaiborne/alltune2/releases).**

**Contact:** [kc3kmv@yahoo.com](mailto:kc3kmv@yahoo.com)

## Uninstall AllTune2

The following removes the AllTune2 application, its AllTune2-owned Apache configuration, sudoers rules, logrotate rules, and temporary AllTune2 runtime files.

It does **not** uninstall or modify AllStarLink, Asterisk, Analog_Bridge, DVSwitch, MMDVM_Bridge, or their configuration files.

```bash
sudo bash -c '
set -euo pipefail

APP="/var/www/html/alltune2"

echo "Stopping AllTune2 native backends..."

for helper in \
    "$APP/bmtd/alltune2-bmtd-helper.sh" \
    "$APP/tgif/alltune2-tgifd-helper.sh" \
    "$APP/m17d/alltune2-m17d-helper.sh" \
    "$APP/ipsc3/alltune2-ipsc3d-helper.sh"
do
    if [ -x "$helper" ]; then
        "$helper" stop >/dev/null 2>&1 || true
    fi
done

echo "Removing AllTune2 Apache configuration..."

if command -v a2disconf >/dev/null 2>&1; then
    a2disconf alltune2-security >/dev/null 2>&1 || true
    a2disconf alltune2-polling >/dev/null 2>&1 || true
fi

rm -f \
    /etc/apache2/conf-available/alltune2-security.conf \
    /etc/apache2/conf-available/alltune2-polling.conf \
    /etc/apache2/conf-enabled/alltune2-security.conf \
    /etc/apache2/conf-enabled/alltune2-polling.conf

echo "Removing AllTune2 sudoers and logrotate rules..."

rm -f \
    /etc/sudoers.d/alltune2-asterisk \
    /etc/sudoers.d/alltune2-bmtd \
    /etc/sudoers.d/alltune2-tgifd \
    /etc/sudoers.d/alltune2-m17d \
    /etc/sudoers.d/alltune2-ipsc3d \
    /etc/sudoers.d/alltune2-mmdvm-bridge \
    /etc/sudoers.d/alltune2-asterisk-service \
    /etc/sudoers.d/alltune2-ysfgateway \
    /etc/logrotate.d/alltune2-bmtd \
    /etc/logrotate.d/alltune2-tgifd \
    /etc/logrotate.d/alltune2-m17d \
    /etc/logrotate.d/alltune2-ipsc3d

echo "Removing AllTune2 runtime files..."

rm -f \
    /run/alltune2-m17-ready \
    /run/alltune2-m17-retune \
    /run/alltune2-m17-retune-ack \
    /run/alltune2-m17d.state \
    /tmp/alltune2-setup-command-output.log

echo "Removing AllTune2 application..."
rm -rf -- "$APP"

if command -v apache2ctl >/dev/null 2>&1; then
    apache2ctl configtest
fi

if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet apache2; then
    systemctl reload apache2
fi

echo
echo "AllTune2 has been removed."
echo "AllStarLink, Asterisk, Analog_Bridge, DVSwitch, and MMDVM_Bridge were left intact."
'
```
