<?php
declare(strict_types=1);

require_once dirname(__DIR__) . '/app/Support/AppSession.php';
\App\Support\AppSession::start();

require_once dirname(__DIR__) . '/app/Support/Config.php';
require_once dirname(__DIR__) . '/app/Support/StatusHelperCache.php';
require_once dirname(__DIR__) . '/app/Support/FavoritesStore.php';

require_once dirname(__DIR__) . '/app/Support/LifecycleAuthority.php';
require_once dirname(__DIR__) . '/app/Support/ReflectorNative.php';

use App\Support\LifecycleAuthority;
use App\Support\ReflectorNative;
use App\Support\DeploymentContext;
use App\Support\P25Native;
use App\Support\NxdnNative;
use App\Support\YsfNative;
use App\Support\DstarNative;
use App\Support\Config;
use App\Support\StatusHelperCache;

header('Content-Type: application/json; charset=UTF-8');

$config = new Config(dirname(__DIR__) . '/config.ini');

function respond(array $payload, int $statusCode = 200): never
{
    http_response_code($statusCode);

    $json = json_encode($payload, JSON_UNESCAPED_SLASHES);

    if ($json === false) {
        http_response_code(500);
        echo json_encode([
            'ok' => false,
            'status' => 'ERROR: JSON ENCODE FAILED',
            'status_text' => 'ERROR: JSON ENCODE FAILED',
            'last_status' => 'ERROR: JSON ENCODE FAILED',
            'json_error' => json_last_error_msg(),
        ], JSON_UNESCAPED_SLASHES);
        exit;
    }

    echo $json;
    exit;
}

function shell_run(string $command): string
{
    $output = shell_exec($command . ' 2>&1');
    return is_string($output) ? trim($output) : '';
}

function normalize_mode(?string $mode): string
{
    $value = strtoupper(trim((string) $mode));

    if (in_array($value, ['ALLSTAR', 'ALLSTAR LINK', 'ALLSTARLINK'], true)) {
        return 'ASL';
    }

    if (in_array($value, ['ECHO', 'ECHO LINK', 'ECHOLINK', 'EL', 'E/L'], true)) {
        return 'ECHO';
    }

    if (in_array($value, ['D-STAR', 'D STAR', 'DSTAR'], true)) {
        return 'DSTAR';
    }

    if (in_array($value, ['P-25', 'P 25', 'P25'], true)) {
        return 'P25';
    }

    if (in_array($value, ['N-XDN', 'N XDN', 'NXDN'], true)) {
        return 'NXDN';
    }

    return $value;
}

function normalize_autoload_dvswitch_mode(mixed $mode): string
{
    $value = strtolower(trim((string) $mode));
    return $value === 'local_monitor' ? 'local_monitor' : 'transceive';
}

function autoload_dvswitch_mode_label(string $mode): string
{
    return normalize_autoload_dvswitch_mode($mode) === 'local_monitor'
        ? 'Local Monitor'
        : 'Transceive';
}

function active_dvswitch_mode_label(string $mode): string
{
    $value = strtolower(trim($mode));

    if ($value === 'local_monitor') {
        return 'Local Monitor';
    }

    if ($value === 'transceive') {
        return 'Transceive';
    }

    return '-';
}

function managed_digital_mode_label(string $mode): string
{
    return match (normalize_mode($mode)) {
        'DSTAR' => 'D-Star',
        'P25' => 'P25',
        'NXDN' => 'NXDN',
        default => strtoupper(trim($mode)),
    };
}

function is_managed_digital_mode(string $mode): bool
{
    return in_array(normalize_mode($mode), ['DSTAR', 'P25', 'NXDN'], true);
}

function is_managed_dvswitch_session_mode(string $mode): bool
{
    return in_array(normalize_mode($mode), ['BM', 'TGIF', 'IPSC3', 'M17', 'YSF', 'DSTAR', 'P25', 'NXDN'], true);
}

function active_managed_dvswitch_mode(string $lastMode): string
{
    $managedMode = normalize_mode((string) ($_SESSION['managed_dvswitch_mode'] ?? ''));
    if (is_managed_dvswitch_session_mode($managedMode)) {
        return $managedMode;
    }

    return is_managed_dvswitch_session_mode($lastMode) ? normalize_mode($lastMode) : '';
}

function active_managed_dvswitch_target(string $lastTarget): string
{
    $managedTarget = trim((string) ($_SESSION['managed_dvswitch_target'] ?? ''));
    return $managedTarget !== '' ? $managedTarget : trim($lastTarget);
}

function normalize_link_mode_label(mixed $mode): string
{
    $value = strtolower(trim((string) $mode));
    return $value === 'local_monitor' ? 'Local Monitor' : 'Transceive';
}

function mask_value(string $value): string
{
    $trimmed = trim($value);

    if ($trimmed === '') {
        return '';
    }

    $length = strlen($trimmed);

    if ($length <= 4) {
        return str_repeat('*', $length);
    }

    return substr($trimmed, 0, 2) . str_repeat('*', max(0, $length - 4)) . substr($trimmed, -2);
}

function config_flag_enabled(Config $config, string $key): bool
{
    $value = strtolower(trim((string) $config->get($key, '0')));
    return in_array($value, ['1', 'true', 'yes', 'on', 'enabled'], true);
}


function load_favorites_file(string $path): array
{
    try {
        $favorites = (new \App\Support\FavoritesStore($path))->read();
    } catch (\RuntimeException $error) {
        return [];
    }
    foreach ($favorites as &$favorite) {
        $favorite['tg'] = $favorite['target'];
        $favorite['description'] = $favorite['description'] !== '' ? $favorite['description'] : '-';
        $favorite['desc'] = $favorite['description'];
    }
    unset($favorite);
    return $favorites;
}

function ensure_allstar_tracking_structures(): void
{
    if (!isset($_SESSION['allstar_link_modes']) || !is_array($_SESSION['allstar_link_modes'])) {
        $_SESSION['allstar_link_modes'] = [];
    }

    if (!isset($_SESSION['allstar_link_order']) || !is_array($_SESSION['allstar_link_order'])) {
        $_SESSION['allstar_link_order'] = [];
    }

    if (!isset($_SESSION['allstar_link_ui_modes']) || !is_array($_SESSION['allstar_link_ui_modes'])) {
        $_SESSION['allstar_link_ui_modes'] = [];
    }
}

function sync_live_allstar_tracking(array $links): void
{
    ensure_allstar_tracking_structures();

    $modes = [];
    $order = [];
    $uiModes = [];

    foreach ($links as $link) {
        $node = trim((string) ($link['node'] ?? ''));
        $connectionType = strtolower(trim((string) ($link['connection_type'] ?? $link['type'] ?? '')));
        if ($node === '' || $connectionType === 'iax_channel') {
            continue;
        }

        $order[] = $node;
        $modes[$node] = normalize_autoload_dvswitch_mode((string) ($link['link_mode'] ?? 'local_monitor'));

        $existingUiMode = trim((string) ($_SESSION['allstar_link_ui_modes'][$node] ?? ''));
        if ($existingUiMode !== '') {
            $uiModes[$node] = normalize_mode($existingUiMode) === 'ECHO' ? 'ECHO' : 'ASL';
        } else {
            $uiModes[$node] = ctype_digit($node) && (int) $node >= 3000000 ? 'ECHO' : 'ASL';
        }
    }

    $_SESSION['allstar_link_modes'] = $modes;
    $_SESSION['allstar_link_order'] = $order;
    $_SESSION['allstar_link_ui_modes'] = $uiModes;
}

function ami_config_from_manager_conf(): ?array
{
    $file = '/etc/asterisk/manager.conf';
    if (!is_file($file)) {
        return null;
    }

    $parsed = parse_ini_file($file, true, INI_SCANNER_RAW);
    if (!is_array($parsed)) {
        return null;
    }

    $host = '127.0.0.1';
    $port = '5038';
    $user = '';
    $pass = '';

    foreach ($parsed as $section => $values) {
        if (!is_array($values)) {
            continue;
        }

        if ($section === 'general') {
            if (isset($values['bindaddr']) && trim((string) $values['bindaddr']) !== '') {
                $host = trim((string) $values['bindaddr']);
            }
            if (isset($values['port']) && trim((string) $values['port']) !== '') {
                $port = trim((string) $values['port']);
            }
            continue;
        }

        if ($user === '' && array_key_exists('secret', $values)) {
            $user = trim((string) $section);
            $pass = trim((string) ($values['secret'] ?? ''));
        }
    }

    if ($user === '' || $pass === '') {
        return null;
    }

    return [
        'host' => $host,
        'port' => $port,
        'user' => $user,
        'pass' => $pass,
    ];
}

function ami_connect_socket(array $cfg)
{
    if (($cfg['host'] ?? '') === '' || ($cfg['port'] ?? '') === '' || ($cfg['user'] ?? '') === '' || ($cfg['pass'] ?? '') === '') {
        return false;
    }

    $errno = 0;
    $errstr = '';
    $fp = @fsockopen((string) $cfg['host'], (int) $cfg['port'], $errno, $errstr, 5);
    if ($fp === false) {
        return false;
    }

    stream_set_timeout($fp, 5);
    return $fp;
}

// AMI messages are blank-line-delimited frames. Only a complete successful
// frame for this action may authorize an observation of live links.
function ami_get_response($fp, string $actionId): ?array
{
    $frame = [];
    $deadline = hrtime(true) + 20_000_000_000;

    while (($remaining = $deadline - hrtime(true)) > 0) {
        // Retain the original 5s read timeout, bounded by the 20s response budget.
        $micros = min(5_000_000, max(1, intdiv($remaining, 1000)));
        stream_set_timeout($fp, intdiv($micros, 1_000_000), $micros % 1_000_000);
        $line = fgets($fp);
        if ($line === false || !str_ends_with($line, "\n")) {
            return null;
        }
        if ($line !== "\r\n" && $line !== "\n") {
            $line = trim($line);
            if ($frame === [] && str_starts_with($line, 'Asterisk Call Manager/')) {
                continue;
            }
            $frame[] = $line;
            continue;
        }

        $ids = ami_header_values($frame, 'ActionID');
        $responses = ami_header_values($frame, 'Response');
        if (in_array($actionId, $ids, true) && $responses !== []) {
            return $ids === [$actionId] && $responses === ['Success']
                && ami_header_values($frame, 'Event') === [] ? $frame : null;
        }
        // Ignore asynchronous events and replies for other actions, never
        // carrying headers or data into the next frame.
        $frame = [];
    }

    return null;
}

function ami_header_values(array $frame, string $name): array
{
    $values = [];
    $prefix = $name . ':';
    foreach ($frame as $line) {
        if (strncasecmp($line, $prefix, strlen($prefix)) === 0) {
            $values[] = trim(substr($line, strlen($prefix)));
        }
    }
    return $values;
}

function ami_login_socket($fp, array $cfg): bool
{
    $actionId = 'login_' . md5((string) microtime(true));
    $command = "ACTION: LOGIN\r\n"
        . 'USERNAME: ' . $cfg['user'] . "\r\n"
        . 'SECRET: ' . $cfg['pass'] . "\r\n"
        . "EVENTS: 0\r\n"
        . 'ActionID: ' . $actionId . "\r\n\r\n";

    if (@fwrite($fp, $command) !== strlen($command)) {
        return false;
    }

    $response = ami_get_response($fp, $actionId);
    return $response !== null && ami_header_values($response, 'Message') === ['Authentication accepted'];
}

function ami_rpt_status($fp, string $node, string $command): ?array
{
    $actionId = strtolower($command) . '_' . mt_rand();

    $payload = "ACTION: RptStatus\r\n"
        . 'COMMAND: ' . $command . "\r\n"
        . 'NODE: ' . $node . "\r\n"
        . 'ActionID: ' . $actionId . "\r\n\r\n";

    if (@fwrite($fp, $payload) !== strlen($payload)) {
        return null;
    }

    $response = ami_get_response($fp, $actionId);
    if ($response === null || ami_header_values($response, 'Node') !== [$node]) {
        return null;
    }
    // XStat emits LinkedNodes even when there are no links; SawStat may
    // legitimately contain only the success and node headers.
    if ($command === 'XStat' && count(ami_header_values($response, 'LinkedNodes')) !== 1) {
        return null;
    }
    return $response;
}


function allstar_astdb_candidate_paths(): array
{
    return [
        '/var/lib/asterisk/astdb.txt',
        '/var/www/html/allscan/astdb.txt',
        '/var/www/html/supermon/astdb.txt',
    ];
}

function clean_allstar_display_part(string $value): string
{
    $value = trim(preg_replace('/\s+/', ' ', $value) ?? '');

    if ($value === '-' || $value === '--') {
        return '';
    }

    return $value;
}

function allstar_astdb_lookup(string $node): ?array
{
    static $cache = [];
    static $loaded = false;

    $node = trim($node);
    if ($node === '') {
        return null;
    }

    if (!$loaded) {
        $loaded = true;

        foreach (allstar_astdb_candidate_paths() as $path) {
            if (!is_readable($path)) {
                continue;
            }

            $handle = @fopen($path, 'r');
            if ($handle === false) {
                continue;
            }

            while (($line = fgets($handle)) !== false) {
                $line = trim($line);
                if ($line === '' || str_starts_with($line, '#')) {
                    continue;
                }

                $parts = explode('|', $line);
                if (count($parts) < 2) {
                    continue;
                }

                $entryNode = trim((string) ($parts[0] ?? ''));
                if ($entryNode === '') {
                    continue;
                }

                $call = clean_allstar_display_part((string) ($parts[1] ?? ''));
                $description = clean_allstar_display_part((string) ($parts[2] ?? ''));
                $location = clean_allstar_display_part((string) ($parts[3] ?? ''));

                $displayParts = [];
                if ($call !== '') {
                    $displayParts[] = $call;
                }
                if ($description !== '') {
                    $displayParts[] = $description;
                }

                $full = implode(' - ', $displayParts);
                if ($location !== '') {
                    $full = $full !== '' ? $full . ', ' . $location : $location;
                }

                $cache[$entryNode] = [
                    'call' => $call,
                    'description' => $description,
                    'location' => $location,
                    'short' => $call !== '' ? $call : ($description !== '' ? $description : $location),
                    'full' => $full,
                ];
            }

            fclose($handle);
            break;
        }
    }

    return $cache[$node] ?? null;
}

function enrich_allstar_connected_nodes(array $links): array
{
    foreach ($links as &$link) {
        $node = trim((string) ($link['node'] ?? $link['target'] ?? ''));
        if ($node === '') {
            continue;
        }

        $astdb = allstar_astdb_lookup($node);
        if ($astdb === null) {
            continue;
        }

        $link['display_name'] = $astdb['call'];
        $link['display_description'] = $astdb['description'];
        $link['display_location'] = $astdb['location'];
        $link['display_short'] = $astdb['short'];
        $link['display_full'] = $astdb['full'];
    }
    unset($link);

    return $links;
}


function parse_live_allstar_links_from_ami(array $xstatLines, array $sawStatLines): array
{
    $connections = [];
    $modeCodes = [];
    $keyed = [];

    foreach ($xstatLines as $line) {
        if (preg_match('/Conn:\s+(.*)/', $line, $matches) === 1) {
            $parts = preg_split('/\s+/', trim($matches[1]));
            if (is_array($parts) && isset($parts[0]) && preg_match('/^[A-Za-z0-9_.:-]+$/', trim((string) $parts[0])) === 1) {
                $node = trim((string) $parts[0]);
                $connections[] = [
                    'node' => $node,
                    'ip' => $parts[1] ?? '',
                    'direction' => isset($parts[5]) ? ($parts[3] ?? '') : ($parts[2] ?? ''),
                    'elapsed' => isset($parts[5]) ? ($parts[4] ?? '') : ($parts[3] ?? ''),
                    'link' => isset($parts[5]) ? ($parts[5] ?? '') : '',
                ];
            }
        }

        if (preg_match('/LinkedNodes:\s+(.*)/', $line, $matches) === 1) {
            $items = preg_split('/,\s*/', trim($matches[1]));
            if (is_array($items)) {
                foreach ($items as $item) {
                    $item = trim((string) $item);
                    if ($item === '' || strlen($item) < 2) {
                        continue;
                    }

                    $code = substr($item, 0, 1);
                    $node = substr($item, 1);

                    if ($node !== '' && preg_match('/^[A-Za-z0-9_.:-]+$/', $node) === 1) {
                        $modeCodes[$node] = $code;
                    }
                }
            }
        }
    }

    foreach ($sawStatLines as $line) {
        if (preg_match('/Conn:\s+(.*)/', $line, $matches) === 1) {
            $parts = preg_split('/\s+/', trim($matches[1]));
            if (is_array($parts) && isset($parts[0]) && preg_match('/^[A-Za-z0-9_.:-]+$/', trim((string) $parts[0])) === 1) {
                $node = trim((string) $parts[0]);
                $keyed[$node] = [
                    'isKeyed' => $parts[1] ?? '0',
                    'lastKeyed' => $parts[2] ?? '-1',
                    'lastUnkeyed' => $parts[3] ?? '-1',
                ];
            }
        }
    }

    $links = [];
    foreach ($connections as $connection) {
        $node = $connection['node'];
        $modeCode = strtoupper(trim((string) ($modeCodes[$node] ?? '')));
        $linkMode = $modeCode === 'T' ? 'transceive' : 'local_monitor';

        $links[] = [
            'node' => $node,
            'label' => ctype_digit($node) ? 'Connected Node' : 'Client / IAX',
            'connection_type' => ctype_digit($node) ? 'node' : 'client',
            'disconnectable' => ctype_digit($node),
            'link_mode' => $linkMode,
            'mode_label' => $linkMode === 'transceive' ? 'Transceive' : 'Local Monitor',
            'is_live' => true,
            'direction' => $connection['direction'],
            'elapsed' => $connection['elapsed'],
            'keyed' => isset($keyed[$node]) ? (($keyed[$node]['isKeyed'] ?? '0') === '1') : false,
            'last_keyed' => $keyed[$node]['lastKeyed'] ?? '-1',
        ];
    }

    return $links;
}

function valid_asterisk_iax_channel_name(string $channel): bool
{
    return preg_match('/^IAX2\/[A-Za-z0-9_.:@-]{1,96}$/', $channel) === 1;
}

function rpt_data_named_iax_client(string $data, string $myNode): string
{
    $data = trim($data);
    $myNode = trim($myNode);

    if ($data === '' || $myNode === '') {
        return '';
    }

    $parts = explode(',', $data, 3);
    if (count($parts) !== 3) {
        return '';
    }

    if (trim($parts[0]) !== $myNode || strtoupper(trim($parts[1])) !== 'P') {
        return '';
    }

    $client = trim($parts[2]);
    if ($client === '' || preg_match('/^[A-Za-z0-9_.:@-]{1,96}$/', $client) !== 1) {
        return '';
    }

    return $client;
}

function live_named_client_link_exists(array $links, string $clientName): bool
{
    $clientName = strtolower(trim($clientName));
    if ($clientName === '') {
        return false;
    }

    foreach ($links as $link) {
        $node = strtolower(trim((string) ($link['node'] ?? $link['target'] ?? '')));
        if ($node === '' || ctype_digit($node) || filter_var($node, FILTER_VALIDATE_IP)) {
            continue;
        }

        $connectionType = strtolower(trim((string) ($link['connection_type'] ?? $link['type'] ?? '')));
        if ($node === $clientName && ($connectionType === 'client' || $connectionType === 'iax' || $connectionType === '')) {
            return true;
        }
    }

    return false;
}

function asterisk_cli_timed(string $command): string
{
    return shell_run('/usr/bin/timeout 5 sudo /usr/sbin/asterisk -rx ' . escapeshellarg($command));
}

function allstar_link_currently_keyed(array $link, int $holdSeconds = 5): bool
{
    if (!empty($link['keyed'])) {
        return true;
    }

    $lastKeyedRaw = trim((string) ($link['last_keyed'] ?? '-1'));
    return preg_match('/^-?\d+$/', $lastKeyedRaw) === 1
        && (int) $lastKeyedRaw >= 0
        && (int) $lastKeyedRaw <= $holdSeconds;
}

function rpt_stats_node_tx_active(string $myNode): bool
{
    $myNode = trim($myNode);
    if ($myNode === '' || preg_match('/^\d+$/', $myNode) !== 1) {
        return false;
    }

    $output = asterisk_cli_timed('rpt stats ' . $myNode);
    if ($output === '') {
        return false;
    }

    foreach (preg_split('/\R/', $output) ?: [] as $line) {
        if (preg_match('/^Time out timer state\.*:\s*([A-Za-z0-9 _-]+)/i', trim((string) $line), $matches) !== 1) {
            continue;
        }

        return strtoupper(trim((string) ($matches[1] ?? ''))) === 'ARMED';
    }

    return false;
}

function mark_all_connected_allstar_links_keyed_from_node_tx(array $links, bool $nodeTxActive): array
{
    if (!$nodeTxActive) {
        return $links;
    }

    foreach ($links as &$link) {
        if (!is_array($link)) {
            continue;
        }

        $linkMode = strtolower(trim((string) ($link['link_mode'] ?? $link['mode'] ?? '')));
        $modeLabel = strtolower(trim((string) ($link['mode_label'] ?? '')));
        $isLocalMonitor = $linkMode === 'local_monitor'
            || str_contains($modeLabel, 'monitor');

        if ($isLocalMonitor) {
            continue;
        }

        $link['keyed'] = true;
        $link['last_keyed'] = '0';
        $link['keyed_source'] = 'node_tx';
    }
    unset($link);

    return $links;
}

function live_iax_channel_peer_map(): array
{
    $peers = [];
    $output = asterisk_cli_timed('iax2 show channels');

    foreach (preg_split('/\R/', $output) ?: [] as $line) {
        $line = trim((string) $line);
        if ($line === '' || !str_starts_with($line, 'IAX2/')) {
            continue;
        }

        $parts = preg_split('/\s+/', $line);
        $channel = trim((string) ($parts[0] ?? ''));
        $peer = trim((string) ($parts[1] ?? ''));
        $username = trim((string) ($parts[2] ?? ''));

        if (valid_asterisk_iax_channel_name($channel)) {
            $peers[$channel] = [
                'peer' => $peer,
                'username' => $username,
            ];
        }
    }

    return $peers;
}

function live_pure_iax_rpt_channels(string $myNode): array
{
    if ($myNode === '') {
        return [];
    }

    $peerMap = null;
    $channels = [];
    $output = asterisk_cli_timed('core show channels concise');

    foreach (preg_split('/\R/', $output) ?: [] as $line) {
        $line = trim((string) $line);
        if ($line === '') {
            continue;
        }

        $parts = explode('!', $line);
        $channel = trim((string) ($parts[0] ?? ''));
        $context = strtolower(trim((string) ($parts[1] ?? '')));
        $extension = trim((string) ($parts[2] ?? ''));
        $state = trim((string) ($parts[4] ?? ''));
        $application = trim((string) ($parts[5] ?? ''));
        $data = trim((string) ($parts[6] ?? ''));

        if (!valid_asterisk_iax_channel_name($channel) || $application !== 'Rpt') {
            continue;
        }

        $runsThisNode = $data === $myNode || str_starts_with($data, $myNode . '|') || $extension === $myNode;
        if (!$runsThisNode) {
            continue;
        }

        if (!in_array($context, ['iaxrpt', 'iax-client', 'iaxclient'], true)) {
            continue;
        }

        $linkMode = str_contains($data, '|X') ? 'transceive' : 'local_monitor';
        // Peer metadata is only used for qualifying direct IAX client rows.
        // Keep the live channel scan and activity polling at their original cadence.
        $peerMap ??= live_iax_channel_peer_map();
        $peer = trim((string) ($peerMap[$channel]['peer'] ?? ''));
        $username = trim((string) ($peerMap[$channel]['username'] ?? ''));

        $channels[] = [
            'channel' => $channel,
            'context' => $context,
            'extension' => $extension,
            'state' => $state,
            'data' => $data,
            'peer' => $peer,
            'username' => $username,
            'link_mode' => $linkMode,
            'mode_label' => $linkMode === 'transceive' ? 'Transceive' : 'Local Monitor',
        ];
    }

    return $channels;
}

function add_pure_iax_channel_links(array $links, string $myNode): array
{
    $channels = live_pure_iax_rpt_channels($myNode);
    if ($channels === []) {
        return $links;
    }

    $usedChannels = [];
    foreach ($links as &$link) {
        $existingChannel = trim((string) ($link['iax_channel'] ?? $link['channel'] ?? ''));
        if ($existingChannel !== '') {
            $usedChannels[$existingChannel] = true;
        }
    }
    unset($link);

    foreach ($channels as $channelInfo) {
        $channel = (string) ($channelInfo['channel'] ?? '');
        if ($channel === '' || isset($usedChannels[$channel])) {
            continue;
        }

        $namedClient = rpt_data_named_iax_client((string) ($channelInfo['data'] ?? ''), $myNode);
        if ($namedClient !== '' && live_named_client_link_exists($links, $namedClient)) {
            $usedChannels[$channel] = true;
            continue;
        }

        $peer = trim((string) ($channelInfo['peer'] ?? ''));
        $matchedExistingPeerRow = false;

        if ($peer !== '') {
            foreach ($links as &$link) {
                $node = trim((string) ($link['node'] ?? $link['target'] ?? ''));
                $connectionType = strtolower(trim((string) ($link['connection_type'] ?? $link['type'] ?? '')));

                if ($node === $peer && ($connectionType === 'client' || $connectionType === 'iax' || !ctype_digit($node))) {
                    $link['connection_type'] = 'iax_channel';
                    $link['label'] = 'IAX Client';
                    $link['disconnectable'] = true;
                    $link['link_mode'] = 'transceive';
                    $link['mode_label'] = 'Transceive';
                    $link['iax_channel'] = $channel;
                    $link['asterisk_channel'] = $channel;
                    $link['iax_peer'] = $peer;
                    $link['iax_username'] = (string) ($channelInfo['username'] ?? '');
                    $link['display_full'] = 'Direct IAX client channel ' . $channel;
                    $matchedExistingPeerRow = true;
                    $usedChannels[$channel] = true;
                    break;
                }
            }
            unset($link);
        }

        if ($matchedExistingPeerRow) {
            continue;
        }

        $safeLabel = preg_replace('/[^A-Za-z0-9_.:-]/', ':', $channel) ?? $channel;
        $links[] = [
            'node' => $safeLabel,
            'label' => 'IAX Client',
            'connection_type' => 'iax_channel',
            'disconnectable' => true,
            'iax_channel' => $channel,
            'asterisk_channel' => $channel,
            'iax_peer' => $peer,
            'iax_username' => (string) ($channelInfo['username'] ?? ''),
            'link_mode' => (string) ($channelInfo['link_mode'] ?? 'transceive'),
            'mode_label' => (string) ($channelInfo['mode_label'] ?? 'Transceive'),
            'is_live' => true,
            'direction' => 'IN',
            'display_full' => 'Direct IAX client channel ' . $channel,
        ];
        $usedChannels[$channel] = true;
    }

    return $links;
}

function fetch_live_allstar_links_via_ami(string $myNode): array
{
    if ($myNode === '') {
        return [
            'available' => false,
            'links' => [],
        ];
    }

    $cfg = ami_config_from_manager_conf();
    if ($cfg === null) {
        return [
            'available' => false,
            'links' => [],
        ];
    }

    $fp = ami_connect_socket($cfg);
    if ($fp === false) {
        return [
            'available' => false,
            'links' => [],
        ];
    }

    try {
        if (!ami_login_socket($fp, $cfg)) {
            return [
                'available' => false,
                'links' => [],
            ];
        }

        $xstat = ami_rpt_status($fp, $myNode, 'XStat');
        if ($xstat === null) {
            return ['available' => false, 'links' => []];
        }
        $sawStat = ami_rpt_status($fp, $myNode, 'SawStat');
        if ($sawStat === null) {
            return ['available' => false, 'links' => []];
        }

        return [
            'available' => true,
            'links' => parse_live_allstar_links_from_ami($xstat, $sawStat),
        ];
    } finally {
        @fclose($fp);
    }
}

function allstar_tracked_nodes_in_order(): array
{
    ensure_allstar_tracking_structures();

    $ordered = [];
    $seen = [];

    $storedOrder = $_SESSION['allstar_link_order'] ?? [];
    if (is_array($storedOrder)) {
        foreach ($storedOrder as $node) {
            $node = trim((string) $node);
            if ($node === '' || isset($seen[$node])) {
                continue;
            }

            $ordered[] = $node;
            $seen[$node] = true;
        }
    }

    $storedModes = $_SESSION['allstar_link_modes'] ?? [];
    if (is_array($storedModes)) {
        foreach ($storedModes as $node => $mode) {
            $node = trim((string) $node);
            if ($node === '' || isset($seen[$node])) {
                continue;
            }

            $ordered[] = $node;
            $seen[$node] = true;
        }
    }

    $lastMode = normalize_mode((string) ($_SESSION['last_mode'] ?? ''));
    $lastTarget = trim((string) ($_SESSION['last_target'] ?? ''));
    if (($lastMode === 'ASL' || $lastMode === 'ECHO') && $lastTarget !== '' && !isset($seen[$lastTarget])) {
        $ordered[] = $lastTarget;
    }

    return $ordered;
}

function build_tracked_allstar_connected_nodes(
    string $lastMode,
    string $lastTarget,
    string $autoloadDvSwitchMode
): array {
    ensure_allstar_tracking_structures();

    $storedModes = $_SESSION['allstar_link_modes'] ?? [];
    if (!is_array($storedModes)) {
        $storedModes = [];
    }

    $trackedNodes = allstar_tracked_nodes_in_order();
    $connectedNodes = [];

    foreach ($trackedNodes as $node) {
        $mode = null;

        if (isset($storedModes[$node])) {
            $mode = normalize_autoload_dvswitch_mode($storedModes[$node]);
        } elseif (($lastMode === 'ASL' || $lastMode === 'ECHO') && $lastTarget === $node) {
            $mode = normalize_autoload_dvswitch_mode($autoloadDvSwitchMode);
        }

        $connectedNodes[] = [
            'node' => $node,
            'label' => 'Connected Node',
            'link_mode' => $mode ?? '',
            'mode_label' => $mode !== null ? normalize_link_mode_label($mode) : 'Connected',
            'is_live' => false,
        ];
    }

    if ($connectedNodes === [] && ($lastMode === 'ASL' || $lastMode === 'ECHO') && $lastTarget !== '') {
        $connectedNodes[] = [
            'node' => $lastTarget,
            'label' => 'Connected Node',
            'link_mode' => $autoloadDvSwitchMode,
            'mode_label' => normalize_link_mode_label($autoloadDvSwitchMode),
            'is_live' => false,
        ];
    }

    return $connectedNodes;
}

function session_may_have_bm_runtime(string $selectedMode, string $lastMode, string $dmrNetwork, string $dmrActiveNetwork, string $lastStatus): bool
{
    $lastStatus = strtoupper(trim($lastStatus));
    return $selectedMode === 'BM'
        || $lastMode === 'BM'
        || $dmrNetwork === 'BM'
        || $dmrActiveNetwork === 'BM'
        || str_contains($lastStatus, '(BM)')
        || str_contains($lastStatus, ' BM');
}

function session_may_have_tgif_runtime(string $selectedMode, string $lastMode, string $dmrNetwork, string $dmrActiveNetwork, string $lastStatus): bool
{
    $lastStatus = strtoupper(trim($lastStatus));
    return $selectedMode === 'TGIF'
        || $lastMode === 'TGIF'
        || $dmrNetwork === 'TGIF'
        || $dmrActiveNetwork === 'TGIF'
        || str_contains($lastStatus, '(TGIF)')
        || str_contains($lastStatus, ' TGIF');
}

function session_forces_private_node(string $selectedMode, string $lastMode, string $dmrNetwork, string $dmrActiveNetwork, bool $dmrReady, bool $dvswitchAutoloaded): bool
{
    return is_managed_dvswitch_session_mode($selectedMode)
        || is_managed_dvswitch_session_mode($lastMode)
        || in_array($dmrNetwork, ['BM', 'TGIF', 'IPSC3'], true)
        || in_array($dmrActiveNetwork, ['BM', 'TGIF', 'IPSC3'], true)
        || $dmrReady
        || $dvswitchAutoloaded;
}

function allstar_links_contain_node(array $links, string $node): bool
{
    $node = trim($node);
    if ($node === '') {
        return false;
    }

    foreach ($links as $link) {
        $linkNode = trim((string) ($link['node'] ?? $link['target'] ?? ''));
        if ($linkNode === $node) {
            return true;
        }
    }

    return false;
}

function managed_session_needs_configured_private_node(
    string $managedMode,
    string $dmrNetwork,
    string $dmrActiveNetwork,
    bool $dmrReady,
    bool $dvswitchLinkActive,
    array $bmReceive,
    array $tgifd
): bool {
    return $dvswitchLinkActive
        && (
            is_managed_dvswitch_session_mode($managedMode)
            || in_array($dmrNetwork, ['BM', 'TGIF', 'IPSC3'], true)
            || in_array($dmrActiveNetwork, ['BM', 'TGIF', 'IPSC3'], true)
            || $dmrReady
            || !empty($bmReceive['active'])
            || !empty($tgifd['active'])
        );
}

// Fresh, root-verified request-scoped snapshot replaces the retired controller
// heartbeat. One existing exclusive lifecycle authority, one bounded read-only
// child, and no persistent worker; if the lock or live route is unobservable,
// do not equate that with idle or allow cleanup.
$nativeSnapshot = null;
if (LifecycleAuthority::acquire(0.0)) {
    try {
        $generation=LifecycleAuthority::current();
        $blocked=!LifecycleAuthority::migrationRouteClear();
        $statuses= $generation !== null && !$blocked ? ReflectorNative::liveSnapshot() : null;
        if ($generation !== null && is_array($statuses)) {
            $nativeSnapshot=['generation'=>$generation,'migration_blocked'=>$blocked,
                'p25'=>$statuses['p25'],'nxdn'=>$statuses['nxdn'],
                'ysf'=>$statuses['ysf'],'dstar'=>$statuses['dstar']];
        } elseif ($blocked) {
            $nativeSnapshot=['generation'=>$generation,'migration_blocked'=>true];
        }
    } finally { LifecycleAuthority::release(); }
}
$migrationBlocked = !empty($nativeSnapshot['migration_blocked']);
$originalStatusSession = $_SESSION;
if ($migrationBlocked) {
    $_SESSION['last_status'] = 'ERROR: PRE-UPGRADE ROUTE NOT RETIRED; TRANSITION BLOCKED';
}
unset($_SESSION['legacy_cleanup_pending']);
$p25Observation=$nativeSnapshot['p25']??null;
$p25ObservationMissing = $p25Observation === null && is_file(dirname(__DIR__).'/p25d/config/p25d.ini');

if (is_array($p25Observation) && $p25Observation['phase']==='active') {
    $_SESSION['managed_dvswitch_mode']='P25'; $_SESSION['managed_dvswitch_target']=$p25Observation['target'];
    $_SESSION['dvswitch_autoloaded']=true;
    if (!in_array($_SESSION['last_mode']??'', ['ASL','ECHO'],true)) {
        $_SESSION['last_mode']='P25'; $_SESSION['last_target']=$p25Observation['target'];
        $_SESSION['last_status']='CONNECTED: P25 TARGET '.$p25Observation['target'];
    }
}
$nxdnObservation=$nativeSnapshot['nxdn']??null;
$nxdnObservationMissing = $nxdnObservation === null && is_file(dirname(__DIR__).'/nxdnd/config/nxdnd.ini');
$ysfObservation=$nativeSnapshot['ysf']??null;
$ysfObservationMissing = $ysfObservation === null && is_file(dirname(__DIR__).'/ysfd/config/ysfd.ini');
$dstarObservation=$nativeSnapshot['dstar']??null;
$dstarObservationMissing = $dstarObservation === null && is_file(dirname(__DIR__).'/dstard/config/dstard.ini');
if (!$migrationBlocked && !$p25ObservationMissing && !$nxdnObservationMissing &&
    !$ysfObservationMissing && !$dstarObservationMissing &&
    count(array_filter([$p25Observation,$nxdnObservation,$ysfObservation,$dstarObservation],
        fn($o)=>is_array($o) && ($o['phase']??'')==='idle')) === 4) {
    // Clear only old reflector UI hints, without touching unrelated direct links.
    $_SESSION = LifecycleAuthority::clearReflectorSessionHints($_SESSION);
}
$reflectorTransition = count(array_filter([$p25Observation,$nxdnObservation,$ysfObservation,$dstarObservation],
    fn($o)=>in_array($o['phase']??'', ['starting','stopping'], true)))>0;
$reflectorConflict = count(array_filter([$p25Observation,$nxdnObservation,$ysfObservation,$dstarObservation],fn($o)=>($o['phase']??'')==='active'))>1;
if ($reflectorConflict) {
    $p25Observation=null; $nxdnObservation=null; $ysfObservation=null; $dstarObservation=null;
    $_SESSION = LifecycleAuthority::clearReflectorSessionHints($originalStatusSession);
    $_SESSION['last_status']='ERROR: CONFLICTING NATIVE REFLECTOR OWNERS';
}

if (is_array($nxdnObservation) && $nxdnObservation['phase']==='active') {
    $_SESSION['managed_dvswitch_mode']='NXDN'; $_SESSION['managed_dvswitch_target']=$nxdnObservation['target'];
    $_SESSION['dvswitch_autoloaded']=true;
    if (!in_array($_SESSION['last_mode']??'', ['ASL','ECHO'],true)) {
        $_SESSION['last_mode']='NXDN'; $_SESSION['last_target']=$nxdnObservation['target'];
        $_SESSION['last_status']='CONNECTED: NXDN TARGET '.$nxdnObservation['target'];
    }
}
if (is_array($ysfObservation) && $ysfObservation['phase']==='active') {
    $_SESSION['managed_dvswitch_mode']='YSF'; $_SESSION['managed_dvswitch_target']=$ysfObservation['target'];
    $_SESSION['dvswitch_autoloaded']=true;
    if (!in_array($_SESSION['last_mode']??'', ['ASL','ECHO'],true)) {
        $_SESSION['last_mode']='YSF'; $_SESSION['last_target']=$ysfObservation['target'];
        $_SESSION['last_status']='CONNECTED: YSF TARGET '.$ysfObservation['target'];
    }
}
if (is_array($dstarObservation) && $dstarObservation['phase']==='active') {
    $_SESSION['managed_dvswitch_mode']='DSTAR'; $_SESSION['managed_dvswitch_target']=$dstarObservation['target'];
    $_SESSION['dvswitch_autoloaded']=true;
    if (!in_array($_SESSION['last_mode']??'', ['ASL','ECHO'],true)) {
        $_SESSION['last_mode']='DSTAR'; $_SESSION['last_target']=$dstarObservation['target'];
        $_SESSION['last_status']='CONNECTED: D-STAR TARGET '.$dstarObservation['target'];
    }
}
$overlaidStatusSession = $_SESSION;
$legacyRecoveryPending = $migrationBlocked;
$selectedMode = normalize_mode((string) ($_SESSION['selected_mode'] ?? 'BM'));
$lastMode = normalize_mode((string) ($_SESSION['last_mode'] ?? ''));
$lastTarget = trim((string) ($_SESSION['last_target'] ?? ''));
$managedDvSwitchMode = active_managed_dvswitch_mode($lastMode);
$managedDvSwitchTarget = active_managed_dvswitch_target($lastTarget);
$pendingTarget = trim((string) ($_SESSION['pending_target'] ?? $_SESSION['pending_tg'] ?? ''));
$lastStatus = trim((string) ($_SESSION['last_status'] ?? 'IDLE - NO CONNECTIONS'));
if (!isset($_SESSION['autoload_dvswitch'])) {
    $_SESSION['autoload_dvswitch'] = true;
}

if (!isset($_SESSION['autoload_dvswitch_mode'])) {
    $_SESSION['autoload_dvswitch_mode'] = 'transceive';
}

if (!isset($_SESSION['disconnect_before_connect'])) {
    $_SESSION['disconnect_before_connect'] = false;
}

ensure_allstar_tracking_structures();

$autoloadDvSwitch = (bool) $_SESSION['autoload_dvswitch'];
$autoloadDvSwitchMode = normalize_autoload_dvswitch_mode($_SESSION['autoload_dvswitch_mode']);
$rawDvSwitchActiveMode = strtolower(trim((string) ($_SESSION['dvswitch_active_mode'] ?? '')));
$dvswitchActiveMode = in_array($rawDvSwitchActiveMode, ['local_monitor', 'transceive'], true)
    ? $rawDvSwitchActiveMode
    : '';
$disconnectBeforeConnect = (bool) $_SESSION['disconnect_before_connect'];
$dmrNetwork = normalize_mode((string) ($_SESSION['dmr_network'] ?? ''));
$dmrReady = !empty($_SESSION['dmr_ready']);
$dmrActiveNetwork = normalize_mode((string) ($_SESSION['dmr_active_network'] ?? ''));
$dmrActiveTarget = trim((string) ($_SESSION['dmr_active_target'] ?? ''));
$ipsc3ActiveServer = strtolower(trim((string) ($_SESSION['ipsc3_server'] ?? 'us')));
if (!in_array($ipsc3ActiveServer, ['us', 'vk', 'freedmr_uk', 'uk', 'nz'], true)) {
    $ipsc3ActiveServer = 'us';
}
$ipsc3ActiveSlot = trim((string) ($_SESSION['ipsc3_slot'] ?? '1'));
if (!in_array($ipsc3ActiveSlot, ['1', '2'], true)) {
    $ipsc3ActiveSlot = '1';
}
$myNode = $config->getString('MYNODE', '');
$dvSwitchNode = $config->getString('DVSWITCH_NODE', '');
$dvswitchAutoloaded = !empty($_SESSION['dvswitch_autoloaded']);
$dvswitchLinkActive = $dvswitchAutoloaded || $dmrReady || $managedDvSwitchMode !== '';

$forcedPrivateNode = session_forces_private_node($selectedMode, $managedDvSwitchMode !== '' ? $managedDvSwitchMode : $lastMode, $dmrNetwork, $dmrActiveNetwork, $dmrReady, $dvswitchAutoloaded);
$autoloadDvSwitch = $autoloadDvSwitch || $forcedPrivateNode;

// Choose the helper whose health cache deserves the shortest refresh interval.
// This is only a refresh priority hint; live UI activity is never blocked on it.
$helperPreferredMode = normalize_mode(
    $dmrActiveNetwork !== ''
        ? $dmrActiveNetwork
        : ($managedDvSwitchMode !== '' ? $managedDvSwitchMode : $lastMode)
);
$m17PriorityCache = StatusHelperCache::data('m17');
$helperPreferredKey = !empty($m17PriorityCache['active']) || !empty($m17PriorityCache['running'])
    ? 'm17'
    : match ($helperPreferredMode) {
        'BM' => 'bm',
        'TGIF' => 'tgif',
        'M17' => 'm17',
        'IPSC3' => 'ipsc3',
        default => '',
    };

// All session-backed UI state has now been read. Release the lock before
// Asterisk, AMI, log, Favorites, and any background cache scheduling so
// connect/disconnect actions are never blocked by a status request.
$observationGeneration = $nativeSnapshot['generation'] ?? null;
$privateNodeGraceUntil = (float) ($_SESSION['private_node_grace_until'] ?? 0);
// Persist original session preferences/tracking, not observation-derived target hints.
foreach (array_unique(array_merge(array_keys($originalStatusSession), array_keys($overlaidStatusSession))) as $key) {
    if (array_key_exists($key, $originalStatusSession) === array_key_exists($key, $overlaidStatusSession) &&
        ($originalStatusSession[$key] ?? null) === ($overlaidStatusSession[$key] ?? null)) continue;
    if (array_key_exists($key, $originalStatusSession)) $_SESSION[$key] = $originalStatusSession[$key];
    else unset($_SESSION[$key]);
}
session_write_close();

// Slow backend helpers are intentionally NOT executed on this request path.
// The browser needs fresh Asterisk/keyed state every poll, but helper health
// can be cached. connect.php writes fresh helper results immediately whenever
// this browser starts/tunes/stops a backend; a low-priority background refresh
// keeps the cache honest for external crashes or changes.
StatusHelperCache::maybeScheduleRefresh($helperPreferredKey);

$favorites = load_favorites_file(dirname(__DIR__) . '/data/favorites.txt');

$bmFallbackActive = $dmrActiveNetwork === 'BM'
    || ($dmrNetwork === 'BM' && $dmrReady)
    || $managedDvSwitchMode === 'BM';
$bmFallbackTarget = $dmrActiveTarget !== ''
    ? $dmrActiveTarget
    : ($managedDvSwitchMode === 'BM' ? $managedDvSwitchTarget : '');
$bmDefaults = [
    'available' => is_file(DeploymentContext::hardwareRoot() . '/bmtd/alltune2-bmtd-helper.sh'),
    'ok' => $bmFallbackActive,
    'active' => $bmFallbackActive,
    'target' => $bmFallbackTarget,
    'message' => '',
    'stfu_running' => $bmFallbackActive,
    'bmtd_running' => $bmFallbackActive,

    'pid' => '',
    'version' => '',
    'raw_output' => '',
];
$bmObservation = StatusHelperCache::observation('bm');
$bmSnapshot = $bmObservation['data'];
$bmReceive = session_may_have_bm_runtime($selectedMode, $lastMode, $dmrNetwork, $dmrActiveNetwork, $lastStatus)
    ? array_replace($bmDefaults, $bmSnapshot ?? [])
    : array_replace($bmDefaults, [
        'available' => false,
        'ok' => false,
        'active' => false,
        'target' => '',
        'message' => '',
        'stfu_running' => false,
        'bmtd_running' => false,
    ]);
if (!array_key_exists('stfu_running', $bmSnapshot ?? []) && array_key_exists('bmtd_running', $bmReceive)) {
    $bmReceive['stfu_running'] = !empty($bmReceive['bmtd_running']);
}

$tgifFallbackActive = $dmrActiveNetwork === 'TGIF'
    || ($dmrNetwork === 'TGIF' && $dmrReady)
    || $managedDvSwitchMode === 'TGIF';
$tgifFallbackTarget = $dmrActiveTarget !== ''
    ? $dmrActiveTarget
    : ($managedDvSwitchMode === 'TGIF' ? $managedDvSwitchTarget : '');
$tgifDefaults = [
    'available' => is_file(DeploymentContext::hardwareRoot() . '/tgif/alltune2-tgifd-helper.sh'),
    'ok' => $tgifFallbackActive,
    'active' => $tgifFallbackActive,
    'target' => $tgifFallbackTarget,
    'message' => '',
    'tgif_running' => $tgifFallbackActive,


    'pid' => '',
    'version' => '',
    'raw_output' => '',
];
$tgifObservation = StatusHelperCache::observation('tgif');
$tgifd = array_replace($tgifDefaults, $tgifObservation['data'] ?? []);

$m17FallbackActive = $managedDvSwitchMode === 'M17' || $lastMode === 'M17';
$m17Observation = StatusHelperCache::observation('m17');
$m17Snapshot = $m17Observation['data'];
$m17Helper = $m17Snapshot ?? [
    'ok' => $m17FallbackActive,
    'active' => $m17FallbackActive,
    'running' => $m17FallbackActive,
    'ready' => false,
    'audio_recovered' => false,
    'target' => $m17FallbackActive ? $lastTarget : '',
    'message' => '',
];

$ipsc3FallbackActive = $managedDvSwitchMode === 'IPSC3' || $lastMode === 'IPSC3';
$ipsc3Observation = StatusHelperCache::observation('ipsc3');
$ipsc3Helper = $ipsc3Observation['data'] ?? [
    'ok' => $ipsc3FallbackActive,
    'active' => $ipsc3FallbackActive,
    'target' => $ipsc3FallbackActive ? ($managedDvSwitchTarget !== '' ? $managedDvSwitchTarget : $lastTarget) : '',
    'ipsc3d_running' => $ipsc3FallbackActive,

    'private_node_linked' => false,
    'pid' => '',
    'message' => '',
];


if ($bmReceive['active']) {
    $dmrNetwork = 'BM';
    $dmrReady = true;
    $dmrActiveNetwork = 'BM';
    $dmrActiveTarget = $bmReceive['target'];
    $dvswitchLinkActive = true;
    $lastMode = 'BM';
    $managedDvSwitchMode = 'BM';
    $managedDvSwitchTarget = $bmReceive['target'];

    if ($bmReceive['target'] !== '') {
        $lastTarget = $bmReceive['target'];
        $pendingTarget = $bmReceive['target'];
        $lastStatus = 'CONNECTED: TG ' . $bmReceive['target'] . ' (BM)';
    } else {
        $lastStatus = 'CONNECTED: BM';
    }
}

if ($tgifd['active']) {
    $dmrNetwork = 'TGIF';
    $dmrReady = true;
    $dmrActiveNetwork = 'TGIF';
    $dmrActiveTarget = $tgifd['target'];
    $dvswitchLinkActive = true;
    $lastMode = 'TGIF';
    if ($tgifd['target'] !== '') {
        $lastTarget = $tgifd['target'];
        $pendingTarget = $tgifd['target'];
        $lastStatus = 'CONNECTED: TG ' . $tgifd['target'] . ' (TGIF)';
    }
}

if (!empty($ipsc3Helper['active'])) {
    $ipsc3Target = trim((string) ($ipsc3Helper['target'] ?? ''));
    $observedSlot = (string) ($ipsc3Helper['slot'] ?? '');
    if (($ipsc3Helper['target_verified'] ?? false) === true && in_array($observedSlot, ['1', '2'], true)) {
        $ipsc3ActiveSlot = $observedSlot;
    }

    $dmrNetwork = 'IPSC3';
    $dmrReady = true;
    $dmrActiveNetwork = 'IPSC3';
    $dmrActiveTarget = $ipsc3Target;
    $dvswitchLinkActive = true;
    $lastMode = 'IPSC3';
    $managedDvSwitchMode = 'IPSC3';
    $managedDvSwitchTarget = $ipsc3Target;

    if ($ipsc3Target !== '') {
        $lastTarget = $ipsc3Target;
        $pendingTarget = $ipsc3Target;
        $lastStatus = 'CONNECTED: TG ' . $ipsc3Target . ' (IPSC3)';
    } else {
        $lastStatus = 'CONNECTED: IPSC3';
    }
}

$bmState = 'Idle';
$tgifState = 'Idle';
$ipsc3State = 'Idle';
$ysfState = 'Idle';
$dstarState = 'Idle';
$p25State = 'Idle';
$nxdnState = 'Idle';
$allstarState = 'No links';
$bmKeyed = false;
$tgifKeyed = false;
$ysfKeyed = false;
$dstarKeyed = false;
$p25Keyed = false;
$nxdnKeyed = false;
$allstarKeyed = false;

if ($bmReceive['active'] && $bmReceive['target'] !== '') {
    $bmState = 'Connected: TG ' . $bmReceive['target'];
} elseif ($dmrActiveNetwork === 'BM' && $dmrActiveTarget !== '') {
    $bmState = 'Connected: TG ' . $dmrActiveTarget;
} elseif ($dmrNetwork === 'BM' && $dmrReady && str_starts_with(strtoupper($lastStatus), 'WAITING: BM READY')) {
    $bmState = 'Ready';
} elseif ($dmrNetwork === 'BM' && !$dmrReady) {
    $bmState = 'Preparing';
}

if ($tgifd['active'] && $tgifd['target'] !== '') {
    $tgifState = 'Connected: TG ' . $tgifd['target'];
} elseif ($dmrActiveNetwork === 'TGIF' && $dmrActiveTarget !== '') {
    $tgifState = 'Connected: TG ' . $dmrActiveTarget;
} elseif ($dmrNetwork === 'TGIF' && $dmrReady && str_starts_with(strtoupper($lastStatus), 'WAITING: TGIF READY')) {
    $tgifState = 'Ready';
} elseif ($dmrNetwork === 'TGIF' && !$dmrReady) {
    $tgifState = 'Preparing';
}

if (!empty($ipsc3Helper['active'])) {
    $ipsc3Target = trim((string) ($ipsc3Helper['target'] ?? ''));
    $ipsc3State = $ipsc3Target !== ''
        ? 'Connected: TG ' . $ipsc3Target
        : 'Connected';
}

if ($managedDvSwitchMode === 'YSF' && $managedDvSwitchTarget !== '') {
    $ysfState = 'Connected: ' . $managedDvSwitchTarget;
}

if ($managedDvSwitchMode === 'DSTAR' && $managedDvSwitchTarget !== '') {
    $dstarState = 'Connected: ' . $managedDvSwitchTarget;
}

if ($managedDvSwitchMode === 'P25' && $managedDvSwitchTarget !== '') {
    $p25State = 'Connected: ' . $managedDvSwitchTarget;
}

if ($managedDvSwitchMode === 'NXDN' && $managedDvSwitchTarget !== '') {
    $nxdnState = 'Connected: ' . $managedDvSwitchTarget;
}

$nodeTxActive = rpt_stats_node_tx_active($myNode);

$liveAllstar = fetch_live_allstar_links_via_ami($myNode);
if ($liveAllstar['available']) {
    $allstarConnectedNodes = add_pure_iax_channel_links($liveAllstar['links'], $myNode);
    $allstarConnectedNodes = mark_all_connected_allstar_links_keyed_from_node_tx($allstarConnectedNodes, $nodeTxActive);

    // Reopen only long enough to persist the three tracking arrays.
    \App\Support\AppSession::start();
    LifecycleAuthority::withObservation(static function (?string $current) use ($observationGeneration, $allstarConnectedNodes): void {
        if ($current !== null && $current === $observationGeneration) {
            sync_live_allstar_tracking($allstarConnectedNodes);
        }
    });
    session_write_close();
} else {
    $allstarConnectedNodes = build_tracked_allstar_connected_nodes(
        $lastMode,
        $lastTarget,
        $autoloadDvSwitchMode
    );
    $allstarConnectedNodes = mark_all_connected_allstar_links_keyed_from_node_tx($allstarConnectedNodes, $nodeTxActive);
}

$allstarConnectedNodes = enrich_allstar_connected_nodes($allstarConnectedNodes);

$privateNodeLinkChecked = trim($dvSwitchNode) !== '' && !empty($liveAllstar['available']);
$privateNodeLinked = $privateNodeLinkChecked && allstar_links_contain_node($allstarConnectedNodes, $dvSwitchNode);

// A live snapshot is authoritative for the displayed active private-link mode.
// Do not persist this poll snapshot back into the session; an action may have
// completed while the status request was reading Asterisk.
if ($privateNodeLinkChecked) {
    $dvswitchActiveMode = '';
    foreach ($allstarConnectedNodes as $link) {
        if (!empty($link['is_live']) && (string) ($link['node'] ?? '') === $dvSwitchNode) {
            $liveMode = (string) ($link['link_mode'] ?? '');
            if (in_array($liveMode, ['transceive', 'local_monitor'], true)) {
                $dvswitchActiveMode = $liveMode;
                break;
            }
        }
    }
}

$m17ActiveForPrivateLink = !empty($m17Helper['active']);
if ($m17ActiveForPrivateLink) {
    $dvswitchLinkActive = true;
    $m17Target = trim((string) ($m17Helper['target'] ?? ''));
    $managedDvSwitchMode = 'M17';
    if ($m17Target !== '') {
        $managedDvSwitchTarget = $m17Target;
        $lastMode = 'M17';
        $lastTarget = $m17Target;
    }
}

$privateNodeLinkLost = $privateNodeLinkChecked
    && microtime(true) >= $privateNodeGraceUntil
    && !$privateNodeLinked
    && (
        $m17ActiveForPrivateLink
        || managed_session_needs_configured_private_node(
            $managedDvSwitchMode,
            $dmrNetwork,
            $dmrActiveNetwork,
            $dmrReady,
            $dvswitchLinkActive,
            $bmReceive,
            $tgifd
        )
    );

if ($allstarConnectedNodes !== []) {
    $allstarState = 'Connected: ' . count($allstarConnectedNodes);
}

$dvswitchNodeKeyed = false;

foreach ($allstarConnectedNodes as $link) {
    $lastKeyedRaw = trim((string) ($link['last_keyed'] ?? '-1'));
    $recentlyKeyed = preg_match('/^-?\\d+$/', $lastKeyedRaw) === 1
        && (int) $lastKeyedRaw >= 0
        && (int) $lastKeyedRaw <= 5;

    $isKeyed = !empty($link['keyed']) || $recentlyKeyed;
    if ($isKeyed) {
        $allstarKeyed = true;
    }

    $linkNode = trim((string) ($link['node'] ?? ''));
    if ($dvSwitchNode !== '' && $linkNode === $dvSwitchNode && $isKeyed) {
        $dvswitchNodeKeyed = true;
    }
}

$bmActive = $dmrActiveNetwork === 'BM' || ($dmrNetwork === 'BM' && $dmrReady) || $bmReceive['active'];
$tgifActive = $dmrActiveNetwork === 'TGIF' || ($dmrNetwork === 'TGIF' && $dmrReady) || $tgifd['active'];
$ipsc3Active = !empty($ipsc3Helper['active']);
$ysfActive = is_array($ysfObservation) && $ysfObservation['phase']==='active' && $managedDvSwitchMode==='YSF' && $managedDvSwitchTarget===$ysfObservation['target'];
$ysfState=$ysfActive ? 'Connected: '.$ysfObservation['target'] : 'Idle';
$dstarActive = is_array($dstarObservation) && $dstarObservation['phase']==='active' && $managedDvSwitchMode==='DSTAR' && $managedDvSwitchTarget===$dstarObservation['target'];
$dstarState=$dstarActive ? 'Connected: '.$dstarObservation['target'] : 'Idle';
$p25Active = is_array($p25Observation) && $p25Observation['phase']==='active' && $managedDvSwitchMode === 'P25' && $managedDvSwitchTarget === $p25Observation['target'];
if (!$p25Active) $p25State = 'Idle';
$nxdnActive = is_array($nxdnObservation) && $nxdnObservation['phase']==='active' && $managedDvSwitchMode === 'NXDN' && $managedDvSwitchTarget === $nxdnObservation['target'];
if (!$nxdnActive) $nxdnState = 'Idle';

if ($privateNodeLinkLost) {
    $dvswitchLinkActive = false;
    $dmrReady = false;
    $dmrNetwork = '';
    $dmrActiveNetwork = '';
    $dmrActiveTarget = '';
    $managedDvSwitchMode = '';
    $managedDvSwitchTarget = '';
    $bmActive = false;
    $tgifActive = false;
    $ipsc3Active = false;
    $ysfActive = false;
    $dstarActive = false;
    $p25Active = false;
    $nxdnActive = false;
    $bmState = 'Idle';
    $tgifState = 'Idle';
    $ipsc3State = 'Idle';
    $ysfState = 'Idle';
    $dstarState = 'Idle';
    $p25State = 'Idle';
    $nxdnState = 'Idle';
    $lastStatus = 'IDLE - NO CONNECTIONS';
}

// Verified pending-recovery observations override stale session display hints.
// This is display-only: the explicit action endpoint owns all recovery work.
$recoveryPending = [];
foreach ([
    'BM' => $bmSnapshot,
    'TGIF' => $tgifd,
    'IPSC3' => $ipsc3Helper,
    'M17' => $m17Helper,
] as $backend => $observation) {
    if (($observation['ok'] ?? false) === true && ($observation['recovery_pending'] ?? false) === true) {
        $recoveryPending[] = $backend;
    }
}
if (in_array('BM', $recoveryPending, true)) {
    $bmActive = false;
    $bmState = 'Recovery pending';
}
if (in_array('TGIF', $recoveryPending, true)) {
    $tgifActive = false;
    $tgifState = 'Recovery pending';
}
if (in_array('IPSC3', $recoveryPending, true)) {
    $ipsc3Active = false;
    $ipsc3State = 'Recovery pending';
}
if (is_array($p25Observation) && $p25Observation['phase']==='recovery') {
    $recoveryPending[]='P25'; $p25Active=false; $p25State='Recovery pending';
}
if (is_array($nxdnObservation) && $nxdnObservation['phase']==='recovery') {
    $recoveryPending[]='NXDN'; $nxdnActive=false; $nxdnState='Recovery pending';
}
if (is_array($ysfObservation) && $ysfObservation['phase']==='recovery') {
    $recoveryPending[]='YSF'; $ysfActive=false; $ysfState='Recovery pending';
}
if (is_array($dstarObservation) && $dstarObservation['phase']==='recovery') {
    $recoveryPending[]='DSTAR'; $dstarActive=false; $dstarState='Recovery pending';
}
if ($recoveryPending !== []) {
    $lastStatus = 'ERROR: NATIVE RECOVERY PENDING (' . implode(', ', $recoveryPending) . ')';
    // Do not invite an automatic browser cleanup retry of a retained marker.
    $privateNodeLinkLost = false;
}

// A failed read-only snapshot is UNKNOWN, not evidence of a disconnect.
// Preserve recovery labels when the privileged observer established them.
if ($p25ObservationMissing) $p25State = 'Status unavailable';
if ($nxdnObservationMissing) $nxdnState = 'Status unavailable';
if ($ysfObservationMissing) $ysfState = 'Status unavailable';
if ($dstarObservationMissing) $dstarState = 'Status unavailable';

// A connected backend with lost/truncated session-log provenance does not
// imply an unkeyed radio.  Explicitly display unknown activity instead.
if ($p25Active && empty($p25Observation['activity_verified'])) $p25State .= ' (activity unavailable)';
if ($nxdnActive && empty($nxdnObservation['activity_verified'])) $nxdnState .= ' (activity unavailable)';
if ($ysfActive && empty($ysfObservation['activity_verified'])) $ysfState .= ' (activity unavailable)';
if ($dstarActive && empty($dstarObservation['activity_verified'])) $dstarState .= ' (activity unavailable)';

$nodeTxOrDvSwitchKeyed = $nodeTxActive || $dvswitchNodeKeyed;

$bmKeyed = $bmActive && $nodeTxOrDvSwitchKeyed;
$tgifKeyed = $tgifActive && $nodeTxOrDvSwitchKeyed;
$ipsc3Keyed = $ipsc3Active && $nodeTxOrDvSwitchKeyed;
$ysfKeyed = $ysfActive && ($ysfObservation['rx'] || $ysfObservation['tx']);
$dstarKeyed = $dstarActive && ($dstarObservation['rx'] || $dstarObservation['tx']);
$p25Keyed = $p25Active && ($p25Observation['rx'] || $p25Observation['tx']);
$nxdnKeyed = $nxdnActive && ($nxdnObservation['rx'] || $nxdnObservation['tx']);


$activity = [];

if ($lastMode !== '') {
    $activity[] = [
        'label' => 'Last Mode',
        'value' => $lastMode,
    ];
}

if ($lastTarget !== '') {
    $activity[] = [
        'label' => 'Last Target',
        'value' => $lastTarget,
    ];
}

if ($pendingTarget !== '') {
    $activity[] = [
        'label' => 'Pending Target',
        'value' => $pendingTarget,
    ];
}

$dmrActivityValue = $bmReceive['active']
    ? 'BM (TG ' . $bmReceive['target'] . ' Receive)'
    : ($dmrActiveNetwork !== ''
        ? $dmrActiveNetwork . ($dmrActiveTarget !== '' ? ' (TG ' . $dmrActiveTarget . ')' : '')
        : ($dmrNetwork !== ''
            ? $dmrNetwork . ($dmrReady ? ' (Ready)' : ' (Preparing)')
            : ''));

if ($dmrActivityValue !== '') {
    $activity[] = [
        'label' => 'DMR Network',
        'value' => $dmrActivityValue,
    ];
} elseif (is_managed_digital_mode($managedDvSwitchMode) && $managedDvSwitchTarget !== '') {
    $activity[] = [
        'label' => 'Digital Network',
        'value' => managed_digital_mode_label($managedDvSwitchMode) . ' (' . $managedDvSwitchTarget . ')',
    ];
}

$activity[] = [
    'label' => 'DVSwitch Auto-Load',
    'value' => $autoloadDvSwitch
        ? 'Enabled' . ($dvSwitchNode !== '' ? ' (' . $dvSwitchNode . ')' : '')
        : 'Disabled',
];

$activity[] = [
    'label' => 'Link Mode',
    'value' => autoload_dvswitch_mode_label($autoloadDvSwitchMode),
];

if ($dvswitchActiveMode !== '') {
    $activity[] = [
        'label' => 'DVSwitch Active Link Mode',
        'value' => active_dvswitch_mode_label($dvswitchActiveMode),
    ];
}

$activity[] = [
    'label' => 'DVSwitch Link Active',
    'value' => $dvswitchLinkActive ? 'Yes' : 'No',
];

$activity[] = [
    'label' => 'Disconnect Before Connect',
    'value' => $disconnectBeforeConnect ? 'Enabled' : 'Disabled',
];

$activity[] = [
    'label' => 'Current Status',
    'value' => $lastStatus,
];

// Session fallback is a hint for existing link bookkeeping, not proof of health.
if (in_array('M17', $recoveryPending, true)) {
    $m17Helper['active'] = false;
    $m17Helper['ready'] = false;
}
$m17DisplayState = in_array('M17', $recoveryPending, true) ? 'Recovery pending' : ($m17Snapshot === null
    ? 'Checking status'
    : (!empty($m17Helper['active'])
        ? 'Connected: ' . (string) ($m17Helper['target'] ?? '')
        : (!empty($m17Helper['running']) ? 'Starting/Stopping' : (empty($m17Helper['ok']) ? 'Status unavailable' : 'Idle'))));
$networkStatus = [
    'm17' => [
        'state' => $m17DisplayState,
        'label' => $m17DisplayState,
        'status_verified' => $m17Observation['verified'],
        'status' => trim((string) ($m17Helper['message'] ?? '')),
        'active' => !empty($m17Helper['active']),
        'running' => !empty($m17Helper['running']),
        'ready' => $m17Observation['verified'] && !empty($m17Helper['ready']),
        'audio_recovered' => !empty($m17Helper['audio_recovered']),
        'recovery_pending' => $m17Helper['recovery_pending'] ?? null,
        'keyed' => !empty($m17Helper['active']) && $nodeTxActive,
        'target' => (string) ($m17Helper['target'] ?? ''),
    ],
    'ipsc3' => [
        'state' => $ipsc3State,
        'label' => $ipsc3State,
        'status' => $ipsc3State,
        'active' => $ipsc3Active,
        'ipsc3_slot' => $ipsc3ActiveSlot,
        'target_verified' => $ipsc3Helper['target_verified'] ?? null,
        'target_config_matches' => $ipsc3Helper['target_config_matches'] ?? null,
        'keyed' => $ipsc3Keyed,
        'target' => trim((string) ($ipsc3Helper['target'] ?? '')),
    ],
    'brandmeister' => [
        'state' => $bmState,
        'label' => $bmState,
        'status' => $bmState,
        'active' => $bmActive,
        'receive_mode_active' => $bmReceive['active'],
        'receive_mode_target' => $bmReceive['target'],
        'keyed' => $bmKeyed,
    ],
    'tgif' => [
        'state' => $tgifState,
        'label' => $tgifState,
        'status' => $tgifState,
        'active' => $tgifActive,
        'keyed' => $tgifKeyed,
    ],
    'ysf' => [
        'state' => $ysfState,
        'label' => $ysfState,
        'status' => $ysfState,
        'active' => $ysfActive,
        'keyed' => $ysfKeyed,
        'target' => $ysfActive ? $ysfObservation['target'] : '',
        'rx' => $ysfActive && $ysfObservation['rx'],
        'tx' => $ysfActive && $ysfObservation['tx'],
        'activity_verified' => $ysfActive && !empty($ysfObservation['activity_verified']),
    ],
    'dstar' => [
        'state' => $dstarState,
        'label' => $dstarState,
        'status' => $dstarState,
        'active' => $dstarActive,
        'keyed' => $dstarKeyed,
        'target' => $dstarActive ? $dstarObservation['target'] : '',
        'rx' => $dstarActive && $dstarObservation['rx'],
        'tx' => $dstarActive && $dstarObservation['tx'],
        'activity_verified' => $dstarActive && !empty($dstarObservation['activity_verified']),
    ],
    'p25' => [
        'state' => $p25State,
        'label' => $p25State,
        'status' => $p25State,
        'active' => $p25Active,
        'keyed' => $p25Keyed,
        'target' => $p25Active ? $p25Observation['target'] : '',
        'rx' => $p25Active && $p25Observation['rx'],
        'tx' => $p25Active && $p25Observation['tx'],
        'activity_verified' => $p25Active && !empty($p25Observation['activity_verified']),
    ],
    'nxdn' => [
        'state' => $nxdnState,
        'label' => $nxdnState,
        'status' => $nxdnState,
        'active' => $nxdnActive,
        'keyed' => $nxdnKeyed,
        'target' => $nxdnActive ? $nxdnObservation['target'] : '',
        'rx' => $nxdnActive && $nxdnObservation['rx'],
        'tx' => $nxdnActive && $nxdnObservation['tx'],
        'activity_verified' => $nxdnActive && !empty($nxdnObservation['activity_verified']),
    ],
    'allstar' => [
        'state' => $allstarState,
        'label' => $allstarState,
        'status' => $allstarState,
        'connected_nodes_count' => count($allstarConnectedNodes),
        'connected_nodes' => $allstarConnectedNodes,
        'keyed' => $allstarKeyed,
    ],
];

// Keep the established live keyed/activity path independent of cached health.
// Publish provenance, not the raw helper data (which may include private fields).
foreach ([
    'brandmeister' => $bmObservation,
    'tgif' => $tgifObservation,
    'ipsc3' => $ipsc3Observation,
    'm17' => $m17Observation,
] as $networkKey => $observation) {
    unset($observation['data']);
    $networkStatus[$networkKey]['observation'] = $observation;
    $networkStatus[$networkKey]['status_verified'] = $observation['verified'];
}

// Do not authorize cleanup from observations spanning a transition.
$stableGeneration = LifecycleAuthority::observe();
// An unavailable observation is not a verified disconnect. Keep the
// generation-based cleanup gate unchanged; give the browser explicit provenance.
$statusObservation = match (true) {
    $migrationBlocked => 'legacy_route_invalid',
    $reflectorTransition || $stableGeneration === null || $stableGeneration !== $observationGeneration => 'transition',
    $reflectorConflict => 'conflicting_owners',
    ($p25ObservationMissing || $nxdnObservationMissing || $ysfObservationMissing || $dstarObservationMissing) && $recoveryPending !== [] => 'recovery_observation_partial',
    $p25ObservationMissing || $nxdnObservationMissing || $ysfObservationMissing || $dstarObservationMissing => 'native_observation_unavailable',
    default => 'verified',
};
if ($migrationBlocked || $reflectorTransition || $reflectorConflict || $p25ObservationMissing || $nxdnObservationMissing || $ysfObservationMissing || $dstarObservationMissing || $stableGeneration === null || $stableGeneration !== $observationGeneration) {
    $stableGeneration = null;
    $privateNodeLinkLost = false;
}

if ($migrationBlocked) $lastStatus = 'ERROR: PRE-UPGRADE ROUTE NOT RETIRED; TRANSITION BLOCKED';

$payload = [
    'lifecycle_generation' => $stableGeneration,
    'status_observation' => $statusObservation,
    'recovery_pending' => $recoveryPending,
    'legacy_recovery_pending' => $legacyRecoveryPending,
    'ok' => true,
    'status' => $lastStatus,
    'status_text' => $lastStatus,
    'last_status' => $lastStatus,

    'system' => [
        'status_text' => $lastStatus,
        'selected_mode' => $selectedMode,
        'last_mode' => $lastMode,
        'last_target' => $lastTarget,
        'managed_dvswitch_mode' => $managedDvSwitchMode,
        'managed_dvswitch_target' => $managedDvSwitchTarget,
        'legacy_recovery_pending' => $legacyRecoveryPending,
        'pending_target' => $pendingTarget,
        'autoload_dvswitch' => $autoloadDvSwitch,
        'autoload_dvswitch_mode' => $autoloadDvSwitchMode,
        'dvswitch_active_mode' => $dvswitchActiveMode,
        'disconnect_before_connect' => $disconnectBeforeConnect,
        'dmr_network' => $dmrNetwork,
        'dmr_ready' => $dmrReady,
        'dmr_active_network' => $dmrActiveNetwork,
        'dmr_active_target' => $dmrActiveTarget,
        'ipsc3_server' => $ipsc3ActiveServer,
        'ipsc3_slot' => $ipsc3ActiveSlot,
        'dvswitch_link_active' => $dvswitchLinkActive,
        'private_node_link_checked' => $privateNodeLinkChecked,
        'private_node_linked' => $privateNodeLinked,
        'private_node_link_lost' => $privateNodeLinkLost,
    ],

    'selected_mode' => $selectedMode,
    'last_mode' => $lastMode,
    'last_target' => $lastTarget,
    'pending_target' => $pendingTarget,
    'autoload_dvswitch' => $autoloadDvSwitch,
    'autoload_dvswitch_mode' => $autoloadDvSwitchMode,
    'dvswitch_active_mode' => $dvswitchActiveMode,
    'disconnect_before_connect' => $disconnectBeforeConnect,
    'dmr_network' => $dmrNetwork,
    'dmr_ready' => $dmrReady,
    'dmr_active_network' => $dmrActiveNetwork,
    'dmr_active_target' => $dmrActiveTarget,
    'ipsc3_server' => $ipsc3ActiveServer,
    'ipsc3_slot' => $ipsc3ActiveSlot,
    'dvswitch_link_active' => $dvswitchLinkActive,
    'private_node_link_checked' => $privateNodeLinkChecked,
    'private_node_linked' => $privateNodeLinked,
    'private_node_link_lost' => $privateNodeLinkLost,

    'bm_receive' => [
        'recovery_pending' => $bmSnapshot['recovery_pending'] ?? null,
        'available' => $bmReceive['available'],
        'ok' => $bmReceive['ok'],
        'active' => $bmReceive['active'],
        'target' => $bmReceive['target'],
        'message' => $bmReceive['message'],
        'stfu_running' => $bmReceive['stfu_running'],

        'pid' => $bmReceive['pid'],
        'version' => $bmReceive['version'],
    ],


    'ipsc3d' => [
        'recovery_pending' => $ipsc3Helper['recovery_pending'] ?? null,
        'available' => is_file(DeploymentContext::hardwareRoot() . '/ipsc3/alltune2-ipsc3d-helper.sh') && (is_file(DeploymentContext::hardwareRoot() . '/ipsc3/bin/ipsc3d-arm64') || is_file(DeploymentContext::hardwareRoot() . '/ipsc3/bin/ipsc3d-amd64')) && is_file(DeploymentContext::hardwareRoot() . '/ipsc3/config/ipsc3d.ini'),
        'ok' => !empty($ipsc3Helper['ok']),
        'active' => !empty($ipsc3Helper['active']),
        'target' => trim((string) ($ipsc3Helper['target'] ?? '')),
        'message' => trim((string) ($ipsc3Helper['message'] ?? '')),
        'ipsc3d_running' => !empty($ipsc3Helper['ipsc3d_running']),

        'private_node_linked' => !empty($ipsc3Helper['private_node_linked']),
        'pid' => trim((string) ($ipsc3Helper['pid'] ?? '')),
    ],

    'tgifd' => [
        'recovery_pending' => $tgifd['recovery_pending'] ?? null,
        'available' => $tgifd['available'],
        'ok' => $tgifd['ok'],
        'active' => $tgifd['active'],
        'target' => $tgifd['target'],
        'message' => $tgifd['message'],
        'tgif_running' => $tgifd['tgif_running'],


        'pid' => $tgifd['pid'],
    ],

    'config' => [
        'path' => $config->path(),
        'exists' => $config->exists(),
        'mynode' => $myNode,
        'dvswitch_node' => $dvSwitchNode,
        'has_bm_password' => $config->has('BM_SelfcarePassword'),
        'has_tgif_key' => $config->has('TGIF_HotspotSecurityKey'),
        'dstar_enabled' => config_flag_enabled($config, 'DSTAR_ENABLED'),
        'p25_enabled' => config_flag_enabled($config, 'P25_ENABLED'),
        'nxdn_enabled' => config_flag_enabled($config, 'NXDN_ENABLED'),
        'bm_password_masked' => mask_value($config->getString('BM_SelfcarePassword', '')),
        'tgif_key_masked' => mask_value($config->getString('TGIF_HotspotSecurityKey', '')),
    ],

    'favorites' => $favorites,
    'favorites_count' => count($favorites),

    'networks' => $networkStatus,
    'm17' => $networkStatus['m17'],
    'ipsc3' => $networkStatus['ipsc3'],

    'brandmeister' => $networkStatus['brandmeister'],
    'tgif' => $networkStatus['tgif'],
    'ysf' => $networkStatus['ysf'],
    'dstar' => $networkStatus['dstar'],
    'p25' => $networkStatus['p25'],
    'nxdn' => $networkStatus['nxdn'],

    'allstar' => $networkStatus['allstar'] + [
        'local_nodes' => array_values(array_filter([
            $myNode,
            $dvSwitchNode,
        ])),
    ],

    'activity' => $activity,
];

respond($payload);
