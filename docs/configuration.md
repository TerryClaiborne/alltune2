# AllTune2 configuration guide

Live files are under `/var/www/html/alltune2`. Each example below is a template, not a working station identity. Preserve all existing private values. The historical `DVSWITCH_NODE` key is retained for compatibility with the current dashboard; it identifies the Asterisk private audio node.

## Configuration files

- [`config.ini.example`](../config.ini.example) — live file `config.ini`
- [`bmtd/config/bmtd.ini.example`](../bmtd/config/bmtd.ini.example) — live file `bmtd/config/bmtd.ini`
- [`dstard/config/dstard.ini.example`](../dstard/config/dstard.ini.example) — live file `dstard/config/dstard.ini`
- [`ipsc3/config/ipsc3d.ini.example`](../ipsc3/config/ipsc3d.ini.example) — live file `ipsc3/config/ipsc3d.ini`
- [`m17d/config/m17d.ini.example`](../m17d/config/m17d.ini.example) — live file `m17d/config/m17d.ini`
- [`nxdnd/config/nxdnd.ini.example`](../nxdnd/config/nxdnd.ini.example) — live file `nxdnd/config/nxdnd.ini`
- [`p25d/config/p25d.ini.example`](../p25d/config/p25d.ini.example) — live file `p25d/config/p25d.ini`
- [`tgif/config/tgifd.ini.example`](../tgif/config/tgifd.ini.example) — live file `tgif/config/tgifd.ini`
- [`ysfd/config/ysfd.ini.example`](../ysfd/config/ysfd.ini.example) — live file `ysfd/config/ysfd.ini`

## Identities and automatic discovery

Use the main/private node and USRP tuple from the selected Asterisk stanza. Use your actual amateur callsign and registered network identity. NXDN setup attempts an exact RadioID callsign lookup when the ID is absent or 12345. If a unique match cannot be obtained, 12345 is the editable fallback, not proof of registration. Existing other valid IDs are preserved. A local NXDN database may supply a match when the online service is unavailable. Setup reuses an existing base DMR ID, or attempts an exact RadioID DMR callsign lookup when all DMR IDs are missing. For a fresh station with no chosen hotspot IDs, editable defaults are base ID plus 01 (BrandMeister and IPSC3) and 02 (TGIF); review these if another hotspot already uses them. The known base ID also supplies P25 and the FCS radio ID. Use the credentials from the network provider. FCS frequencies and locator must come from your actual station; setup does not fabricate either. Existing configured values take precedence. If a value cannot be obtained reliably, the setup must ask rather than invent it. Normal setup preserves existing valid identities; credentials and registrations that cannot be discovered must be supplied by the operator. Existing-installation setup and fresh application installation have passed on ARM64 ASL3. Automatic private-node creation on a completely new ASL3 system has been exercised in an isolated fixture, not yet on a clean physical host.

## Audio

RX is network-to-AllStar; TX is AllStar-to-network. Gain values are linear PCM multipliers, not dB. Adjust only the backend you are testing, after disconnect, then reconnect. AGC can cap the effect of increasing base RX gain; inspect AGC max gain and clipping before increasing it. Never change the USRP pair to tune volume. Verify receive_only before an intentional transmit/echo test. Do not change the established defaults arbitrarily.

## Host lists

See [Host-list management](#host-list-management) below. Original lists and local overrides remain private.

## D-Star targets

`REF030EL` selects DPlus, `XRF208CL` selects DExtra, and `DCS208CL` selects DCS. XLX supports multiple protocols: `XLX208CL:DPLUS`, `XLX208CL:DEXTRA`, or `XLX208CL:DCS`. A plain XLX command requires an unambiguous host and protocol. Matching reflector numbers do not necessarily identify the same server. Verify the reflector operator’s endpoints. DPlus may require D-Star registration. The native backend accepts three alphanumeric reflector characters. Both architecture payloads have been checked, and D-Star connection operation has been accepted on ARM64 ASL3.

## Per-field reference

### `config.ini`

| Section / field | Meaning | Example/default |
|---|---|---|
| `main.MYNODE` | Main AllStarLink node; discovered from Asterisk when unambiguous. | `"YOUR NODE"` |
| `main.DVSWITCH_NODE` | Historical key name for the private AllStar digital-audio node. It does not require legacy bridge software. | `"YOUR PRIVATE NODE"` |
| `main.BM_SelfcarePassword` | Private BrandMeister hotspot password; retain the configured value. | `"CHANGE_ME"` |
| `main.TGIF_HotspotSecurityKey` | Private TGIF hotspot security key; retain the configured value. | `"CHANGE_ME"` |
| `main.DSTAR_ENABLED` | 1 enables configured native D-Star; 0 hides/disables the mode. | `0` |
| `main.P25_ENABLED` | 1 enables configured native P25; 0 hides/disables the mode. | `0` |
| `main.NXDN_ENABLED` | 1 enables configured native NXDN; 0 hides/disables the mode. | `0` |
| `main.ALLTUNE2_AUTH_ENABLED` | 1 enables dashboard login; 0 disables login. | `0` |
| `main.ALLTUNE2_ADMIN_USER` | Local dashboard administrator username. | `"admin"` |
| `main.ALLTUNE2_ADMIN_PASSWORD_HASH` | Password hash managed by setup --set-admin-password; never insert plaintext. | `""` |

### `bmtd/config/bmtd.ini`

| Section / field | Meaning | Example/default |
|---|---|---|
| `general.log_file` | Absolute log path under the application logs directory. Keep the installer-selected path. | `/var/www/html/alltune2/logs/bmtd.log` |
| `brandmeister.host` | Network server hostname or IPv4 address. Obtain from the network operator; not the local USRP address. | `3104.repeater.net` |
| `brandmeister.port` | Remote network UDP port (1–65535), supplied by the network operator. | `54006` |
| `brandmeister.password` | Your BrandMeister hotspot security password from SelfCare; never publish this value. | `YOUR_BRANDMEISTER_HOTSPOT_PASSWORD` |
| `identity.dmr_id` | Your registered base DMR subscriber/gateway ID from RadioID; not the extended hotspot ID. | `YOUR_DMR_ID` |
| `identity.hotspot_radio_id` | The registered/configured hotspot or repeater ID for this network. Preserve the network-specific suffix. | `YOUR_BM_HOTSPOT_ID` |
| `identity.callsign` | Your licensed amateur callsign, without a fabricated suffix. Discover from existing confirmed station settings. | `YOUR_CALLSIGN` |
| `behavior.startup_tg` | Initial talkgroup. The dashboard selects the effective destination on Connect. | `0` |
| `behavior.keepalive_seconds` | Interval between network keepalive packets in seconds; keep the supplied default unless troubleshooting. | `5` |
| `behavior.rx_idle_end_ms` | Fallback receive-end timeout in milliseconds when a stream disappears without a normal end. | `1500` |
| `behavior.reconnect_delay_seconds` | Delay in seconds between recovery connection attempts. | `3` |
| `behavior.max_missed` | Number of missed network checks allowed before recovery. | `3` |
| `private_node.enabled` | Enable this required native audio/private-node function. Keep true for normal native operation. | `true` |
| `private_node.mynode` | Main AllStar node number, discovered from the selected Asterisk node stanza; must match config.ini. | `"YOUR_ALLSTAR_NODE"` |
| `private_node.private_node` | Private digital-audio AllStar node, discovered from Asterisk; must match the main configuration. | `YOUR_PRIVATE_NODE` |
| `private_node.autoload_mode` | Private-node connection mode: transceive (two-way) or local monitor as selected in the dashboard. | `transceive` |
| `control.rx_port` | Loopback UDP port for acknowledged native control, not the network server or USRP port. | `31103` |
| `native_audio.enabled` | Enable this required native audio/private-node function. Keep true for normal native operation. | `true` |
| `native_audio.usrp_host` | Local Asterisk audio peer; keep 127.0.0.1. | `127.0.0.1` |
| `native_audio.usrp_listen_port` | Backend receive UDP port; must match the send port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `34001` |
| `native_audio.usrp_send_port` | Asterisk receive UDP port; must match the receive port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `32001` |
| `native_audio.rx_gain` | Receive PCM gain multiplier (network to AllStar). 1.0 is unity; larger values raise level before AGC/limiting. Must be finite and greater than zero. | `3.0` |
| `native_audio.tx_gain` | Transmit PCM gain multiplier (AllStar to network). 1.0 is unity; adjust only after an on-air or echo test. Must be finite and greater than zero. | `0.5` |
| `native_audio.limiter` | PCM peak limiter in sample units (1–32767); protects against overload. | `32700` |
| `native_audio.agc_enabled` | Enable automatic receive-level control (true/false). Disable only for intentional manual gain testing. | `true` |
| `native_audio.agc_target_rms` | Target receive RMS in PCM sample units, not a dB setting. | `4500` |
| `native_audio.agc_min_gain` | Minimum automatic receive gain multiplier; must not exceed agc_max_gain. | `0.25` |
| `native_audio.agc_max_gain` | Maximum automatic receive gain multiplier; caps amplification of quiet speech. | `4.0` |
| `native_audio.agc_attack_ms` | AGC attack time in milliseconds, controlling response to rising level. | `60` |
| `native_audio.agc_release_ms` | AGC release time in milliseconds, controlling recovery after louder speech. | `500` |
| `native_audio.agc_noise_gate_rms` | RMS threshold below which the AGC avoids raising background noise. | `250` |
| `native_audio.agc_peak_limit` | AGC output peak ceiling in PCM sample units (1–32767). | `22000` |

### `dstard/config/dstard.ini`

| Section / field | Meaning | Example/default |
|---|---|---|
| `identity.callsign` | Your licensed amateur callsign, without a fabricated suffix. Discover from existing confirmed station settings. | `YOUR_CALLSIGN` |
| `dstar.protocol` | D-Star transport: dplus, dextra or dcs; chosen by the selected reflector. | `dplus` |
| `dstar.target` | Effective connection destination; the dashboard resolves the selected reflector at connection time. REF030EL is a format example, not a default connection. | `REF030EL` |
| `dstar.host` | Network server hostname or IPv4 address. Obtain from the network operator; not the local USRP address. | `YOUR_REFLECTOR_HOST` |
| `dstar.port` | Remote network UDP port (1–65535), supplied by the network operator. | `20001` |
| `native_audio.usrp_host` | Local Asterisk audio peer; keep 127.0.0.1. | `127.0.0.1` |
| `native_audio.usrp_listen_port` | Backend receive UDP port; must match the send port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `34001` |
| `native_audio.usrp_send_port` | Asterisk receive UDP port; must match the receive port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `32001` |
| `native_audio.receive_only` | true disables transmit for bench/listening tests; false permits TX when the operator is licensed and ready. New configurations default to transceive; existing private values are preserved. | `false` |
| `native_audio.rx_gain` | Receive PCM gain multiplier (network to AllStar). 1.0 is unity; larger values raise level before AGC/limiting. Validated numeric range 0.01–20. | `3.0` |
| `native_audio.tx_gain` | Transmit PCM gain multiplier (AllStar to network). 1.0 is unity; adjust only after an on-air or echo test. Validated numeric range 0.01–20. | `1.0` |
| `native_audio.agc_enabled` | Enable automatic receive-level control (true/false). Disable only for intentional manual gain testing. | `true` |
| `native_audio.agc_target_rms` | Target receive RMS in PCM sample units, not a dB setting. | `4500` |
| `native_audio.agc_min_gain` | Minimum automatic receive gain multiplier; must not exceed agc_max_gain. | `0.25` |
| `native_audio.agc_max_gain` | Maximum automatic receive gain multiplier; caps amplification of quiet speech. | `8.0` |
| `native_audio.agc_attack_ms` | AGC attack time in milliseconds, controlling response to rising level. | `60` |
| `native_audio.agc_release_ms` | AGC release time in milliseconds, controlling recovery after louder speech. | `500` |
| `native_audio.agc_noise_gate_rms` | RMS threshold below which the AGC avoids raising background noise. | `250` |
| `native_audio.agc_peak_limit` | AGC output peak ceiling in PCM sample units (1–32767). | `22000` |

### `ipsc3/config/ipsc3d.ini`

| Section / field | Meaning | Example/default |
|---|---|---|
| `general.log_file` | Absolute log path under the application logs directory. Keep the installer-selected path. | `/var/www/html/alltune2/logs/ipsc3d.log` |
| `logging.packet_debug` | Enable verbose packet diagnostics (true/false); keep false in normal use. | `false` |
| `identity.callsign` | Your licensed amateur callsign, without a fabricated suffix. Discover from existing confirmed station settings. | `YOUR_CALLSIGN` |
| `identity.dmr_id` | Your registered base DMR subscriber/gateway ID from RadioID; not the extended hotspot ID. | `YOUR_DMR_ID` |
| `identity.hotspot_radio_id` | The registered/configured hotspot or repeater ID for this network. Preserve the network-specific suffix. | `YOUR_HOTSPOT_ID` |
| `ipsc3.host` | Network server hostname or IPv4 address. Obtain from the network operator; not the local USRP address. | `us.ipsc3.net` |
| `ipsc3.port` | Remote network UDP port (1–65535), supplied by the network operator. | `55555` |
| `ipsc3.security_key` | Network-specific hotspot/security key from the server operator. Do not reuse unrelated credentials. | `PASSWORD` |
| `ipsc3.startup_tg` | Initial talkgroup. The dashboard selects the effective destination on Connect. | `777` |
| `ipsc3.default_slot` | Default DMR timeslot: 1 or 2. The dashboard can select the slot. | `1` |
| `ipsc3.options` | Server-specific options string. Preserve delimiters; an empty value is allowed where supported. | `(empty)` |
| `ipsc3.server` | IPSC3 server selection matching a [server_NAME] section. | `us` |
| `behavior.receive_timeout_ms` | Network receive timeout in milliseconds; retain the tested default. | `1000` |
| `behavior.keepalive_seconds` | Interval between network keepalive packets in seconds; keep the supplied default unless troubleshooting. | `5` |
| `behavior.protocol_assert_seconds` | Interval in seconds between periodic protocol assertions. | `30` |
| `behavior.soft_refresh_trigger_missed` | Missed checks before trying a soft protocol refresh. | `2` |
| `behavior.max_missed` | Number of missed network checks allowed before recovery. | `5` |
| `behavior.reconnect_delay_seconds` | Delay in seconds between recovery connection attempts. | `5` |
| `behavior.rx_idle_end_ms` | Fallback receive-end timeout in milliseconds when a stream disappears without a normal end. | `1800` |
| `network.local_bind_port` | Local network UDP bind port; 0 requests an ephemeral port. | `0` |
| `private_node.enabled` | Enable this required native audio/private-node function. Keep true for normal native operation. | `true` |
| `private_node.mynode` | Main AllStar node number, discovered from the selected Asterisk node stanza; must match config.ini. | `YOUR_ALLSTAR_NODE` |
| `private_node.private_node` | Private digital-audio AllStar node, discovered from Asterisk; must match the main configuration. | `YOUR_PRIVATE_NODE` |
| `private_node.autoload_mode` | Private-node connection mode: transceive (two-way) or local monitor as selected in the dashboard. | `transceive` |
| `server_us.label` | Human-readable label for this selectable IPSC3 server. | `US IPSC3` |
| `server_us.host` | Network server hostname or IPv4 address. Obtain from the network operator; not the local USRP address. | `us.ipsc3.net` |
| `server_us.port` | Remote network UDP port (1–65535), supplied by the network operator. | `55555` |
| `server_us.security_key` | Network-specific hotspot/security key from the server operator. Do not reuse unrelated credentials. | `PASSWORD` |
| `server_vk.label` | Human-readable label for this selectable IPSC3 server. | `VKDMR Australia` |
| `server_vk.host` | Network server hostname or IPv4 address. Obtain from the network operator; not the local USRP address. | `ipsc3.vkdmr.com` |
| `server_vk.port` | Remote network UDP port (1–65535), supplied by the network operator. | `55555` |
| `server_vk.security_key` | Network-specific hotspot/security key from the server operator. Do not reuse unrelated credentials. | `PASSWORD` |
| `server_freedmr_uk.label` | Human-readable label for this selectable IPSC3 server. | `FreeDMR UK` |
| `server_freedmr_uk.host` | Network server hostname or IPv4 address. Obtain from the network operator; not the local USRP address. | `ipsc3.freedmr.uk` |
| `server_freedmr_uk.port` | Remote network UDP port (1–65535), supplied by the network operator. | `55555` |
| `server_freedmr_uk.security_key` | Network-specific hotspot/security key from the server operator. Do not reuse unrelated credentials. | `PASSWORD` |
| `server_uk.label` | Human-readable label for this selectable IPSC3 server. | `UK IPSC3` |
| `server_uk.host` | Network server hostname or IPv4 address. Obtain from the network operator; not the local USRP address. | `uk.ipsc3.net` |
| `server_uk.port` | Remote network UDP port (1–65535), supplied by the network operator. | `55555` |
| `server_uk.security_key` | Network-specific hotspot/security key from the server operator. Do not reuse unrelated credentials. | `PASSWORD` |
| `server_nz.label` | Human-readable label for this selectable IPSC3 server. | `New Zealand IPSC3` |
| `server_nz.host` | Network server hostname or IPv4 address. Obtain from the network operator; not the local USRP address. | `zl.ipsc3.net` |
| `server_nz.port` | Remote network UDP port (1–65535), supplied by the network operator. | `55555` |
| `server_nz.security_key` | Network-specific hotspot/security key from the server operator. Do not reuse unrelated credentials. | `PASSWORD` |
| `control.rx_port` | Loopback UDP port for acknowledged native control, not the network server or USRP port. | `31103` |
| `native_audio.enabled` | Enable this required native audio/private-node function. Keep true for normal native operation. | `true` |
| `native_audio.usrp_host` | Local Asterisk audio peer; keep 127.0.0.1. | `127.0.0.1` |
| `native_audio.usrp_listen_port` | Backend receive UDP port; must match the send port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `34001` |
| `native_audio.usrp_send_port` | Asterisk receive UDP port; must match the receive port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `32001` |
| `native_audio.rx_gain` | Receive PCM gain multiplier (network to AllStar). 1.0 is unity; larger values raise level before AGC/limiting. Must be finite and greater than zero. | `6.0` |
| `native_audio.tx_gain` | Transmit PCM gain multiplier (AllStar to network). 1.0 is unity; adjust only after an on-air or echo test. Must be finite and greater than zero. | `0.5` |
| `native_audio.limiter` | PCM peak limiter in sample units (1–32767); protects against overload. | `32700` |
| `native_audio.agc_enabled` | Enable automatic receive-level control (true/false). Disable only for intentional manual gain testing. | `true` |
| `native_audio.agc_target_rms` | Target receive RMS in PCM sample units, not a dB setting. | `4500` |
| `native_audio.agc_min_gain` | Minimum automatic receive gain multiplier; must not exceed agc_max_gain. | `0.25` |
| `native_audio.agc_max_gain` | Maximum automatic receive gain multiplier; caps amplification of quiet speech. | `4.0` |
| `native_audio.agc_attack_ms` | AGC attack time in milliseconds, controlling response to rising level. | `60` |
| `native_audio.agc_release_ms` | AGC release time in milliseconds, controlling recovery after louder speech. | `500` |
| `native_audio.agc_noise_gate_rms` | RMS threshold below which the AGC avoids raising background noise. | `250` |
| `native_audio.agc_peak_limit` | AGC output peak ceiling in PCM sample units (1–32767). | `22000` |
| `native_audio.rx_playout_delay_ms` | Initial receive playout buffer (0–1000 ms); more buffering increases receive latency. | `120` |
| `native_audio.rx_end_hold_ms` | Hold receive key while queued audio drains (0–1000 ms); increases unkey delay. | `180` |

### `m17d/config/m17d.ini`

| Section / field | Meaning | Example/default |
|---|---|---|
| `identity.callsign` | Your licensed amateur callsign, without a fabricated suffix. Discover from existing confirmed station settings. | `YOUR_CALLSIGN` |
| `private_node.mynode` | Main AllStar node number, discovered from the selected Asterisk node stanza; must match config.ini. | `YOUR_ALLSTAR_NODE` |
| `private_node.private_node` | Private digital-audio AllStar node, discovered from Asterisk; must match the main configuration. | `YOUR_PRIVATE_NODE` |
| `native_audio.enabled` | Enable this required native audio/private-node function. Keep true for normal native operation. | `true` |
| `native_audio.usrp_host` | Local Asterisk audio peer; keep 127.0.0.1. | `127.0.0.1` |
| `native_audio.usrp_listen_port` | Backend receive UDP port; must match the send port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `34001` |
| `native_audio.usrp_send_port` | Asterisk receive UDP port; must match the receive port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `32001` |
| `native_audio.rx_gain` | Receive PCM gain multiplier (network to AllStar). 1.0 is unity; larger values raise level before AGC/limiting. Validated range greater than zero and at most 8. | `3.0` |
| `native_audio.tx_gain` | Transmit PCM gain multiplier (AllStar to network). 1.0 is unity; adjust only after an on-air or echo test. Validated range greater than zero and at most 8. | `1.00` |
| `native_audio.limiter` | PCM peak limiter in sample units (1–32767); protects against overload. | `32700` |
| `native_audio.agc_enabled` | Enable automatic receive-level control (true/false). Disable only for intentional manual gain testing. | `true` |
| `native_audio.agc_target_rms` | Target receive RMS in PCM sample units, not a dB setting. | `4500` |
| `native_audio.agc_min_gain` | Minimum automatic receive gain multiplier; must not exceed agc_max_gain. | `0.25` |
| `native_audio.agc_max_gain` | Maximum automatic receive gain multiplier; caps amplification of quiet speech. | `4.0` |
| `native_audio.agc_attack_ms` | AGC attack time in milliseconds, controlling response to rising level. | `60` |
| `native_audio.agc_release_ms` | AGC release time in milliseconds, controlling recovery after louder speech. | `500` |
| `native_audio.agc_noise_gate_rms` | RMS threshold below which the AGC avoids raising background noise. | `250` |
| `native_audio.agc_peak_limit` | AGC output peak ceiling in PCM sample units (1–32767). | `22000` |
| `logging.log_file` | Absolute log path under the application logs directory. Keep the installer-selected path. | `/var/www/html/alltune2/logs/m17d.log` |
| `logging.packet_debug` | Enable verbose packet diagnostics (true/false); keep false in normal use. | `false` |

### `nxdnd/config/nxdnd.ini`

| Section / field | Meaning | Example/default |
|---|---|---|
| `identity.callsign` | Your licensed amateur callsign, without a fabricated suffix. Discover from existing confirmed station settings. | `YOUR_CALLSIGN` |
| `identity.source_id` | NXDN Source ID (1–65519); enter your own valid number according to network requirements. Setup uses a unique lookup match or the editable fallback 12345; no mandatory registration. | `12345` |
| `nxdn.mode` | Reflector mode or local_parrot for the local TG10 echo test. | `reflector` |
| `nxdn.host` | Network server hostname or IPv4 address. Obtain from the network operator; not the local USRP address. | `YOUR_REFLECTOR_HOST` |
| `nxdn.port` | Remote network UDP port (1–65535), supplied by the network operator. | `65000` |
| `nxdn.talkgroup` | Numeric reflector talkgroup selected by the dashboard; use a valid operator-provided target. | `YOUR_TALKGROUP` |
| `native_audio.usrp_host` | Local Asterisk audio peer; keep 127.0.0.1. | `127.0.0.1` |
| `native_audio.usrp_listen_port` | Backend receive UDP port; must match the send port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `34001` |
| `native_audio.usrp_send_port` | Asterisk receive UDP port; must match the receive port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `32001` |
| `native_audio.receive_only` | true disables transmit for bench/listening tests; false permits TX when the operator is licensed and ready. New configurations default to transceive; existing private values are preserved. | `false` |
| `native_audio.rx_gain` | Receive PCM gain multiplier (network to AllStar). 1.0 is unity; larger values raise level before AGC/limiting. Validated numeric range 0.01–20. | `6.0` |
| `native_audio.tx_gain` | Transmit PCM gain multiplier (AllStar to network). 1.0 is unity; adjust only after an on-air or echo test. Validated numeric range 0.01–20. | `0.5` |
| `native_audio.agc_enabled` | Enable automatic receive-level control (true/false). Disable only for intentional manual gain testing. | `true` |
| `native_audio.agc_target_rms` | Target receive RMS in PCM sample units, not a dB setting. | `4500` |
| `native_audio.agc_min_gain` | Minimum automatic receive gain multiplier; must not exceed agc_max_gain. | `0.25` |
| `native_audio.agc_max_gain` | Maximum automatic receive gain multiplier; caps amplification of quiet speech. | `8.0` |
| `native_audio.agc_attack_ms` | AGC attack time in milliseconds, controlling response to rising level. | `60` |
| `native_audio.agc_release_ms` | AGC release time in milliseconds, controlling recovery after louder speech. | `500` |
| `native_audio.agc_noise_gate_rms` | RMS threshold below which the AGC avoids raising background noise. | `250` |
| `native_audio.agc_peak_limit` | AGC output peak ceiling in PCM sample units (1–32767). | `22000` |

### `p25d/config/p25d.ini`

| Section / field | Meaning | Example/default |
|---|---|---|
| `identity.callsign` | Your licensed amateur callsign, without a fabricated suffix. Discover from existing confirmed station settings. | `YOUR_CALLSIGN` |
| `identity.source_id` | Your confirmed P25 source ID (1–16777215); use the ID appropriate for the network. | `YOUR_DMR_ID` |
| `p25.mode` | Reflector mode or local_parrot for the local TG10 echo test. | `reflector` |
| `p25.host` | Network server hostname or IPv4 address. Obtain from the network operator; not the local USRP address. | `YOUR_REFLECTOR_HOST` |
| `p25.port` | Remote network UDP port (1–65535), supplied by the network operator. | `41000` |
| `p25.talkgroup` | Numeric reflector talkgroup selected by the dashboard; use a valid operator-provided target. | `YOUR_TALKGROUP` |
| `native_audio.usrp_host` | Local Asterisk audio peer; keep 127.0.0.1. | `127.0.0.1` |
| `native_audio.usrp_listen_port` | Backend receive UDP port; must match the send port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `34001` |
| `native_audio.usrp_send_port` | Asterisk receive UDP port; must match the receive port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `32001` |
| `native_audio.receive_only` | true disables transmit for bench/listening tests; false permits TX when the operator is licensed and ready. New configurations default to transceive; existing private values are preserved. | `false` |
| `native_audio.rx_gain` | Receive PCM gain multiplier (network to AllStar). 1.0 is unity; larger values raise level before AGC/limiting. Validated numeric range 0.01–20. | `6.0` |
| `native_audio.tx_gain` | Transmit PCM gain multiplier (AllStar to network). 1.0 is unity; adjust only after an on-air or echo test. Validated numeric range 0.01–20. | `0.5` |
| `native_audio.agc_enabled` | Enable automatic receive-level control (true/false). Disable only for intentional manual gain testing. | `true` |
| `native_audio.agc_target_rms` | Target receive RMS in PCM sample units, not a dB setting. | `4500` |
| `native_audio.agc_min_gain` | Minimum automatic receive gain multiplier; must not exceed agc_max_gain. | `0.25` |
| `native_audio.agc_max_gain` | Maximum automatic receive gain multiplier; caps amplification of quiet speech. | `8.0` |
| `native_audio.agc_attack_ms` | AGC attack time in milliseconds, controlling response to rising level. | `60` |
| `native_audio.agc_release_ms` | AGC release time in milliseconds, controlling recovery after louder speech. | `500` |
| `native_audio.agc_noise_gate_rms` | RMS threshold below which the AGC avoids raising background noise. | `250` |
| `native_audio.agc_peak_limit` | AGC output peak ceiling in PCM sample units (1–32767). | `22000` |

### `tgif/config/tgifd.ini`

| Section / field | Meaning | Example/default |
|---|---|---|
| `general.log_file` | Absolute log path under the application logs directory. Keep the installer-selected path. | `/var/www/html/alltune2/logs/tgifd.log` |
| `identity.callsign` | Your licensed amateur callsign, without a fabricated suffix. Discover from existing confirmed station settings. | `YOUR_CALLSIGN` |
| `identity.dmr_id` | Your registered base DMR subscriber/gateway ID from RadioID; not the extended hotspot ID. | `YOUR_GATEWAY_DMR_ID` |
| `identity.hotspot_radio_id` | The registered/configured hotspot or repeater ID for this network. Preserve the network-specific suffix. | `YOUR_HOTSPOT_ID_PLUS_1` |
| `tgif.host` | Network server hostname or IPv4 address. Obtain from the network operator; not the local USRP address. | `tgif.network` |
| `tgif.port` | Remote network UDP port (1–65535), supplied by the network operator. | `62031` |
| `tgif.security_key` | Network-specific hotspot/security key from the server operator. Do not reuse unrelated credentials. | `"YOUR_TGIF_SECURITY_KEY"` |
| `tgif.startup_tg` | Initial talkgroup. The dashboard selects the effective destination on Connect. | `9990` |
| `tgif.options` | Server-specific options string. Preserve delimiters; an empty value is allowed where supported. | `StartRef=9990;RelinkTime=60` |
| `behavior.receive_timeout_ms` | Network receive timeout in milliseconds; retain the tested default. | `1000` |
| `behavior.handshake_timeout_seconds` | Maximum interval in seconds for a handshake response. | `5` |
| `behavior.rx_idle_end_ms` | Fallback receive-end timeout in milliseconds when a stream disappears without a normal end. | `1500` |
| `behavior.keepalive_seconds` | Interval between network keepalive packets in seconds; keep the supplied default unless troubleshooting. | `5` |
| `behavior.protocol_assert_seconds` | Interval in seconds between periodic protocol assertions. | `30` |
| `behavior.soft_refresh_trigger_missed` | Missed checks before trying a soft protocol refresh. | `2` |
| `behavior.max_missed` | Number of missed network checks allowed before recovery. | `5` |
| `behavior.reconnect_delay_seconds` | Delay in seconds between recovery connection attempts. | `5` |
| `network.local_bind_port` | Local network UDP bind port; 0 requests an ephemeral port. | `0` |
| `private_node.enabled` | Enable this required native audio/private-node function. Keep true for normal native operation. | `true` |
| `private_node.mynode` | Main AllStar node number, discovered from the selected Asterisk node stanza; must match config.ini. | `"YOUR_ALLSTAR_NODE"` |
| `private_node.private_node` | Private digital-audio AllStar node, discovered from Asterisk; must match the main configuration. | `YOUR_PRIVATE_NODE` |
| `private_node.autoload_mode` | Private-node connection mode: transceive (two-way) or local monitor as selected in the dashboard. | `transceive` |
| `control.rx_port` | Loopback UDP port for acknowledged native control, not the network server or USRP port. | `31103` |
| `control.inbound_slot` | Native DMR transmit timeslot: 1 or 2. | `2` |
| `native_audio.enabled` | Enable this required native audio/private-node function. Keep true for normal native operation. | `true` |
| `native_audio.usrp_host` | Local Asterisk audio peer; keep 127.0.0.1. | `127.0.0.1` |
| `native_audio.usrp_listen_port` | Backend receive UDP port; must match the send port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `34001` |
| `native_audio.usrp_send_port` | Asterisk receive UDP port; must match the receive port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `32001` |
| `native_audio.rx_gain` | Receive PCM gain multiplier (network to AllStar). 1.0 is unity; larger values raise level before AGC/limiting. Must be finite and greater than zero. | `3.0` |
| `native_audio.tx_gain` | Transmit PCM gain multiplier (AllStar to network). 1.0 is unity; adjust only after an on-air or echo test. Must be finite and greater than zero. | `0.5` |
| `native_audio.limiter` | PCM peak limiter in sample units (1–32767); protects against overload. | `32700` |
| `native_audio.agc_enabled` | Enable automatic receive-level control (true/false). Disable only for intentional manual gain testing. | `true` |
| `native_audio.agc_target_rms` | Target receive RMS in PCM sample units, not a dB setting. | `4500` |
| `native_audio.agc_min_gain` | Minimum automatic receive gain multiplier; must not exceed agc_max_gain. | `0.25` |
| `native_audio.agc_max_gain` | Maximum automatic receive gain multiplier; caps amplification of quiet speech. | `4.0` |
| `native_audio.agc_attack_ms` | AGC attack time in milliseconds, controlling response to rising level. | `60` |
| `native_audio.agc_release_ms` | AGC release time in milliseconds, controlling recovery after louder speech. | `500` |
| `native_audio.agc_noise_gate_rms` | RMS threshold below which the AGC avoids raising background noise. | `250` |
| `native_audio.agc_peak_limit` | AGC output peak ceiling in PCM sample units (1–32767). | `22000` |

### `ysfd/config/ysfd.ini`

| Section / field | Meaning | Example/default |
|---|---|---|
| `identity.callsign` | Your licensed amateur callsign, without a fabricated suffix. Discover from existing confirmed station settings. | `YOUR_CALLSIGN` |
| `ysf.protocol` | YSF transport: ysf or fcs; the dashboard selects the effective protocol. | `ysf` |
| `ysf.host` | Network server hostname or IPv4 address. Obtain from the network operator; not the local USRP address. | `YOUR_REFLECTOR_HOST` |
| `ysf.port` | Remote network UDP port (1–65535), supplied by the network operator. | `42000` |
| `ysf.target` | Effective connection destination; the dashboard resolves the selected reflector at connection time. | `YOUR_YSF_TARGET` |
| `ysf.tx_mode` | YSF transmit voice mode: dn or vw. Receive detects supported voice modes automatically. | `dn` |
| `ysf.dgid` | YSF digital group ID; 0 is the supplied default. | `0` |
| `fcs.radio_id` | FCS radio ID from your confirmed subscriber/network account, not an extended hotspot ID. | `YOUR_FCS_RADIO_ID` |
| `fcs.rx_frequency` | FCS station receive frequency in Hz, from your own station configuration. | `YOUR_RX_FREQUENCY_HZ` |
| `fcs.tx_frequency` | FCS station transmit frequency in Hz, from your own station configuration. | `YOUR_TX_FREQUENCY_HZ` |
| `fcs.locator` | Your actual six-character Maidenhead locator for FCS; never fabricate station location. | `YOUR_GRID_LOCATOR` |
| `native_audio.usrp_host` | Local Asterisk audio peer; keep 127.0.0.1. | `127.0.0.1` |
| `native_audio.usrp_listen_port` | Backend receive UDP port; must match the send port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `34001` |
| `native_audio.usrp_send_port` | Asterisk receive UDP port; must match the receive port in the private Asterisk USRP channel. Example only; do not copy to a system with a different Asterisk port pair. | `32001` |
| `native_audio.receive_only` | true disables transmit for bench/listening tests; false permits TX when the operator is licensed and ready. New configurations default to transceive; existing private values are preserved. | `false` |
| `native_audio.rx_gain` | Receive PCM gain multiplier (network to AllStar). 1.0 is unity; larger values raise level before AGC/limiting. Validated numeric range 0.01–20. | `6.0` |
| `native_audio.tx_gain` | Transmit PCM gain multiplier (AllStar to network). 1.0 is unity; adjust only after an on-air or echo test. Validated numeric range 0.01–20. | `0.5` |
| `native_audio.agc_enabled` | Enable automatic receive-level control (true/false). Disable only for intentional manual gain testing. | `true` |
| `native_audio.agc_target_rms` | Target receive RMS in PCM sample units, not a dB setting. | `4500` |
| `native_audio.agc_min_gain` | Minimum automatic receive gain multiplier; must not exceed agc_max_gain. | `0.25` |
| `native_audio.agc_max_gain` | Maximum automatic receive gain multiplier; caps amplification of quiet speech. | `8.0` |
| `native_audio.agc_attack_ms` | AGC attack time in milliseconds, controlling response to rising level. | `60` |
| `native_audio.agc_release_ms` | AGC release time in milliseconds, controlling recovery after louder speech. | `500` |
| `native_audio.agc_noise_gate_rms` | RMS threshold below which the AGC avoids raising background noise. | `250` |
| `native_audio.agc_peak_limit` | AGC output peak ceiling in PCM sample units (1–32767). | `22000` |

## Host-list management

The seven managed feeds cover P25, NXDN, YSF, FCS, DPlus, DExtra and DCS. XLX explicit records and user overrides remain local; the native D-Star resolver does not treat a DMR XLX directory as proof of D-Star transport availability. Downloaded lists are validated and published atomically, and failures retain the previous good list. See the setup maintenance options for an explicitly selected provider.

Managed lists are stored in `p25d/hostfiles/`, `nxdnd/hostfiles/`, `ysfd/hostfiles/` and `dstard/hostfiles/`. Existing valid lists in `/var/lib/mmdvm/` are the normal acquisition source when no authorized mirror is configured. An explicitly selected mirror takes precedence. Previous cache and configuration-directory locations remain readable only during migration. Imported local lists retain their source modification time; an older local file cannot replace a newer valid copy. This timestamp records the local source age, not independently verified upstream freshness. When present, refreshed records replace matching original identifiers; original unmatched records provide fallback coverage. Explicit `*Local.txt` and locked D-Star entries remain authoritative. Normal setup removes only validated legacy copies whose bytes are present in the new managed location; conflicting or invalid copies remain and the original installation is protected. Existing AllTune2 local overrides are imported into the backend hostfiles directory when no override exists there. DVSwitch private P25, NXDN and YSF lists are also eligible for this one-time import. Existing overrides always take precedence and are never overwritten by the updater. Ordinary authorized mirrors use these seven filenames:

- `P25Hosts.txt`, `NXDNHosts.txt`, `YSFHosts.txt`, `FCSRooms.txt`
- `DPlus_Hosts.txt`, `DExtra_Hosts.txt`, `DCS_Hosts.txt`

Scheduled local imports do not require a distribution server. An authorized HTTPS distribution base is required for remote fallback. Do not direct thousands of installations at a shared upstream without permission. The RefCheck host-file service explicitly requires large-scale clients to operate their own distribution server (see <https://hostfiles.refcheck.radio/>).

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --update-hostfiles
sudo /var/www/html/alltune2/setup_alltune2.sh --update-hostfiles --mirror HTTPS_BASE
sudo /var/www/html/alltune2/setup_alltune2.sh --enable-host-updates
sudo /var/www/html/alltune2/setup_alltune2.sh --enable-host-updates HTTPS_BASE
sudo /var/www/html/alltune2/setup_alltune2.sh --disable-host-updates
```

Replace `HTTPS_BASE` with the actual authorized distribution base URL. Enablement performs an initial refresh and requires the existing cron service. Without a URL it reuses an existing authorized source, or schedules local-only acquisition. The single daily job retains its previous time on repeated enablement. Incomplete refreshes are reported and retried; no missing list is presented as usable. Normal setup creates one daily job when none exists; explicit maintenance enablement is also supported. The manual command without `--mirror` reuses the authorized source from that managed schedule, if present. Disabling removes only the managed job, not cached data. Without an authorized mirror, the normal setup schedule is local-only. The FCS-only bootstrap fallback uses the public G4KLX YSFClients repository snapshot if no valid local/cached list or mirror exists. It does not replace a valid cache or imply current upstream freshness. The other remote lists require a configured mirror.

### Optional independent source

The updater recognizes the DroidStar feed at `https://www.dudetronics.com/ar-dns/` and maps its `FCSHosts.txt`, `dplus.txt`, `dextra.txt` and `dcs.txt` names to the corresponding AllTune2 cache names. The other three filenames are unchanged. All seven files were retrieved via HTTPS and validated during development, including import into an empty cache without DVSwitch. This is an operator-selected source, not an automatic default or an assurance of continued availability. Obtain permission for the intended use before selecting a third-party feed, particularly for recurring downloads. No third-party distribution permission is implied by this documentation.

For an authorized source, use `--update-hostfiles --mirror HTTPS_BASE` for a one-time refresh; it does not change the daily schedule. To select a persistent source during normal setup, use `--host-mirror HTTPS_BASE`; on an existing installation use `--enable-host-updates HTTPS_BASE`. When no source has been configured, the default daily job uses local lists. If no usable list is available, setup warns about affected destinations; supply valid lists in the applicable `hostfiles/` directory or select an authorized source. The independent updater does not require DVSwitch or restart radio services.

## Private configuration prefill staging

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --stage-native-configs /root/alltune2-config-review
```

This creates a new private directory with candidate main and backend INIs. It discovers the existing Asterisk node and port pair, and fills missing callsigns, common base DMR IDs and BrandMeister/TGIF credentials only from unambiguous existing configuration, plus missing generic audio defaults. Existing values win; mismatched audio endpoints stop staging. Missing fields are listed by name only. This does not activate the configurations or complete fresh-install provisioning. Keep these files private and remove the review directory when it is no longer needed.
