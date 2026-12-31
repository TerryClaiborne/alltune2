# AllTune2 Configuration Guide

[Back to README](../README.md)

Use this guide when setting up a network or checking its settings. **Setup creates missing private files and preserves your existing settings on updates.** Do not copy the example values over a working configuration.

All configuration files are under `/var/www/html/alltune2`. Open the file for the network you want, for example:

```bash
sudo nano /var/www/html/alltune2/ysfd/config/ysfd.ini
```

Replace only your own callsign, IDs, passwords and network settings. Disconnect that network before editing; reconnect afterward. In nano, press **Ctrl+O**, Enter, then **Ctrl+X** to save and exit.

| Network | Configuration file |
|---|---|
| Main settings | `config.ini` |
| BrandMeister | `bmtd/config/bmtd.ini` |
| TGIF | `tgif/config/tgifd.ini` |
| M17 | `m17d/config/m17d.ini` |
| IPSC3 | `ipsc3/config/ipsc3d.ini` |
| P25 | `p25d/config/p25d.ini` |
| NXDN | `nxdnd/config/nxdnd.ini` |
| YSF / FCS | `ysfd/config/ysfd.ini` |
| D-Star | `dstard/config/dstard.ini` |

## Audio settings

All eight digital backends use `[native_audio]` settings. Setup uses your existing verified ASL3 audio endpoint; the ports shown in the examples below are **examples, not a reason to change working ports**.

| Setting | Purpose |
|---|---|
| `usrp_host`, `usrp_listen_port`, `usrp_send_port` | Connection to your ASL3 private audio endpoint. |
| `rx_gain`, `tx_gain` | Receive and transmit audio levels. |
| `receive_only` | Set `false` for two-way operation where supported. |
| `agc_enabled` | Automatic receive volume leveling. |
| Other AGC and timing settings | Leave at their supplied values unless you are troubleshooting. |

**RX** means audio from the network to AllStar; **TX** means audio from AllStar to the network. Only change gains when you need to adjust levels.

## 1. Main settings — `config.ini`

**File:** `/var/www/html/alltune2/config.ini`

`MYNODE` is your main AllStarLink node. `DVSWITCH_NODE` is the historical name for your **private audio node**; it does not mean you must install DVSwitch. Enter your own BrandMeister and TGIF credentials. Set `DSTAR_ENABLED`, `P25_ENABLED` or `NXDN_ENABLED` to `1` after configuring those networks. Use the setup password command, not the hash field, to set web login.

Example ([annotated template](../config.ini.example)):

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

**File:** `/var/www/html/alltune2/bmtd/config/bmtd.ini`

Use your BrandMeister callsign, base DMR ID, assigned hotspot ID and **Hotspot Security password**. The private node numbers must match `config.ini`. Select your talkgroup in the dashboard.

Example ([annotated template](../bmtd/config/bmtd.ini.example)):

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

## 3. TGIF — `tgifd.ini`

**File:** `/var/www/html/alltune2/tgif/config/tgifd.ini`

Use your TGIF callsign, base DMR ID, assigned **TGIF hotspot ID** and **Hotspot Security Key**, not your website password. The TGIF hotspot ID may differ from your BrandMeister ID; use your actual value. Keep `startup_tg` and the `StartRef` value in `options` consistent. The semicolon inside `options` is part of its value.

**What `+1` means:** If the BrandMeister hotspot ID is `123456711`, adding 1 makes the TGIF ID `123456712`. If the BrandMeister ID is `123456712` instead, adding 1 makes `123456713`. **It means add one to the actual number, not always use a `12` suffix.** These are examples; use your assigned TGIF hotspot ID if it differs.

Example ([annotated template](../tgif/config/tgifd.ini.example)):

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

## 4. M17 — `m17d.ini`

**File:** `/var/www/html/alltune2/m17d/config/m17d.ini`

Enter your callsign and the node numbers from `config.ini`. Reflectors and modules are chosen from the dashboard. M17D also accepts URF and VEX reflector designators from the official M17 Project directory. Examples: `M17-432 H`, `URF307 A`, `URF587 C`, `VEXJET A`; use `M17-M17#` for the existing Parrot test. Choose a module supported by the reflector operator, especially when the directory does not advertise modules. The current backend requires an IPv4-capable endpoint; manual hostnames and IPv6-only reflectors are not supported. M17 uses its own native audio settings; keep the supplied audio/AGC settings unless you need to adjust levels. M17-to-DMR cross-mode operation is not supported.

Example ([annotated template](../m17d/config/m17d.ini.example)):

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

## 5. IPSC3 — `ipsc3d.ini`

**File:** `/var/www/html/alltune2/ipsc3/config/ipsc3d.ini`

Use your callsign, base DMR ID and separate IPSC3 hotspot/repeater ID. Select the server in `[ipsc3] server` and provide that server's security key in its `[server_*]` profile. Leave network timing and control settings alone unless troubleshooting.

Example ([annotated template](../ipsc3/config/ipsc3d.ini.example)):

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

## 6. P25 — `p25d.ini`

**File:** `/var/www/html/alltune2/p25d/config/p25d.ini`

Enter your callsign and registered DMR/source ID. The dashboard normally chooses the reflector and talkgroup. `receive_only=false` allows normal two-way operation.

Example ([annotated template](../p25d/config/p25d.ini.example)):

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

## 7. NXDN — `nxdnd.ini`

**File:** `/var/www/html/alltune2/nxdnd/config/nxdnd.ini`

Enter your callsign and registered NXDN source ID (1–65519); `12345` below is only a placeholder. The dashboard normally chooses the reflector and talkgroup. `receive_only=false` allows normal two-way operation.

Example ([annotated template](../nxdnd/config/nxdnd.ini.example)):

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

## 8. YSF / FCS — `ysfd.ini`

**File:** `/var/www/html/alltune2/ysfd/config/ysfd.ini`

For ordinary YSF, enter your callsign and choose the room in AllTune2. For **FCS**, enter your actual registered DMR subscriber ID, station frequencies in Hz and a six-character uppercase Maidenhead grid. The example frequencies and locator are **editable informational defaults**; they do not tune your radio or identify your location. Standard YSF does not use these FCS fields. The current FCS protocol supports callsigns up to six characters.

Example ([annotated template](../ysfd/config/ysfd.ini.example)):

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

## 9. D-Star — `dstard.ini`

**File:** `/var/www/html/alltune2/dstard/config/dstard.ini`

Enter your callsign and choose a REF, XRF, DCS or XLX reflector and module in AllTune2. DPlus may require D-Star registration. `receive_only=false` allows normal two-way operation.

Example ([annotated template](../dstard/config/dstard.ini.example)):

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

## Reflector choices and host lists

Use the dashboard to choose a reflector or room. For D-Star, example formats include `REF030EL` (DPlus), `XRF208CL` (DExtra), `DCS208CL` (DCS) and `XLX208CL:DPLUS` (XLX using DPlus). Use a protocol that your reflector supports.

Setup maintains the P25, NXDN, YSF, FCS and D-Star host lists and normally schedules updates. It uses valid local lists first, preserving local overrides and the last working copy. A system without existing lists may need an appropriate HTTPS mirror for some directories. Missing optional directories do not prevent normal installation or updating.

If needed, refresh manually:

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --update-hostfiles
```

If DVSwitch is not installed and you need reflector lists, use an HTTPS mirror that you are authorized to use. For a one-time download, use `--update-hostfiles --mirror` followed by the mirror base URL after setup. If the mirror operator permits scheduled downloads, use `--host-mirror` followed by the URL during first-time setup, or `--enable-host-updates` followed by the URL on an existing installation. These options also configure the scheduled refresh source.

To turn automatic host-list refresh back on or turn it off (without deleting cached lists):

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --enable-host-updates
sudo /var/www/html/alltune2/setup_alltune2.sh --disable-host-updates
```

## Setup notes

- **First install or repair:** Run `sudo /var/www/html/alltune2/setup_alltune2.sh`. For the traditional update, use `git pull origin main` in `/var/www/html/alltune2`, then run normal setup as shown in the README. The optional protected update is described below.
- **Existing ASL3 node:** Setup reads the existing `rpt.conf` and included configuration files to verify your private audio endpoint. It accommodates repeated unrelated sections (for example, custom function definitions), inherited templates and supported local node-route syntax. It never changes ASL3 configuration or restarts Asterisk. A missing or genuinely conflicting audio endpoint still prevents setup from proceeding.
- **Private INI preservation:** Already-valid configuration files are retained byte-for-byte when no migration is needed. Older files may still require migration or missing defaults.
- **Updating and recovery:** Close AllTune2 dashboards and disconnect active AllTune2 digital connections before setup. Unrelated AllStarLink connections can remain connected. Use the normal Git pull followed by setup to obtain the current installer. Normal setup can recover recognized interrupted prepared installations; retain any reported recovery directory if setup fails.
- **Older DVSwitch systems:** If verified `analog_bridge.service` owns the private audio port, setup may stop and disable that service after checking systemd dependencies. It does not automatically retire the other three legacy DVSwitch services. If another program still uses Analog Bridge, check that dependency **before updating**. AllTune2 does not uninstall DVSwitch or edit its configuration.
- **If installation fails:** Save the error and protected recovery directory printed by setup; do not repeatedly rerun a failed installation.

### Optional protected Git update

The normal update procedure remains `sudo git pull origin main` followed by `sudo ./setup_alltune2.sh` in the application directory. Use this on the normal `main` checkout. Keep a complete backup including `.git` before a traditional pull if you need to restore the exact pre-pull installation. The installer cannot undo an earlier pull automatically.

This is an **optional alternative**, not a required change to the normal installation or update procedure. Disconnect active AllTune2 digital connections and close the dashboard before running it. If your installed installer supports the option, run:

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --update
```

Do not run a separate `git pull` first. This option requires the `main` branch and stages the Git update before activating it, allowing transaction rollback to restore the pre-update Git revision. With the traditional procedure, setup can restore the pre-setup application, but cannot automatically undo a pull performed before it started.

If Git refuses an update because of local changes, do not reset your live checkout or discard Favorites; retain the error and review the affected paths. Existing release tags are independent of these update commands; neither procedure requires deleting tags. A checkout pinned to a tag can run normal setup to install or repair that selected release.

### Optional use with older installers

<details>
<summary>One-time protected update for an older installer</summary>

Use this only if you specifically want the protected update option and your installed setup does not recognize `--update`. The traditional update procedure remains available; this is not a required migration. It runs the current installer from a protected temporary Git checkout, without replacing the installed application first. Close the dashboard and disconnect active AllTune2 digital connections before running it.

```bash
sudo bash <<'ALLTUNE2_UPDATE'
set -euo pipefail
umask 077
install -d -m 0700 /var/backups/alltune2
work=$(mktemp -d /var/backups/alltune2/UPDATE-BOOTSTRAP-XXXXXXXX)
git clone --quiet --branch main --single-branch https://github.com/TerryClaiborne/alltune2.git "$work/repo"
if "$work/repo/setup_alltune2.sh" --update; then
    rm -rf -- "$work"
else
    printf 'Protected update checkout retained: %s\n' "$work/repo" >&2
    exit 1
fi
ALLTUNE2_UPDATE
```

If setup reports a failure, keep the reported protected checkout and correct the reported cause before rerunning its `setup_alltune2.sh --update`. The protected update also preserves edited Favorites from older releases that tracked that file in Git. Do not reset the live repository to resolve a Favorites conflict.

</details>

### Very long M17 transmissions

If audio stops during an unusually long M17 transmission, an existing ASL3 transmit timeout (`totime`) may be involved. Review your station's ASL3 settings and transmitter safety limits separately. The AllTune2 installer never changes them.

The supplied binaries support ARM64 and AMD64. Consult the corresponding GitHub release notes for the specific installation scenarios tested.
