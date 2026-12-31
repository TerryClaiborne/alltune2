# AllTune2

AllTune2 is a web dashboard for **AllStarLink 3**, BrandMeister, TGIF, M17, IPSC3, YSF, D-Star, P25, NXDN and EchoLink. Connect to digital networks, change talkgroups, manage Favorites and view connection status in one place.

All eight digital networks use independent native backends. **AllTune2 does not require DVSwitch, Analog_Bridge or MMDVM_Bridge to operate.** AllStarLink 3 and an existing private digital-audio endpoint are still required.

<p align="center"><a href="screenshot.png"><img src="screenshot.png" alt="AllTune2 dark dashboard" width="850"></a></p>
<p align="center"><em>Dark dashboard</em></p>

<p align="center"><a href="screenshot-light.png"><img src="screenshot-light.png" alt="AllTune2 light dashboard" width="850"></a></p>
<p align="center"><em>Light dashboard</em></p>

## Requirements

- **Debian 13 with a working AllStarLink 3 installation.**
- **ARM64/aarch64 or AMD64/x86_64.** Both sets of binaries are included.
- An existing, working ASL3 private audio endpoint. AllTune2 does not create Asterisk nodes or edit `rpt.conf`.
- Your callsign and the IDs/passwords for the networks you plan to use.

## Install

```bash
cd /var/www/html
sudo git clone https://github.com/TerryClaiborne/alltune2.git alltune2
sudo /var/www/html/alltune2/setup_alltune2.sh
```

## Open AllTune2

After installation, open a web browser and enter:

```text
http://YOUR_NODE_IP/alltune2/public/
```

Replace `YOUR_NODE_IP` with the IP address or hostname of your AllStarLink node. Use the dashboard URL displayed by the installer. Review your settings before connecting; see the **[Configuration Guide](docs/configuration.md)** for each network.

## Updating an existing installation

Disconnect active AllTune2 digital connections and close its dashboard before updating. Leave unrelated AllStarLink and EchoLink connections alone.

```bash
cd /var/www/html/alltune2
sudo git pull origin main
sudo ./setup_alltune2.sh
```

**Upgrading from v1.81.6 or earlier:** use the two commands above, in that order, especially if setup previously reported that it could not verify an existing private audio endpoint. This loads the corrected installer before running setup. You do not need to remove DVSwitch or change a valid ASL3 configuration to work around that error.

After updating, refresh your browser with **Ctrl+F5**. Keep a complete backup of your installation, including `.git`, before pulling if you need to be able to restore the exact previous revision. If setup fails, retain the reported protected recovery directory. If Git refuses the pull, including a conflict involving `data/favorites.txt`, do not force it or discard private files; see the [Configuration Guide](docs/configuration.md#setup-notes). No existing Git tag or release needs to be removed.

## Configure your networks

The installer creates missing private configuration files and preserves existing settings and Favorites during updates. Already-valid INI files are left byte-for-byte unchanged when no migration is needed. Set your own callsign, node numbers, IDs and network credentials as needed.

**[Configuration Guide: all nine INI files, with examples](docs/configuration.md)**

You only need to configure the networks you use. Keep the private-node settings and audio ports selected by the installer unless you know they must change.

## Dashboard login

To set or change your administrator password:

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --set-admin-password
```

To disable dashboard login on a network you control:

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --disable-auth
```

For access from outside your home network, use a VPN such as Tailscale, or HTTPS with a valid certificate and web login enabled. Do not expose an unprotected control dashboard to the internet.

## Using AllTune2

1. Choose a network and **Transceive** or **Local Monitor**, where available.
2. Enter a talkgroup, reflector or node number, or choose a Favorite.
3. Select **Connect** and check **Live Status**.
4. Select **Disconnect** when finished.

| Network | What to enter |
|---|---|
| BrandMeister / TGIF / IPSC3 | Talkgroup number or a saved Favorite. For a BrandMeister private call, append `#` to the DMR ID. |
| M17 | Reflector and module, such as `M17-432 H`, `URF307 A`, `URF587 C` or `VEXJET A`. For the M17 Parrot, enter `M17-M17#`. |
| YSF / FCS | Reflector number such as `00074`, or an FCS room such as `FCS00106`. |
| D-Star | REF, XRF, DCS or XLX reflector and module. |
| P25 / NXDN | Reflector talkgroup. |
| AllStarLink | Node number. |
| EchoLink | `3` followed by a six-digit EchoLink node number. |

**Local Monitor** lets you listen without transmitting audio back to that connection. Where supported, you can switch between Local Monitor and Transceive in **Live Status → Connected Nodes**.

**Disconnect Digital** disconnects the managed digital network while preserving direct AllStarLink and EchoLink links. **Disconnect All** removes AllTune2-managed connections; it does **not** restart Asterisk.

Use **Favorites** to save your frequently used networks and nodes. Your private Favorites are kept in `data/favorites.txt` and preserved during normal updates.

## Reflector host lists

M17D resolves M17, URF and VEX reflector names using the [M17 Project directory](https://m17-project.github.io/hostfiles/M17Hosts.json). Use a listed IPv4-capable reflector and a module supported by its operator. Availability and permitted modules depend on the reflector; IPv6-only reflectors and arbitrary manual hostnames are not supported by this release.

Setup maintains P25, NXDN, YSF, FCS and D-Star reflector lists, using valid local lists first and preserving the last good copy. On a system without existing lists, some reflector directories may be unavailable until an appropriate HTTPS mirror is configured. Missing optional directories do not prevent normal installation or updating.

For a DVSwitch-free installation, see the [reflector list setup instructions](docs/configuration.md#reflector-choices-and-host-lists) to select an authorized HTTPS mirror if needed.

If a host list needs a manual refresh:

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --update-hostfiles
```

## Troubleshooting

| Problem | What to try |
|---|---|
| A network will not connect | Check that network's `.ini` file and the corresponding log in `logs/`. See the [Configuration Guide](docs/configuration.md). |
| No audio or incorrect level | Check the network's `[native_audio]` settings and your existing private audio endpoint. |
| D-Star, P25 or NXDN not listed | Check its enable setting in `config.ini` and its network configuration. |
| YSF works, FCS does not | Check your FCS DMR ID, frequency fields and six-character grid locator in `ysfd.ini`. |
| Cannot log in | Use the password command above; do not edit the password hash by hand. |
| Setup reports a private audio endpoint error | Verify that the private USRP node exists and that the main/private node selection is correct. Use the normal Git update above to obtain v1.81.7 or later; retain the exact error and any reported recovery directory. |
| Setup reports an error | Keep the reported protected recovery directory. Do not rerun repeatedly without investigating the error. |
| Apache or dashboard problems after an ASL3 update | Rerun the normal AllTune2 setup command to check its own Apache integration. |

### Updating older DVSwitch installations

AllTune2 handles supported older configurations during normal setup; you do not need `--retire-legacy`. **On some older systems, setup may stop and disable the verified Analog Bridge service that owns the private audio port.** Setup checks systemd dependencies first; if another application uses that bridge, review the dependency before upgrading. The installer does not uninstall DVSwitch or edit its configuration. It stops when it cannot safely verify the audio endpoint.

### Keep your data private

Do not publish your live configuration files, credentials, logs or Favorites. Use the [GitHub issues page](https://github.com/TerryClaiborne/alltune2/issues) for support without including secrets. See [GitHub releases](https://github.com/TerryClaiborne/alltune2/releases) for release history.

## Uninstall

Disconnect AllTune2 and close its dashboard, then run:

```bash
sudo /var/www/html/alltune2/setup_alltune2.sh --uninstall
```

Confirm by typing `UNINSTALL` when prompted. Uninstall retains protected recovery data and leaves ASL3, DVSwitch and Cockpit intact.

**Author:** Terry Claiborne (KC3KMV).
