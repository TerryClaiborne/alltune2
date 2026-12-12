# AllTune2

### One dashboard for AllStarLink 3 and your digital networks

AllTune2 is a browser-based radio control center for **Debian 13 (ASL3)** on **ARM64/aarch64** (including compatible Raspberry Pi systems) and **AMD64/x86_64**. It lets you manage BrandMeister, TGIF, M17, IPSC3, YSF, D-Star, P25, NXDN, AllStarLink, and EchoLink from one place, with saved Favorites, Live Status, spoken audio alerts, and Local Monitor / Transceive controls. Native network connections, talkgroup changes and switching between networks have been streamlined for more responsive operation.

**All eight digital networks now use native backends.** AllTune2 no longer requires DVSwitch, Analog_Bridge, MMDVM_Bridge or external md380-emu for digital network operation. AllStarLink and Asterisk are still required. Existing DVSwitch software and configuration are retained.

<p align="center"><a href="screenshot.png"><img src="screenshot.png" alt="AllTune2 dark dashboard" width="850"></a></p>
<p align="center"><em>Dark dashboard</em></p>

<p align="center"><a href="screenshot-light.png"><img src="screenshot-light.png" alt="AllTune2 light dashboard" width="850"></a></p>
<p align="center"><em>Light dashboard</em></p>

## Requirements

- A working **AllStarLink 3** installation on Debian 13.
- ARM64/aarch64 or AMD64/x86_64. All eight native backends are supplied for both architectures.
- Your callsign and the IDs, registrations and credentials required by the networks you use.

## First-Time Installation

Disconnect active AllTune2 connections before installing or updating. Do not interrupt unrelated AllStarLink or EchoLink connections.

```bash
cd /var/www/html
sudo git clone https://github.com/TerryClaiborne/alltune2.git alltune2
cd /var/www/html/alltune2
sudo ./setup_alltune2.sh
```

Setup creates missing configuration files and selects the correct backend binaries. Existing settings and Favorites are preserved during updates.

Review your configuration before connecting. Set the administrator password using the command below. For an existing DVSwitch installation, see the [setup notes](docs/configuration.md#setup-notes).

## Updating an Existing Installation

Disconnect from active networks and close the AllTune2 dashboard before updating. Keep the dashboard closed until setup finishes.

```bash
cd /var/www/html/alltune2
sudo git pull origin main
sudo ./setup_alltune2.sh
```

After updating, refresh your browser with Ctrl+F5. Supported older installations can update directly without installing intermediate releases. If setup fails, retain the reported protected recovery directory.

If Git reports a conflict with an older tracked Favorites file, see [Troubleshooting](#legacy-favorites-update-conflict).

## Apache Logging After ASL3 Updates

ASL3 appliance updates may replace Apache site configurations and remove shared access-log polling filters. After an ASL3 appliance update, rerun the AllTune2 installer to restore shared filtering while preserving normal request logging:

```bash
cd /var/www/html/alltune2
sudo ./setup_alltune2.sh
```

## Configure AllTune2

**[Configuration Guide — all nine INI examples](docs/configuration.md)**

The guide shows each configuration file, what its settings mean, and how to edit it. You only need to configure the networks you use.

**YSF / FCS:** Setup fills the station callsign, registered DMR subscriber ID and USRP endpoint when they are available. New or previously unfilled FCS frequency and grid fields receive editable informational defaults; existing valid settings are preserved. The defaults do not tune a radio or represent your actual location. See [YSF / FCS configuration](docs/configuration.md#8-ysf--fcs--ysfdini) to enter your own frequencies and six-character grid locator.

## Reflector Hostfiles

Update P25, NXDN, YSF, FCS and D-Star hostfiles:

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --update-hostfiles
```

See [Host-list management](docs/configuration.md#host-list-management) for additional options.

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
4. Use **Disconnect**, **Disconnect Digital**, or **Disconnect All** as needed.

| Network | Target and notes |
|---|---|
| **BrandMeister** | Talkgroup number or Favorite. Private calls: append one `#` to a DMR ID. Select another TG and Connect to change. |
| **TGIF** | Talkgroup number or Favorite. Select another TG and Connect to change. |
| **M17** | Reflector and module selection or Favorite. M17D uses its native audio path and configurable gain/AGC settings. |
| **IPSC3** | Talkgroup number or Favorite. Select another TG and Connect to change; the active IPSC3 server is selected in `ipsc3d.ini`. |
| **YSF** | Enter a YSF reflector number (e.g. `00074`, without the YSF prefix), an FCS room number (e.g. `FCS00106`), or a `host:port` address. |
| **D-Star** | REF, XRF, DCS or XLX reflector and module; requires `DSTAR_ENABLED=1`. |
| **P25** | Reflector talkgroup; requires `P25_ENABLED=1`. |
| **NXDN** | Reflector talkgroup; requires `NXDN_ENABLED=1`. |
| **AllStarLink** | Node number. Additional direct AllStarLink connections can be stacked. |
| **EchoLink** | Mapped target: `3` + six-digit EchoLink node (example `3001234`). |

**EchoLink safeguards:** AllTune2 allows only one dashboard-initiated outbound EchoLink direct link at a time. Incoming EchoLink connections are not limited by this rule. An outbound mode change can be blocked while another EchoLink connection is active to avoid interrupting it or triggering unsafe resets.

### Connected nodes and modes

In **Live Status → Connected Nodes**, click the **Transceive** or **Local Monitor** label on an eligible AllStarLink, EchoLink, or private digital-audio node row to change the mode on your side (including incoming links). Local Monitor lets you hear the remote station without sending your transmitted audio back. Raw IAX channels, Web Transceiver connections, and named app_rpt/IAX clients do not have this control.

**AllStarLink mode-change compatibility:** Some remote AllStarLink nodes or reflectors may not accept a live Transceive / Local Monitor mode change and may drop or temporarily refuse the connection. If this occurs, AllTune2 reports the failure and clears stale local tracking so a new connection can be attempted. This behavior is controlled by the remote node/reflector and may not occur on other nodes.

**Disconnect** stops the managed network first; subsequent presses disconnect one outbound direct node at a time. **Disconnect Digital** stops the managed network and removes its private link while preserving direct AllStarLink and EchoLink connections. **Disconnect Before Connect** removes the managed/private path and previous dashboard-started direct links when connecting to AllStarLink or EchoLink; with it off, existing connections can remain. **Disconnect All** performs a broader reset and restarts Asterisk.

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
| **YSF / D-Star / P25 / NXDN missing** | Check the applicable enable flag, the native backend INI and reflector hostfiles. |
| **YSF or FCS room will not connect** | Check the room number and try another room. Some listed rooms may be offline. |
| **Native backend audio too loud / too quiet** | Adjust the backend's `[native_audio] rx_gain` / `tx_gain`. AGC is enabled by default to reduce talker-to-talker level variation. |
| **YSF / D-Star / P25 / NXDN audio problem** | Check the native backend INI, USRP ports and audio settings. |
| **YSF works but FCS does not** | Confirm your registered DMR subscriber ID in `[fcs] radio_id`, positive frequencies in Hz and uppercase six-character grid locator in `ysfd/config/ysfd.ini`. Setup fills recognized missing metadata; standard YSF does not use FCS fields. |
| **Login not working** | Review the auth lines in `config.ini` and use `--set-admin-password`. Do not hand-edit the hash. |
| **HTTPS certificate warning** | Confirm the browser hostname matches the certificate and that ports 80/443 reach the node rather than the router. |
| **After an update** | Follow the Update instructions above, including running setup. |

### Legacy Favorites update conflict

<details>
<summary>Show recovery instructions for older releases</summary>

If Git refuses an update because an older release tracked your edited `data/favorites.txt`, do not discard your Favorites or reset the repository. With the dashboard closed, use this alternative **only for that specific conflict**:

```bash
sudo bash <<'PRESERVE_FAVORITES'
set -euo pipefail
umask 077
cd /var/www/html/alltune2
git ls-files --error-unmatch data/favorites.txt >/dev/null
[[ -d data && ! -L data && -f data/favorites.txt && ! -L data/favorites.txt ]]
install -d -m 0700 /var/backups/alltune2
saved=$(mktemp -d /var/backups/alltune2/FAVORITES-XXXXXXXX)
cp -a -- data/favorites.txt "$saved/favorites.txt"
echo "Protected Favorites: $saved/favorites.txt"
git restore --source=HEAD --worktree -- data/favorites.txt
if ! (umask 022; git pull --ff-only origin main); then
    cp -a -- "$saved/favorites.txt" data/favorites.txt
    exit 1
fi
mkdir -p data
cp -a -- "$saved/favorites.txt" data/favorites.txt
./setup_alltune2.sh
PRESERVE_FAVORITES
```

Keep the protected Favorites copy until you have confirmed your update. Do not use this procedure to discard other local changes.

</details>

### Keep your local data private

Do not publish live INI files, passwords, logs or personal Favorites. The installer preserves existing private settings. Leave existing DVSwitch configuration files unchanged.

---

**Release history and upgrade-specific notes are documented with each [GitHub release](https://github.com/TerryClaiborne/alltune2/releases).**

**Support:** [GitHub issues](https://github.com/TerryClaiborne/alltune2/issues). Do not include private configuration or credentials in issue reports.

**Author:** Terry Claiborne (KC3KMV).

## Uninstall

Disconnect AllTune2 and close its dashboard before uninstalling.

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --uninstall
```

Type `UNINSTALL` when prompted. The uninstaller retains protected recovery data and preserves ASL3, the private audio node, DVSwitch and Cockpit.
