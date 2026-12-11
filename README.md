# AllTune2

### One dashboard for AllStarLink 3 and your digital networks

AllTune2 is a browser-based radio control center for Debian 13 (ASL3), on ARM64/aarch64 and AMD64/x86_64. It connects BrandMeister, TGIF, IPSC3, M17, P25, NXDN, YSF and D-Star through eight native backends, alongside direct AllStarLink and EchoLink control. It provides Favorites, Live Status, spoken alerts and Local Monitor / Transceive controls.

The native integration uses the existing Asterisk private digital-audio node and direct USRP audio. AllStarLink and Asterisk remain required.

<p align="center"><a href="screenshot.png"><img src="screenshot.png" alt="AllTune2 dark dashboard" width="850"></a></p>
<p align="center"><em>Dark dashboard</em></p>

<p align="center"><a href="screenshot-light.png"><img src="screenshot-light.png" alt="AllTune2 light dashboard" width="850"></a></p>
<p align="center"><em>Light dashboard</em></p>

The normal installer provisions the native integration, including configuration discovery, web permissions and protected recovery. Existing installation, repeated setup, fresh application installation, uninstallation and restoration have been exercised on an ARM64 ASL3 system.

## Requirements

- A working **AllStarLink 3** system on Debian 13, with a working local Asterisk radio node. Setup can propose and provision a private digital-audio node on an unambiguous single-node installation.
- Apache and PHP for the dashboard.
- Valid operator identities and network-specific credentials for the networks you use.
- ARM64/aarch64 or AMD64/x86_64; matching binaries for all eight native backends are supplied in the integrated source.

The eight native backends do not require DVSwitch, Analog_Bridge, MMDVM_Bridge or an external md380-emu. Existing DVSwitch host lists are an optional data source, not a native audio dependency. If no usable host lists exist, an authorized independent HTTPS source or operator-supplied lists are needed for reflector lookup. Automatic provisioning on a completely new ASL3 system without DVSwitch has been tested in an isolated fixture; the live ARM64 fresh-application test reused an existing private audio node. Existing legacy software and configuration are retained.

## First-Time Installation

For a new installation, disconnect the managed private digital-audio link and confirm normal audio recovery before running setup. Do not interrupt unrelated AllStar or EchoLink connections.

```bash
cd /var/www/html
sudo git clone https://github.com/TerryClaiborne/alltune2.git alltune2
cd /var/www/html/alltune2
sudo ./setup_alltune2.sh
```

Setup detects the architecture, discovers the existing private USRP endpoint, stages nine private INIs, validates the backends, preserves private settings and Favorites, configures service and web integration, and retains a protected rollback under `/var/backups/alltune2`. It stops before activation if radio quiescence cannot be verified. Missing network registrations and credentials are reported by field name and must be supplied by the operator. On a clean single-node ASL3 host, setup selects an unused local private node and verified USRP ports; ambiguous topologies require explicit `--create-private NODE BACKEND_PORT ASTERISK_PORT` or correction of the existing node settings. Inspect `--plan-native-asterisk` first if needed. An upgrade of an existing four-backend AllTune2 installation transfers its verified private audio endpoint; a fresh install alongside an existing DVSwitch setup requires explicit `--retire-legacy` after ensuring no other DVSwitch clients are using the services. Legacy software and configuration are retained. Authorized remote host acquisition uses `--host-mirror HTTPS_BASE`. Normal setup is quiet by default, with detailed diagnostics and recovery information in the protected setup directory. Use `sudo INSTALLER_MODE=verbose /var/www/html/alltune2/setup_alltune2.sh` to display diagnostic output.

## Updating an Existing Installation

Disconnect from active networks before updating.

```bash
cd /var/www/html/alltune2
sudo git pull origin main
sudo ./setup_alltune2.sh
```

After updating, refresh your browser with Ctrl+F5. You do not need to install intermediate releases in sequence when your Git checkout can be updated normally. If Git reports conflicting local changes, preserve them and resolve the conflict before continuing; do not reset or delete private files. Setup migrates supported older configurations and verified abandoned runtime records while refusing genuinely active connections or unresolved recovery operations.

## Apache Logging After ASL3 Updates

ASL3 appliance updates may replace Apache site configurations and remove shared access-log polling filters. After an ASL3 appliance update, rerun the AllTune2 installer to restore shared filtering while preserving normal request logging:

```bash
cd /var/www/html/alltune2
sudo ./setup_alltune2.sh
```

## Refresh reflector host files

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --update-hostfiles
```

This maintenance command imports valid local DVSwitch host lists when available, without changing DVSwitch or restarting Asterisk. Lists are stored in the corresponding native backend's `hostfiles/` directory. Normal setup creates a daily local refresh schedule and preserves an existing authorized source. An operator-authorized HTTPS distribution mirror enables independent remote acquisition without DVSwitch. When configured, the mirror is tried first; local lists are a fallback if the mirror is unavailable or invalid. If no valid FCS room list exists and no mirror is configured, setup and manual refresh can bootstrap from the public G4KLX YSFClients FCS snapshot. It is not a live registry; existing valid lists are preserved. For installations without DVSwitch hostfiles, see the independent-source options in the [configuration guide](docs/configuration.md#host-list-management). An explicitly selected authorized HTTPS mirror can supply all seven lists, and the updater also supports the DroidStar filename convention. No shared third-party feed is enabled automatically. Setup reports missing or unverified host lists explicitly; installation of the application does not establish that reflector destinations are available. Validated duplicate legacy files are relocated during setup; conflicting or invalid files are retained. See the configuration guide.

## Configure AllTune2

[Configuration guide — all nine INI files, field meanings, audio, host lists, and D-Star connection formats](docs/configuration.md)

Live configuration resides under `/var/www/html/alltune2`. The examples are documented templates. Preserve existing valid values during updates. Setup populates unambiguous local station and audio information and preserves valid existing private settings. Setup attempts an exact RadioID DMR callsign lookup when no existing base ID is known. For a fresh installation with no existing hotspot IDs, editable defaults use suffix 01 for BrandMeister/IPSC3 and 02 for TGIF; review them if another hotspot already uses those IDs. The known base ID also supplies P25 and the FCS radio ID. Network passwords and other information that cannot be discovered remain explicitly unfilled. NXDN is the exception: setup tries an exact RadioID callsign lookup for an absent ID or the fallback 12345, uses a unique match if found, otherwise retains or supplies editable `12345` (or a unique local database match if the service is unavailable). Other valid manually entered IDs are preserved. The fallback is not a registered identity; use a Source ID in 1–65519 consistent with your network requirements. No RadioID login is required by AllTune2.

| File | Purpose |
|---|---|
| `config.ini` | Main node, private digital-audio node, optional networks and web login |
| `bmtd/config/bmtd.ini` | BrandMeister identity, credentials and audio |
| `tgif/config/tgifd.ini` | TGIF identity, security key and audio |
| `m17d/config/m17d.ini` | M17 identity, private-node settings and audio |
| `ipsc3/config/ipsc3d.ini` | IPSC3 identity, server profiles, credentials and audio |
| `p25d/config/p25d.ini` | P25 reflector and native audio |
| `nxdnd/config/nxdnd.ini` | NXDN identity, reflector and native audio |
| `ysfd/config/ysfd.ini` | YSF/FCS identity, reflector and native audio |
| `dstard/config/dstard.ini` | D-Star identity, protocol, reflector and native audio |

On a new installation, native D-Star and NXDN are enabled when a station callsign is discovered, and P25 is enabled when a base DMR ID is also known. Existing enable/disable choices are preserved. New P25D, NXDND, YSFD and DSTARD configurations default to normal transceive (`receive_only = false`). Existing private values are preserved. If an earlier installation created `receive_only = true`, disconnect and review the private INI for that backend; set it to `false` only if you want authorized transmitting. Then reconnect. A deliberate receive-only setting remains supported. Each has a corresponding `.ini.example` file. Disconnect the active network before changing gain or AGC values; reconnect to load supported changes. Keep private INIs and credentials out of Git.

### M17 Reflectors and AllStar Transmit Timeouts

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

### Backends and architectures

The integrated source contains 16 executables: BMTD, TGIFD, M17D, IPSC3D, P25D, NXDND, YSFD and DSTARD for both **ARM64/aarch64** and **AMD64/x86_64**. Setup verifies both architecture payloads and checks the installed host architecture libraries. Both architectures have been built and checked; local codec and socket tests are not a substitute for live station acceptance.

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

Normal setup and update preserve existing authentication settings and install Apache restrictions for config, logs, helpers and private data. Enable web login before exposing the dashboard outside a trusted network.

## Using AllTune2

1. Select the network and choose **Transceive** or **Local Monitor** where applicable.
2. Enter a target manually or load a Favorite.
3. Press **Connect** and confirm in Live Status.
4. Use **Disconnect**, **Disconnect Digital**, or **Disconnect All** as needed.

| Network | Target and notes |
|---|---|
| **BrandMeister** | Talkgroup number or Favorite. Private calls: append one `#` to a DMR ID. Select another TG and Connect to change. |
| **TGIF** | Talkgroup number or Favorite. Select another TG and Connect to change. |
| **M17** | Reflector and module selection or Favorite. M17D uses its native audio path and configurable gain/AGC settings. |
| **IPSC3** | Talkgroup number or Favorite. Select another TG and Connect to change; the active IPSC3 server is selected in `ipsc3d.ini`. |
| **YSF** | YSF reflector ID/name, FCS room, or hostname:port. |
| **D-Star** | REF/XRF/DCS reflector and module, or XLX with explicit transport when necessary. Requires `DSTAR_ENABLED=1`. |
| **P25** | Numeric reflector talkgroup; requires `P25_ENABLED=1`. |
| **NXDN** | Numeric reflector talkgroup; requires `NXDN_ENABLED=1`. |
| **AllStarLink** | Node number. Additional direct AllStarLink connections can be stacked. |
| **EchoLink** | Mapped target: `3` + six-digit EchoLink node (example `3001234`). |

**EchoLink safeguards:** AllTune2 allows only one dashboard-initiated outbound EchoLink direct link at a time. Incoming EchoLink connections are not limited by this rule. An outbound mode change can be blocked while another EchoLink connection is active to avoid interrupting it or triggering unsafe resets.

### Connected nodes and modes

In **Live Status → Connected Nodes**, click the **Transceive** or **Local Monitor** label on an eligible AllStarLink, EchoLink, or private digital-audio node row to change the mode on your side (including incoming links). Local Monitor lets you hear the remote station without sending your transmitted audio back. Raw IAX channels, Web Transceiver connections, and named app_rpt/IAX clients do not have this control.

**AllStarLink mode-change compatibility:** Some remote AllStarLink nodes or reflectors may not accept a live Transceive / Local Monitor mode change and may drop or temporarily refuse the connection. If this occurs, AllTune2 reports the failure and clears stale local tracking so a new connection can be attempted. This behavior is controlled by the remote node/reflector and may not occur on other nodes.

**Disconnect** stops the managed network first; subsequent presses disconnect one outbound direct node at a time. **Disconnect Digital** stops the managed network and removes its private link while preserving direct AllStarLink and EchoLink connections. **Disconnect Before Connect** removes the managed/private path and previous dashboard-started direct links when connecting to AllStarLink or EchoLink; with it off, existing connections can remain. **Disconnect All** performs a broader reset and restarts Asterisk.

Spoken browser alerts announce supported connect and disconnect events. When the standalone AllStar View application is installed, a navigation button appears.

### Optional add-on: AllTune2 Cockpit

[AllTune2 Cockpit](https://github.com/TerryClaiborne/dvswitch-cockpit) is a separate status dashboard for live network, target, gateway and local activity. It is optional and does not control AllTune2 connections. Install the compatible Cockpit release alongside AllTune2:

```bash
cd /var/www/html
sudo git clone https://github.com/TerryClaiborne/dvswitch-cockpit.git dvswitch_cockpit
cd /var/www/html/dvswitch_cockpit
sudo ./setup_dvswitch_cockpit.sh
```

For an existing Cockpit installation, pull its repository and rerun its setup script instead. AllTune2 automatically displays the **COCKPIT** navigation button when the add-on is installed; it opens `/dvswitch_cockpit/`. The existing repository and directory names are retained for compatibility. Until the corresponding native Cockpit release is published, the current public Cockpit version may not report all eight native backends correctly.

### Favorites

Search, sort, save, edit, and load Favorites for any supported network. The dashboard **Save Favorite** button detects an existing entry with the same target and mode so you can update it instead of creating a duplicate.

When an AllStarLink or EchoLink node is connected, a star appears in Live Status:
- `☆` — not yet saved; click to add it.
- `★` — already saved; click to edit it.

Your personal list is stored at `/var/www/html/alltune2/data/favorites.txt`. A neutral example is provided at `data/favorites.example.txt`. Keep this file across installation and updates. Do not commit your live Favorites file.

## Troubleshooting

| Problem | Check first |
|---|---|
| **BrandMeister does not connect** | `config.ini`, `bmtd/config/bmtd.ini`, `logs/bmtd.log`. Run `sudo /var/www/html/alltune2/bmtd/alltune2-bmtd-helper.sh status`. Verify host, port, password, DMR ID, and hotspot ID. |
| **TGIF does not connect or audio is wrong** | `tgif/config/tgifd.ini`, `logs/tgifd.log`. Run `sudo /var/www/html/alltune2/tgif/alltune2-tgifd-helper.sh status`. Confirm `security_key`, IDs, `startup_tg`/`options`, and `[native_audio]` settings. |
| **M17 does not connect or audio is missing** | `m17d/config/m17d.ini`, `logs/m17d.log`. Run `sudo /var/www/html/alltune2/m17d/alltune2-m17d-helper.sh status`. Confirm callsign, node values, `[native_audio]` ports/gain/AGC, and Codec2 runtime. |
| **IPSC3 does not connect or audio/identity is wrong** | `ipsc3/config/ipsc3d.ini`, `logs/ipsc3d.log`. Run `sudo /var/www/html/alltune2/ipsc3/alltune2-ipsc3d-helper.sh status`. Confirm server/security key, gateway DMR ID, separate hotspot/repeater ID, node values, and `[native_audio]` settings. |
| **YSF / D-Star / P25 / NXDN missing** | Check the native backend configuration, applicable enable flag, reflector/host-list resolution and native controller status. |
| **Native backend audio too loud / too quiet** | Adjust the backend's `[native_audio] rx_gain` / `tx_gain`. AGC is enabled by default to reduce talker-to-talker level variation. |
| **YSF / D-Star / P25 / NXDN audio problem** | Check the corresponding native INI, USRP ownership, controller status and audio settings. |
| **Login not working** | Review the auth lines in `config.ini` and use `--set-admin-password`. Do not hand-edit the hash. |
| **HTTPS certificate warning** | Confirm the browser hostname matches the certificate and that ports 80/443 reach the node rather than the router. |
| **After an update** | Follow the Update instructions above, including running setup. If setup fails, retain the reported protected diagnostic or recovery directory. |

### Keep your local data private

Do not commit any live INI, credentials, session tokens, host overrides, logs, runtime state or personal Favorites. Preserve working private settings and existing backups. Never change `/opt/Analog_Bridge/Analog_Bridge.ini` as part of this native integration.

---

**Release history and upgrade-specific notes are documented with each [GitHub release](https://github.com/TerryClaiborne/alltune2/releases).**

**Support:** [GitHub issues](https://github.com/TerryClaiborne/alltune2/issues). Do not include private configuration or credentials in issue reports.

**Author:** Terry Claiborne (KC3KMV).

## Uninstall

Disconnect active radio links safely, close AllTune2 and Cockpit browser tabs, and make sure no setup, Git update, or host refresh is running. Run:

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --uninstall
```

Type `UNINSTALL` at the confirmation prompt to proceed. The installer verifies that the native audio path is idle, drains Apache during maintenance, and saves the complete application (including Git metadata, private INIs, Favorites, host lists and logs) and its managed integration in a root-only recovery directory under `/var/backups/alltune2/`. It removes the four native reflector controllers, AllTune2-specific sudoers, logrotate entries, Apache configuration and scheduled host refresh. Customized or shared integration that cannot be safely identified is not blindly removed. A failure stops the operation or restores the previous installation; retain the printed recovery directory and command.

Shared ASL3 and DVSwitch installations, existing Asterisk nodes (including the private USRP node), other applications, build tools, backend development sources, existing backups, and Cockpit are preserved. The uninstaller does not re-enable previously retired DVSwitch services or restart Asterisk. Shared Apache access-log filtering and maintenance lock inodes may remain. If you want to resume using a previous DVSwitch configuration, use its original protected migration backup and review that system separately.

To install again, use the normal GitHub clone and setup instructions above. To recover the exact uninstalled installation instead, use the protected recovery command printed by the uninstaller **before** cloning a new copy. Keep the recovery backup private.
