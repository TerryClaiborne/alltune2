# AllTune2

### One dashboard for AllStarLink 3 and your digital networks

AllTune2 is a browser-based radio control center for **Debian 13 (ASL3)** on **ARM64/aarch64** (including compatible Raspberry Pi systems) and **AMD64/x86_64**. It lets you manage BrandMeister, TGIF, M17, IPSC3, YSF, D-Star, P25, NXDN, AllStarLink, and EchoLink from one place, with saved Favorites, Live Status, spoken audio alerts, and Local Monitor / Transceive controls. Native network connections, talkgroup changes and switching between networks have been streamlined for more responsive operation.

**AllTune2 does not replace AllStarLink, Asterisk, or your existing DVSwitch installation.** BrandMeister uses the native **BMTD** backend, TGIF uses the native **TGIFD** backend, M17 uses the native **M17D** backend, and IPSC3 uses the native **IPSC3D** backend. **BMTD, TGIFD, and IPSC3D use the native vocoder/audio path and do not use MMDVM_Bridge, Analog_Bridge, or md380-emu for their DMR audio.** YSF, D-Star, P25, and NXDN still depend on your already-working DVSwitch / MMDVM_Bridge setup.

<p align="center"><a href="screenshot.png"><img src="screenshot.png" alt="AllTune2 dark dashboard" width="850"></a></p>
<p align="center"><em>Dark dashboard</em></p>

<p align="center"><a href="screenshot-light.png"><img src="screenshot-light.png" alt="AllTune2 light dashboard" width="850"></a></p>
<p align="center"><em>Light dashboard</em></p>

## Requirements

- A working **AllStarLink 3** node and a configured private digital-audio node.
- A working local AllStar/Asterisk audio path. **Analog_Bridge is still used by legacy DVSwitch modes such as YSF, D-Star, P25, and NXDN, but it is not used for BMTD/TGIFD/IPSC3D native DMR audio.**
- Apache and PHP for the web dashboard.
- For **YSF, D-Star, P25, and NXDN**, the underlying DVSwitch/MMDVM_Bridge modes must already work before you enable them in AllTune2.
- Correct BrandMeister, TGIF, and/or IPSC3 credentials for the networks you use.

Do not change a working `/opt/MMDVM_Bridge/MMDVM_Bridge.ini` `[General] Id` just because BMTD and TGIFD use separate backends. Leave the existing ID alone if YSF, D-Star, P25, or NXDN are already working.

## First-Time Installation

For a new installation, disconnect the DVSwitch private link and confirm normal audio recovery before running setup. Do not interrupt unrelated AllStar or EchoLink connections.

```bash
cd /var/www/html
sudo git clone https://github.com/TerryClaiborne/alltune2.git alltune2
cd /var/www/html/alltune2
sudo ./setup_alltune2.sh
```

The installer detects architecture and selects the matching bundled BMTD/TGIFD/M17D/IPSC3D binaries. The required native backend support is included with AllTune2. Setup creates missing local config files from examples, migrates supported older backend configs without replacing private credentials or custom values, preserves existing Favorites on updates, sets helper permissions and sudoers rules, configures Apache protections and polling-log filtering, and runs runtime checks. It may take longer on slower hardware such as a Raspberry Pi 3.

After setup, review and edit the live configuration files listed below before connecting.

## Updating an Existing Installation

Disconnect from active networks before updating.

```bash
cd /var/www/html/alltune2
sudo git pull origin main
sudo ./setup_alltune2.sh
```

After updating, refresh your browser with Ctrl+F5.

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
| `bmtd/config/bmtd.ini` | BrandMeister credentials, identity, private-node settings, native audio/AGC | `bmtd/config/bmtd.ini.example` |
| `tgif/config/tgifd.ini` | TGIF security key, identity, private-node settings, native audio/AGC | `tgif/config/tgifd.ini.example` |
| `m17d/config/m17d.ini` | M17D identity, private-node settings, native audio/AGC, logging | `m17d/config/m17d.ini.example` |
| `ipsc3/config/ipsc3d.ini` | IPSC3 credentials, identity, server selection, private-node settings, native audio/AGC | `ipsc3/config/ipsc3d.ini.example` |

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

### Native audio and AGC

BMTD, TGIFD, and IPSC3D use the native vocoder/audio path. They do **not** use MMDVM_Bridge, Analog_Bridge, or md380-emu for DMR audio. M17D also uses its own native audio configuration.

The three native DMR backends use an acknowledged, loopback-only local control protocol and direct USRP audio. They no longer implement the old TLV control or audio fallback. The existing DVSwitch infrastructure remains necessary for legacy digital modes; its configuration is not changed by this migration. During setup, the backend INI migrator preserves the control receive port, TGIF transmit slot, identities, credentials and audio settings, and backs up private INIs before removing recognized obsolete transport keys. Unknown legacy options require review rather than silent deletion.

Disconnect the active network before changing gain or AGC values, then reconnect to load the new settings. Supported gain/AGC edits do not invalidate M17 audio recovery; invalid values are rejected before a new connection takes over the audio path. The read-only compatibility records in the application's `run` directory are for status consumers such as DVSwitch Cockpit, not authority to manipulate services or private links.

The supplied `[native_audio]` gain and AGC values are tested baseline defaults, not universal values for every installation. Different radios, AllStar audio levels, interfaces, and local systems may need different `rx_gain` or `tx_gain` values. AGC is enabled by default to reduce large talker-to-talker level differences.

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
| `[native_audio]` | `enabled` | Native audio is required; keep this setting `true` |
| `[native_audio]` | `usrp_host` | Normally `127.0.0.1` |
| `[native_audio]` | `usrp_listen_port` / `usrp_send_port` | Normally `34001` / `32001` |
| `[native_audio]` | `rx_gain` | Receive level baseline; adjust for your system |
| `[native_audio]` | `tx_gain` | Transmit level baseline; adjust for your system |
| `[native_audio]` | `limiter` | Peak limiter; supplied default is `32700` |
| `[native_audio]` | `agc_enabled` | Automatic receive-level balancing; supplied default is `true` |
| `[native_audio]` | `agc_target_rms` | AGC target level; supplied default is `4500` |
| `[native_audio]` | `agc_min_gain` / `agc_max_gain` | AGC gain range; supplied defaults are `0.25` / `4.0` |
| `[native_audio]` | `agc_attack_ms` / `agc_release_ms` | AGC response timing; supplied defaults are `60` / `500` |
| `[native_audio]` | `agc_noise_gate_rms` | Noise gate threshold; supplied default is `250` |
| `[native_audio]` | `agc_peak_limit` | AGC output peak ceiling; supplied default is `22000` |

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

**BrandMeister hotspot ID:** A common example is base DMR ID `1234567` with the `11` suffix, giving hotspot ID `123456711`. Enter the hotspot ID registered for your BrandMeister connection; do not substitute your TGIF hotspot ID.

The supplied `rx_gain`, `tx_gain`, and AGC values are starting points. Keep AGC enabled unless you have a reason to disable it, and adjust the fixed gain values to suit your own AllStar/audio setup.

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
| `[native_audio]` | `enabled` | Native audio is required; keep this setting `true` |
| `[native_audio]` | `usrp_host` | Normally `127.0.0.1` |
| `[native_audio]` | `usrp_listen_port` / `usrp_send_port` | Normally `34001` / `32001` |
| `[native_audio]` | `rx_gain` | Receive level baseline; adjust for your system |
| `[native_audio]` | `tx_gain` | Transmit level baseline; adjust for your system |
| `[native_audio]` | `limiter` | Peak limiter; supplied default is `32700` |
| `[native_audio]` | `agc_enabled` | Automatic receive-level balancing; supplied default is `true` |
| `[native_audio]` | `agc_target_rms` | AGC target level; supplied default is `4500` |
| `[native_audio]` | `agc_min_gain` / `agc_max_gain` | AGC gain range; supplied defaults are `0.25` / `4.0` |
| `[native_audio]` | `agc_attack_ms` / `agc_release_ms` | AGC response timing; supplied defaults are `60` / `500` |
| `[native_audio]` | `agc_noise_gate_rms` | Noise gate threshold; supplied default is `250` |
| `[native_audio]` | `agc_peak_limit` | AGC output peak ceiling; supplied default is `22000` |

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

**TGIF hotspot ID:** In the AllTune2 example, the TGIF hotspot ID is the BrandMeister hotspot ID **+1**: base DMR ID `1234567` → BrandMeister hotspot ID `123456711` → TGIF hotspot ID `123456712`. Enter `123456712` as `hotspot_radio_id` only if that is the ID assigned or configured for your TGIF connection; otherwise use your actual TGIF hotspot ID.

When changing the startup talkgroup, keep `startup_tg` and the `StartRef` value inside `options` consistent. The supplied audio/AGC values are a baseline; adjust gain for your own system if needed.

### 4. M17 — `m17d.ini`

File: `/var/www/html/alltune2/m17d/config/m17d.ini`

The installer creates this file from the supplied example when it is missing and migrates supported older settings when necessary. Preserve the supplied structure and change only station-specific values or audio levels you intentionally want to tune.

| Section | Setting | Purpose / example |
|---|---|---|
| `[identity]` | `callsign` | Your callsign |
| `[private_node]` | `mynode` | Must match `MYNODE` in `config.ini` |
| `[private_node]` | `private_node` | Must match `DVSWITCH_NODE` in `config.ini` |
| `[native_audio]` | `enabled` | Native audio is required; keep this setting `true` |
| `[native_audio]` | `usrp_host` | Normally `127.0.0.1` |
| `[native_audio]` | `usrp_listen_port` / `usrp_send_port` | Normally `34001` / `32001` |
| `[native_audio]` | `rx_gain` | Receive level baseline; adjust for your system |
| `[native_audio]` | `tx_gain` | Transmit level baseline; adjust for your system |
| `[native_audio]` | `limiter` | Peak limiter; supplied default is `32700` |
| `[native_audio]` | `agc_enabled` | Automatic receive-level balancing; supplied default is `true` |
| `[native_audio]` | `agc_target_rms` | AGC target level; supplied default is `4500` |
| `[native_audio]` | `agc_min_gain` / `agc_max_gain` | AGC gain range; supplied defaults are `0.25` / `4.0` |
| `[native_audio]` | `agc_attack_ms` / `agc_release_ms` | AGC response timing; supplied defaults are `60` / `500` |
| `[native_audio]` | `agc_noise_gate_rms` | Noise gate threshold; supplied default is `250` |
| `[native_audio]` | `agc_peak_limit` | AGC output peak ceiling; supplied default is `22000` |
| `[logging]` | `log_file` | Production M17D log path |
| `[logging]` | `packet_debug` | Normally `false` |

Representative values:

```ini
[identity]
callsign=YOUR_CALLSIGN

[private_node]
mynode=YOUR_ALLSTAR_NODE
private_node=YOUR_DVSWITCH_NODE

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

The supplied M17 gain and AGC values are a baseline. Adjust them only if your local audio path needs a different level.

#### M17 Reflectors and AllStar Transmit Timeouts

Some M17 reflectors carrying extended or bridged transmissions (such as M17-JET E) may exceed the default AllStar three-minute transmit timeout. Received audio may stop even though AllTune2 remains connected to the reflector.

If this occurs, back up `/etc/asterisk/rpt.conf` and adjust `totime` (in milliseconds) under your **main AllStar radio node** section, not the private DVSwitch node or shared node template.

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

### 5. IPSC3 — `ipsc3d.ini`

File: `/var/www/html/alltune2/ipsc3/config/ipsc3d.ini`

The installer creates this file from the supplied example when it is missing and migrates supported older settings when necessary. Review the selected server and security key before connecting.

| Section | Setting | Purpose / example |
|---|---|---|
| `[identity]` | `callsign` | Your callsign |
| `[identity]` | `dmr_id` | Your base/gateway DMR ID |
| `[identity]` | `hotspot_radio_id` | Separate repeater/hotspot ID used by IPSC3D |
| `[ipsc3]` | `server` | Selects one of the supplied server sections, e.g. `us` |
| `[ipsc3]` | `host` / `port` | Active IPSC3 server address and port |
| `[ipsc3]` | `security_key` | IPSC3 network security key |
| `[ipsc3]` | `startup_tg` | Initial talkgroup, e.g. `777` |
| `[ipsc3]` | `default_slot` | Default slot used by IPSC3D |
| `[behavior]` | `keepalive_seconds` | IPSC3 network keepalive interval; supplied default is `5` seconds |
| `[behavior]` | `rx_idle_end_ms` | Failsafe RX timeout when a stream disappears without a normal end; supplied default is `1800` ms |
| `[private_node]` | `mynode` / `private_node` | Must match `config.ini` |
| `[private_node]` | `autoload_mode` | Normally `transceive` |
| `[native_audio]` | `enabled` | Native audio is required; keep this setting `true` |
| `[native_audio]` | `usrp_host` | Normally `127.0.0.1` |
| `[native_audio]` | `usrp_listen_port` / `usrp_send_port` | Normally `34001` / `32001` |
| `[native_audio]` | `rx_gain` | Receive level baseline; adjust for your system |
| `[native_audio]` | `tx_gain` | Transmit level baseline; adjust for your system |
| `[native_audio]` | `limiter` | Peak limiter; supplied default is `32700` |
| `[native_audio]` | `rx_playout_delay_ms` | Initial receive playout buffer used to smooth network burst timing; supplied default is `120` ms |
| `[native_audio]` | `rx_end_hold_ms` | Brief keyed hold after receive end while queued audio drains; supplied default is `180` ms |
| `[native_audio]` | `agc_enabled` | Automatic receive-level balancing; supplied default is `true` |
| `[native_audio]` | `agc_target_rms` | AGC target level; supplied default is `4500` |
| `[native_audio]` | `agc_min_gain` / `agc_max_gain` | AGC gain range; supplied defaults are `0.25` / `4.0` |
| `[native_audio]` | `agc_attack_ms` / `agc_release_ms` | AGC response timing; supplied defaults are `60` / `500` |
| `[native_audio]` | `agc_noise_gate_rms` | Noise gate threshold; supplied default is `250` |
| `[native_audio]` | `agc_peak_limit` | AGC output peak ceiling; supplied default is `22000` |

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

[behavior]
keepalive_seconds=5
rx_idle_end_ms=1800

[private_node]
enabled=true
mynode=YOUR_ALLSTAR_NODE
private_node=YOUR_DVSWITCH_NODE
autoload_mode=transceive

[native_audio]
enabled=true
usrp_host=127.0.0.1
usrp_listen_port=34001
usrp_send_port=32001
rx_gain=6.0
tx_gain=0.5
limiter=32700
rx_playout_delay_ms=120
rx_end_hold_ms=180
agc_enabled=true
agc_target_rms=4500
agc_min_gain=0.25
agc_max_gain=4.0
agc_attack_ms=60
agc_release_ms=500
agc_noise_gate_rms=250
agc_peak_limit=22000
```

Keep `dmr_id` and `hotspot_radio_id` as separate values. The supplied IPSC3 audio/AGC values are the current baseline and may be adjusted for your own system if needed.

IPSC3D paces decoded receive audio at its normal 20 ms audio-frame cadence instead of sending each three-frame DMR burst to USRP all at once. `rx_playout_delay_ms` provides a small receive buffer to smooth uneven network arrival, while `rx_end_hold_ms` keeps the local receive path keyed briefly as queued audio drains before a single unkey. Increasing these values can tolerate more network jitter but also increases receive or unkey latency. `rx_idle_end_ms` is the longer failsafe used when an incoming stream disappears without a normal terminator. The 20 ms playback cadence itself is fixed and is not a configuration setting.

### Backends and architectures

AllTune2 includes compiled backend binaries for both **ARM64/aarch64** and **AMD64/x86_64**. The installer detects the machine architecture and uses the matching BMTD, TGIFD, M17D, and IPSC3D binaries.

Both architecture sets may be present in the repository; only the matching binaries are selected for use.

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

Run normal setup before using either authentication command. The password utility is internal to setup; use the two documented commands above. Cancelling password setup or entering mismatched passwords makes no configuration changes. Passwords must be nonempty and at most 72 bytes. Disabling login preserves the existing password hash and administrator name.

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
| **M17** | Reflector and module selection or Favorite. M17D uses its native audio path and configurable gain/AGC settings. |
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

**AllStarLink mode-change compatibility:** Some remote AllStarLink nodes or reflectors may not accept a live Transceive / Local Monitor mode change and may drop or temporarily refuse the connection. If this occurs, AllTune2 reports the failure and clears stale local tracking so a new connection can be attempted. This behavior is controlled by the remote node/reflector and may not occur on other nodes.

**Disconnect** stops the managed network first; subsequent presses disconnect one outbound direct node at a time. **Disconnect DVSwitch** stops the managed network and removes its private link while preserving direct AllStarLink and EchoLink connections. **Disconnect Before Connect** removes the managed/private path and previous dashboard-started direct links when connecting to AllStarLink or EchoLink; with it off, existing connections can remain. **Disconnect All** performs a broader reset and restarts Asterisk.

Spoken browser alerts announce supported connect and disconnect events. When the standalone AllStar View application is installed, a navigation button appears.

### Favorites

Search, sort, save, edit, and load Favorites for any supported network. The dashboard **Save Favorite** button detects an existing entry with the same target and mode so you can update it instead of creating a duplicate.

When an AllStarLink or EchoLink node is connected, a star appears in Live Status:
- `☆` — not yet saved; click to add it.
- `★` — already saved; click to edit it.

Your personal list is stored at `/var/www/html/alltune2/data/favorites.txt`. A neutral example is provided at `data/favorites.example.txt`. **Normal installer updates preserve your existing `favorites.txt`; it is created from the example only when the live file does not already exist.** Do not commit your live Favorites file.

## Troubleshooting

| Problem | Check first |
|---|---|
| **BrandMeister does not connect** | `config.ini`, `bmtd/config/bmtd.ini`, `logs/bmtd.log`. Run `sudo /var/www/html/alltune2/bmtd/alltune2-bmtd-helper.sh status`. Verify host, port, password, DMR ID, and hotspot ID. |
| **TGIF does not connect or audio is wrong** | `tgif/config/tgifd.ini`, `logs/tgifd.log`. Run `sudo /var/www/html/alltune2/tgif/alltune2-tgifd-helper.sh status`. Confirm `security_key`, IDs, `startup_tg`/`options`, and `[native_audio]` settings. |
| **M17 does not connect or audio is missing** | `m17d/config/m17d.ini`, `logs/m17d.log`. Run `sudo /var/www/html/alltune2/m17d/alltune2-m17d-helper.sh status`. Confirm callsign, node values, `[native_audio]` ports/gain/AGC, and Codec2 runtime. |
| **IPSC3 does not connect or audio/identity is wrong** | `ipsc3/config/ipsc3d.ini`, `logs/ipsc3d.log`. Run `sudo /var/www/html/alltune2/ipsc3/alltune2-ipsc3d-helper.sh status`. Confirm server/security key, gateway DMR ID, separate hotspot/repeater ID, node values, and `[native_audio]` settings. |
| **YSF / D-Star / P25 / NXDN missing** | Confirm the base MMDVM_Bridge/DVSwitch mode works, the enable flag is set, node values are correct, and `/opt/MMDVM_Bridge/dvswitch.sh` exists. |
| **Native backend audio too loud / too quiet** | Adjust the backend's `[native_audio] rx_gain` / `tx_gain`. AGC is enabled by default to reduce talker-to-talker level variation. |
| **YSF / D-Star / P25 / NXDN audio problem** | Check the existing DVSwitch / Analog_Bridge / MMDVM_Bridge path for that legacy mode. |
| **Login not working** | Review the auth lines in `config.ini` and use `--set-admin-password`. Do not hand-edit the hash. |
| **HTTPS certificate warning** | Confirm the browser hostname matches the certificate and that ports 80/443 reach the node rather than the router. |
| **After an update** | Follow the Update instructions above, including running setup. |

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

**Support:** [GitHub issues](https://github.com/TerryClaiborne/alltune2/issues). Do not include private configuration or credentials in issue reports.

## Uninstall

Use the uninstall guide included with your installed copy of AllTune2:

```text
/var/www/html/alltune2/alltune2uninstallhowto.txt
```

The uninstall guide removes the AllTune2 application and its AllTune2-specific integration while preserving shared system packages and existing `/var/backups/alltune2` backups. Review the guide before running it.
