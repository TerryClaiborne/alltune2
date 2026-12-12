# AllTune2 Configuration Guide

[Back to AllTune2](../README.md)

Live configuration lives under `/var/www/html/alltune2`. Replace example values with your own callsign, node numbers, IDs and credentials. The installer creates missing private files and retains existing settings. Edit the live `.ini` files, not the `.ini.example` files.

Disconnect the active network before editing. In nano, press Ctrl+O, Enter, then Ctrl+X to save and exit. Reconnect to use the new settings.

| File | Purpose | Example file |
|---|---|---|
| `config.ini` | Main and private AllStar nodes, login and network enable settings | [`config.ini.example`](../config.ini.example) |
| `bmtd/config/bmtd.ini` | BrandMeister identity, password and audio | [`bmtd.ini.example`](../bmtd/config/bmtd.ini.example) |
| `tgif/config/tgifd.ini` | TGIF identity, security key and audio | [`tgifd.ini.example`](../tgif/config/tgifd.ini.example) |
| `m17d/config/m17d.ini` | M17 callsign, private node and audio | [`m17d.ini.example`](../m17d/config/m17d.ini.example) |
| `ipsc3/config/ipsc3d.ini` | IPSC3 identity, server profiles and audio | [`ipsc3d.ini.example`](../ipsc3/config/ipsc3d.ini.example) |
| `p25d/config/p25d.ini` | P25 identity, reflector and audio | [`p25d.ini.example`](../p25d/config/p25d.ini.example) |
| `nxdnd/config/nxdnd.ini` | NXDN identity, reflector and audio | [`nxdnd.ini.example`](../nxdnd/config/nxdnd.ini.example) |
| `ysfd/config/ysfd.ini` | YSF/FCS callsign, FCS station information and audio | [`ysfd.ini.example`](../ysfd/config/ysfd.ini.example) |
| `dstard/config/dstard.ini` | D-Star callsign, reflector and audio | [`dstard.ini.example`](../dstard/config/dstard.ini.example) |

The complete examples below contain the same settings and values as the release templates, without their comment lines. Keep the installer-selected private node and USRP ports. Do not paste placeholders over a working configuration.

## Native audio and AGC

All eight digital networks use native audio. The supplied gain values are starting points; adjust them for your own radio and audio levels. RX is network-to-AllStar audio, and TX is AllStar-to-network audio. `1.0` is unity gain.

| Setting in `[native_audio]` | Meaning |
|---|---|
| `enabled` | Keep `true` where this setting exists |
| `usrp_host` | Local Asterisk audio address, normally `127.0.0.1` |
| `usrp_listen_port` / `usrp_send_port` | Must match the private node's USRP ports |
| `receive_only` | `false` for transmit and receive; `true` for receive only (where present) |
| `rx_gain` / `tx_gain` | Receive and transmit audio levels |
| `limiter` | Peak limiter (where present) |
| `agc_enabled` | Automatic receive-level balancing |
| `agc_target_rms` | Target receive audio level |
| `agc_min_gain` / `agc_max_gain` | Minimum and maximum automatic gain |
| `agc_attack_ms` / `agc_release_ms` | AGC response and recovery time in milliseconds |
| `agc_noise_gate_rms` | Noise gate threshold |
| `agc_peak_limit` | Maximum AGC output peak |
| `rx_playout_delay_ms` / `rx_end_hold_ms` | IPSC3 receive buffer and end-of-transmission hold, in milliseconds |

## 1. Main settings — `config.ini`

File: `/var/www/html/alltune2/config.ini`

```bash
sudo nano /var/www/html/alltune2/config.ini
```

| Setting | Meaning |
|---|---|
| `MYNODE` | Your main AllStarLink node |
| `DVSWITCH_NODE` | Your private digital-audio node; this historical name does not require DVSwitch |
| `BM_SelfcarePassword` | BrandMeister hotspot password |
| `TGIF_HotspotSecurityKey` | TGIF hotspot security key |
| `DSTAR_ENABLED / P25_ENABLED / NXDN_ENABLED` | Set the corresponding flag to `1` when configured |
| `ALLTUNE2_AUTH_ENABLED` | `1` enables login; `0` disables it |
| `ALLTUNE2_ADMIN_USER` | Administrator username |
| `ALLTUNE2_ADMIN_PASSWORD_HASH` | Created by the password command; never enter plaintext |

Complete example ([view annotated template](../config.ini.example)):

```ini
MYNODE="YOUR NODE"
DVSWITCH_NODE="YOUR PRIVATE NODE"
BM_SelfcarePassword="CHANGE_ME"
TGIF_HotspotSecurityKey="CHANGE_ME"
DSTAR_ENABLED=0
P25_ENABLED=0
NXDN_ENABLED=0
ALLTUNE2_AUTH_ENABLED=0
ALLTUNE2_ADMIN_USER="admin"
ALLTUNE2_ADMIN_PASSWORD_HASH=""
```

## 2. BrandMeister — `bmtd.ini`

File: `/var/www/html/alltune2/bmtd/config/bmtd.ini`

```bash
sudo nano /var/www/html/alltune2/bmtd/config/bmtd.ini
```

| Section | Setting | Purpose / example |
|---|---|---|
| `[brandmeister]` | `host / port` | BrandMeister master; e.g. `3104.repeater.net:54006` |
| `[brandmeister]` | `password` | Your BrandMeister Hotspot Security / SelfCare password |
| `[identity]` | `dmr_id` | Your base DMR ID |
| `[identity]` | `hotspot_radio_id` | Your BrandMeister hotspot ID |
| `[identity]` | `callsign` | Your callsign |
| `[private_node]` | `mynode / private_node` | Must match `config.ini` |
| `[private_node]` | `autoload_mode` | Normally `transceive` |

Complete example ([view annotated template](../bmtd/config/bmtd.ini.example)):

```ini
[general]
log_file=/var/www/html/alltune2/logs/bmtd.log

[brandmeister]
host=3104.repeater.net
port=54006
password=YOUR_BRANDMEISTER_HOTSPOT_PASSWORD

[identity]
dmr_id=YOUR_DMR_ID
hotspot_radio_id=YOUR_BM_HOTSPOT_ID
callsign=YOUR_CALLSIGN

[behavior]
startup_tg=0
keepalive_seconds=5
rx_idle_end_ms=1500
reconnect_delay_seconds=3
max_missed=3

[private_node]
enabled=true
mynode="YOUR_ALLSTAR_NODE"
private_node=YOUR_PRIVATE_NODE
autoload_mode=transceive

[control]
rx_port=31103

[native_audio]
enabled=true
usrp_host=127.0.0.1
usrp_listen_port=34001
usrp_send_port=32001
rx_gain=3.0
tx_gain=0.5
limiter=32700
agc_enabled=true
agc_target_rms=4500
agc_min_gain=0.25
agc_max_gain=4.0
agc_attack_ms=60
agc_release_ms=500
agc_noise_gate_rms=250
agc_peak_limit=22000
```

**BrandMeister hotspot ID:** Use the hotspot ID configured for your BrandMeister connection, not your TGIF hotspot ID.

## 3. TGIF — `tgifd.ini`

File: `/var/www/html/alltune2/tgif/config/tgifd.ini`

```bash
sudo nano /var/www/html/alltune2/tgif/config/tgifd.ini
```

| Section | Setting | Purpose / example |
|---|---|---|
| `[identity]` | `callsign` | Your callsign |
| `[identity]` | `dmr_id` | Your base DMR ID |
| `[identity]` | `hotspot_radio_id` | Your TGIF hotspot ID, often BrandMeister hotspot ID + 1 |
| `[tgif]` | `host / port` | TGIF server; supplied example `tgif.network:62031` |
| `[tgif]` | `security_key` | TGIF Hotspot Security Key, not website password |
| `[tgif]` | `startup_tg / options` | Initial talkgroup and matching StartRef value |
| `[private_node]` | `mynode / private_node` | Must match `config.ini` |
| `[private_node]` | `autoload_mode` | Normally `transceive` |

Complete example ([view annotated template](../tgif/config/tgifd.ini.example)):

```ini
[general]
log_file=/var/www/html/alltune2/logs/tgifd.log

[identity]
callsign=YOUR_CALLSIGN
dmr_id=YOUR_GATEWAY_DMR_ID
hotspot_radio_id=YOUR_HOTSPOT_ID_PLUS_1

[tgif]
host=tgif.network
port=62031
security_key="YOUR_TGIF_SECURITY_KEY"
startup_tg=9990
options=StartRef=9990;RelinkTime=60

[behavior]
receive_timeout_ms=1000
handshake_timeout_seconds=5
rx_idle_end_ms=1500
keepalive_seconds=5
protocol_assert_seconds=30
soft_refresh_trigger_missed=2
max_missed=5
reconnect_delay_seconds=5

[network]
local_bind_port=0

[private_node]
enabled=true
mynode="YOUR_ALLSTAR_NODE"
private_node=YOUR_PRIVATE_NODE
autoload_mode=transceive

[control]
rx_port=31103
inbound_slot=2

[native_audio]
enabled=true
usrp_host=127.0.0.1
usrp_listen_port=34001
usrp_send_port=32001
rx_gain=3.0
tx_gain=0.5
limiter=32700
agc_enabled=true
agc_target_rms=4500
agc_min_gain=0.25
agc_max_gain=4.0
agc_attack_ms=60
agc_release_ms=500
agc_noise_gate_rms=250
agc_peak_limit=22000
```

**TGIF hotspot ID:** Often the BrandMeister hotspot ID + 1. Use your actual assigned ID. Keep `startup_tg` and `StartRef` in `options` consistent. The semicolon in `StartRef=9990;RelinkTime=60` is part of the value.

## 4. M17 — `m17d.ini`

File: `/var/www/html/alltune2/m17d/config/m17d.ini`

```bash
sudo nano /var/www/html/alltune2/m17d/config/m17d.ini
```

| Section | Setting | Purpose / example |
|---|---|---|
| `[identity]` | `callsign` | Your callsign |
| `[private_node]` | `mynode / private_node` | Must match `config.ini` |
| `[logging]` | `log_file` | M17D log file |
| `[logging]` | `packet_debug` | Normally `false` |

Complete example ([view annotated template](../m17d/config/m17d.ini.example)):

```ini
[identity]
callsign=YOUR_CALLSIGN

[private_node]
mynode=YOUR_ALLSTAR_NODE
private_node=YOUR_PRIVATE_NODE

[native_audio]
enabled=true
usrp_host=127.0.0.1
usrp_listen_port=34001
usrp_send_port=32001
rx_gain=3.0
tx_gain=1.00
limiter=32700
agc_enabled=true
agc_target_rms=4500
agc_min_gain=0.25
agc_max_gain=4.0
agc_attack_ms=60
agc_release_ms=500
agc_noise_gate_rms=250
agc_peak_limit=22000

[logging]
log_file=/var/www/html/alltune2/logs/m17d.log
packet_debug=false
```

**Note:** AllTune2 supports native M17 operation. M17-DMR cross-mode operation is not supported.

## 5. IPSC3 — `ipsc3d.ini`

File: `/var/www/html/alltune2/ipsc3/config/ipsc3d.ini`

```bash
sudo nano /var/www/html/alltune2/ipsc3/config/ipsc3d.ini
```

| Section | Setting | Purpose / example |
|---|---|---|
| `[identity]` | `callsign` | Your callsign |
| `[identity]` | `dmr_id` | Your base/gateway DMR ID |
| `[identity]` | `hotspot_radio_id` | Separate IPSC3 repeater/hotspot ID |
| `[ipsc3]` | `server` | Selects the server profile, e.g. `us` |
| `[ipsc3]` | `host / port` | Active server address and port |
| `[ipsc3]` | `security_key` | IPSC3 network security key |
| `[ipsc3]` | `startup_tg / default_slot` | Initial talkgroup and default time slot |
| `[server_*]` | `host / port / security_key` | Settings for the corresponding server profile |
| `[private_node]` | `mynode / private_node` | Must match `config.ini` |
| `[private_node]` | `autoload_mode` | Normally `transceive` |

Complete example ([view annotated template](../ipsc3/config/ipsc3d.ini.example)):

```ini
[general]
log_file=/var/www/html/alltune2/logs/ipsc3d.log

[logging]
packet_debug=false

[identity]
callsign=YOUR_CALLSIGN
dmr_id=YOUR_DMR_ID
hotspot_radio_id=YOUR_HOTSPOT_ID

[ipsc3]
host=us.ipsc3.net
port=55555
security_key=PASSWORD
startup_tg=777
default_slot=1
options=
server=us

[behavior]
receive_timeout_ms=1000
keepalive_seconds=5
protocol_assert_seconds=30
soft_refresh_trigger_missed=2
max_missed=5
reconnect_delay_seconds=5
rx_idle_end_ms=1800

[network]
local_bind_port=0

[private_node]
enabled=true
mynode=YOUR_ALLSTAR_NODE
private_node=YOUR_PRIVATE_NODE
autoload_mode=transceive

[server_us]
label=US IPSC3
host=us.ipsc3.net
port=55555
security_key=PASSWORD

[server_vk]
label=VKDMR Australia
host=ipsc3.vkdmr.com
port=55555
security_key=PASSWORD

[server_freedmr_uk]
label=FreeDMR UK
host=ipsc3.freedmr.uk
port=55555
security_key=PASSWORD

[server_uk]
label=UK IPSC3
host=uk.ipsc3.net
port=55555
security_key=PASSWORD

[server_nz]
label=New Zealand IPSC3
host=zl.ipsc3.net
port=55555
security_key=PASSWORD

[control]
rx_port=31103

[native_audio]
enabled=true
usrp_host=127.0.0.1
usrp_listen_port=34001
usrp_send_port=32001
rx_gain=6.0
tx_gain=0.5
limiter=32700
agc_enabled=true
agc_target_rms=4500
agc_min_gain=0.25
agc_max_gain=4.0
agc_attack_ms=60
agc_release_ms=500
agc_noise_gate_rms=250
agc_peak_limit=22000
rx_playout_delay_ms=120
rx_end_hold_ms=180
```

Keep the base DMR ID and hotspot ID separate. Select the server profile you use and enter its security key. Leave timing and control settings at their supplied values unless troubleshooting.

## 6. P25 — `p25d.ini`

File: `/var/www/html/alltune2/p25d/config/p25d.ini`

```bash
sudo nano /var/www/html/alltune2/p25d/config/p25d.ini
```

| Section | Setting | Purpose / example |
|---|---|---|
| `[identity]` | `callsign` | Your callsign |
| `[identity]` | `source_id` | Your registered source ID |
| `[p25]` | `mode` | `reflector` for normal use; `local_parrot` for the local TG10 test |
| `[p25]` | `host / port / talkgroup` | Reflector destination, normally selected from the dashboard |

Complete example ([view annotated template](../p25d/config/p25d.ini.example)):

```ini
[identity]
callsign=YOUR_CALLSIGN
source_id=YOUR_DMR_ID

[p25]
mode=reflector
host=YOUR_REFLECTOR_HOST
port=41000
talkgroup=YOUR_TALKGROUP

[native_audio]
usrp_host=127.0.0.1
usrp_listen_port=34001
usrp_send_port=32001
receive_only=false
rx_gain=6.0
tx_gain=0.5
agc_enabled=true
agc_target_rms=4500
agc_min_gain=0.25
agc_max_gain=8.0
agc_attack_ms=60
agc_release_ms=500
agc_noise_gate_rms=250
agc_peak_limit=22000
```

Keep `receive_only=false` for normal two-way operation. Enter your registered ID; the dashboard normally selects the reflector.

## 7. NXDN — `nxdnd.ini`

File: `/var/www/html/alltune2/nxdnd/config/nxdnd.ini`

```bash
sudo nano /var/www/html/alltune2/nxdnd/config/nxdnd.ini
```

| Section | Setting | Purpose / example |
|---|---|---|
| `[identity]` | `callsign` | Your callsign |
| `[identity]` | `source_id` | Your NXDN source ID; `12345` is an editable fallback, not a registration |
| `[nxdn]` | `mode` | `reflector` for normal use; `local_parrot` for the local TG10 test |
| `[nxdn]` | `host / port / talkgroup` | Reflector destination, normally selected from the dashboard |

Complete example ([view annotated template](../nxdnd/config/nxdnd.ini.example)):

```ini
[identity]
callsign=YOUR_CALLSIGN
source_id=12345

[nxdn]
mode=reflector
host=YOUR_REFLECTOR_HOST
port=65000
talkgroup=YOUR_TALKGROUP

[native_audio]
usrp_host=127.0.0.1
usrp_listen_port=34001
usrp_send_port=32001
receive_only=false
rx_gain=6.0
tx_gain=0.5
agc_enabled=true
agc_target_rms=4500
agc_min_gain=0.25
agc_max_gain=8.0
agc_attack_ms=60
agc_release_ms=500
agc_noise_gate_rms=250
agc_peak_limit=22000
```

Use your actual NXDN source ID (1–65519). Keep `receive_only=false` for normal two-way operation.

## 8. YSF / FCS — `ysfd.ini`

File: `/var/www/html/alltune2/ysfd/config/ysfd.ini`

```bash
sudo nano /var/www/html/alltune2/ysfd/config/ysfd.ini
```

| Section | Setting | Purpose / example |
|---|---|---|
| `[identity]` | `callsign` | Your callsign |
| `[ysf]` | `protocol` | `ysf` or `fcs`, selected by the dashboard |
| `[ysf]` | `host / port / target` | Initial stored destination (`127.0.0.1`, `42000`, `LAB`); dashboard supplies the actual destination |
| `[ysf]` | `tx_mode` | `dn` or `vw` |
| `[ysf]` | `dgid` | Digital group ID; default `0` |
| `[fcs]` | `radio_id` | Your registered seven-digit DMR subscriber ID (not a hotspot ID); setup fills it when known |
| `[fcs]` | `rx_frequency / tx_frequency` | Informational station frequencies in Hz; editable default `438800000` for both |
| `[fcs]` | `locator` | Uppercase six-character Maidenhead grid; editable generic default `EM09RT` (central US) |

Complete example ([view annotated template](../ysfd/config/ysfd.ini.example)):

```ini
[identity]
callsign=YOUR_CALLSIGN

[ysf]
protocol=ysf
host=127.0.0.1
port=42000
target=LAB
tx_mode=dn
dgid=0

[fcs]
radio_id=YOUR_DMR_ID
rx_frequency=438800000
tx_frequency=438800000
locator=EM09RT

[native_audio]
usrp_host=127.0.0.1
usrp_listen_port=34001
usrp_send_port=32001
receive_only=false
rx_gain=6.0
tx_gain=0.5
agc_enabled=true
agc_target_rms=4500
agc_min_gain=0.25
agc_max_gain=8.0
agc_attack_ms=60
agc_release_ms=500
agc_noise_gate_rms=250
agc_peak_limit=22000
```

Setup uses existing station identity and verified Asterisk audio endpoint discovery, including when DVSwitch is not installed. The USRP ports shown above are examples; your existing verified endpoint may differ. The dashboard resolves each YSF or FCS destination at connection time. `127.0.0.1` and `LAB` are initial stored values, not a reflector to connect to.

**FCS only:** Setup fills the registered DMR subscriber ID when it can verify it. If it remains unconfigured, enter your own ID before using FCS. There is no separate FCS ID to obtain and no physical radio is required. Setup initializes missing, blank and recognized old frequency/grid placeholders; valid existing custom values are retained. The two `438800000` Hz (438.8 MHz) defaults are informational and do not tune a radio. `EM09RT` is a generic central-US location, not your actual station location. Change those three fields to your own station information as appropriate. Find your six-character Maidenhead locator using the [interactive grid map](https://k7fry.com/grid/) and enter it in uppercase. Disconnect the network before editing and preserve a private backup of your INI. The current FCS protocol implementation accepts callsigns of up to six characters; longer callsigns remain usable with standard YSF. Setup preserves them and reports the FCS limitation. Standard YSF does not use the FCS fields. Keep `receive_only=false` for normal two-way operation.

## 9. D-Star — `dstard.ini`

File: `/var/www/html/alltune2/dstard/config/dstard.ini`

```bash
sudo nano /var/www/html/alltune2/dstard/config/dstard.ini
```

| Section | Setting | Purpose / example |
|---|---|---|
| `[identity]` | `callsign` | Your callsign |
| `[dstar]` | `protocol` | DPlus, DExtra or DCS transport |
| `[dstar]` | `target` | Reflector and module, e.g. `REF030EL` |
| `[dstar]` | `host / port` | Reflector address and port, normally selected by the dashboard |

Complete example ([view annotated template](../dstard/config/dstard.ini.example)):

```ini
[identity]
callsign=YOUR_CALLSIGN

[dstar]
protocol=dplus
target=REF030EL
host=YOUR_REFLECTOR_HOST
port=20001

[native_audio]
usrp_host=127.0.0.1
usrp_listen_port=34001
usrp_send_port=32001
receive_only=false
rx_gain=3.0
tx_gain=1.0
agc_enabled=true
agc_target_rms=4500
agc_min_gain=0.25
agc_max_gain=8.0
agc_attack_ms=60
agc_release_ms=500
agc_noise_gate_rms=250
agc_peak_limit=22000
```

DPlus may require D-Star registration. See [D-Star targets](#d-star-targets). Keep `receive_only=false` for normal two-way operation.

## M17 Reflectors and AllStar Transmit Timeouts

Some M17 reflectors carrying extended or bridged transmissions (such as M17-JET E) may exceed the default AllStar three-minute transmit timeout. Received audio may stop even though AllTune2 remains connected to the reflector.

If this occurs, back up `/etc/asterisk/rpt.conf` and adjust `totime` (in milliseconds) under your **main AllStar radio node** section, not the private digital-audio node or shared node template.

| Setting | Timeout |
|---|---|
| `totime = 180000` | 3 minutes (default) |
| `totime = 600000` | 10 minutes |
| `totime = 900000` | 15 minutes |

Disconnect active links when safe and restart Asterisk to apply the change:

```bash
sudo systemctl restart asterisk
```

**Note:** Increase the timeout only as necessary and within the safe operating limits of your transmitter. This is an AllStar transmit timeout, not an M17 reflector connection timeout.

## D-Star targets

| Example | Protocol |
|---|---|
| `REF030EL` | DPlus |
| `XRF208CL` | DExtra |
| `DCS208CL` | DCS |
| `XLX208CL:DPLUS` | XLX using DPlus |
| `XLX208CL:DEXTRA` | XLX using DExtra |
| `XLX208CL:DCS` | XLX using DCS |

A plain XLX target requires an unambiguous host and protocol. Confirm the reflector's supported protocol and module.

## Host-list management

Host lists are stored in `p25d/hostfiles/`, `nxdnd/hostfiles/`, `ysfd/hostfiles/` and `dstard/hostfiles/`. Setup prioritizes valid existing DVSwitch host lists and schedules a daily refresh. An authorized HTTPS source provides independent fallback acquisition. Local overrides and the last valid lists are preserved. A missing list may prevent reflector lookup.

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --update-hostfiles
```

For an authorized HTTPS mirror, replace `HTTPS_BASE` with the distribution URL:

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --update-hostfiles --mirror HTTPS_BASE
sudo /var/www/html/alltune2/setup_alltune2.sh --enable-host-updates HTTPS_BASE
```

The mirror can provide `P25Hosts.txt`, `NXDNHosts.txt`, `YSFHosts.txt`, `FCSRooms.txt`, `DPlus_Hosts.txt`, `DExtra_Hosts.txt` and `DCS_Hosts.txt`. DroidStar-style names `FCSHosts.txt`, `dplus.txt`, `dextra.txt` and `dcs.txt` are also supported. Obtain permission before using a third-party service for recurring downloads. No third-party mirror is enabled automatically. An FCS snapshot may bootstrap a missing FCS list; it is not a live registry.

To schedule local updates or reuse your configured source, or disable the schedule:

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --enable-host-updates
sudo /var/www/html/alltune2/setup_alltune2.sh --disable-host-updates
```

## Setup notes

- Review the required station IDs and passwords before using each network. FCS frequency and locator defaults are initialized by setup and can be customized; standard YSF does not use those fields.
- A fresh installation alongside existing DVSwitch may require `--retire-legacy`. Use this only when the bridge services have no other clients. Existing legacy software and configuration are retained.
- For ambiguous private-node settings, review `--plan-native-asterisk`. The explicit `--create-private NODE BACKEND_PORT ASTERISK_PORT` option requires an unused local node and verified ports.
- Use `--host-mirror HTTPS_BASE` at setup to select an authorized host-list mirror.
- For detailed installer output, use `sudo INSTALLER_MODE=verbose /var/www/html/alltune2/setup_alltune2.sh`. Keep the protected recovery path printed if setup stops with an error.

ARM64 upgrade, fresh application installation and restoration have been tested on existing ASL3 systems. AMD64 executables are included but live AMD64 installation and a clean ASL3 system without a previous DVSwitch installation have not been hardware-tested.
