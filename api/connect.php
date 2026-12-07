<?php
declare(strict_types=1);

require_once dirname(__DIR__) . '/app/Support/AppSession.php';
\App\Support\AppSession::start();

require_once dirname(__DIR__) . '/app/Support/Config.php';
require_once dirname(__DIR__) . '/app/Support/AppAuth.php';
require_once dirname(__DIR__) . '/app/Support/ApiAuthGuard.php';
require_once dirname(__DIR__) . '/app/Support/StatusHelperCache.php';

require_once dirname(__DIR__) . '/app/Support/LifecycleAuthority.php';

use App\Support\LifecycleAuthority;
use App\Support\ApiAuthGuard;
use App\Support\Config;
use App\Support\StatusHelperCache;

header('Content-Type: application/json');

$config = new Config(dirname(__DIR__) . '/config.ini');
ApiAuthGuard::requireLoginIfEnabled($config);

$GLOBALS['bm_receive_status_cache'] = null;
$GLOBALS['tgifd_status_cache'] = null;

function respond(array $payload, int $statusCode = 200): never
{
    http_response_code($statusCode);
    echo json_encode($payload, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES);
    exit;
}

function request_data(): array
{
    $contentType = $_SERVER['CONTENT_TYPE'] ?? '';
    $raw = file_get_contents('php://input');

    if (stripos($contentType, 'application/json') !== false && $raw !== false && trim($raw) !== '') {
        $decoded = json_decode($raw, true);
        if (is_array($decoded)) {
            return $decoded;
        }
    }

    return $_POST;
}

function shell_run(string $command): string
{
    $output = shell_exec($command . ' 2>&1');
    return is_string($output) ? trim($output) : '';
}

function bm_receive_helper_path(): string
{
    return '/var/www/html/alltune2/bmtd/alltune2-bmtd-helper.sh';
}

function bm_receive_run(string $action, ?string $target = null): array
{
    $helperPath = bm_receive_helper_path();
    $command = 'sudo ' . escapeshellarg($helperPath) . ' ' . escapeshellarg($action);

    if ($target !== null && $target !== '') {
        $command .= ' ' . escapeshellarg($target);
    }

    $output = shell_run($command);
    $decoded = json_decode($output, true);

    if (is_array($decoded)) {
        $GLOBALS['bm_receive_status_cache'] = $decoded;
        StatusHelperCache::put('bm', $decoded);
        return $decoded;
    }

    return [
        'ok' => false,
        'action' => $action,
        'message' => 'BM HELPER RETURNED INVALID JSON',
        'raw_output' => $output,
        'active' => false,
    ];
}

function bm_receive_status(bool $fresh = false): array
{
    if ($fresh) {
        $GLOBALS['bm_receive_status_cache'] = null;
    }

    $cached = $GLOBALS['bm_receive_status_cache'] ?? null;
    if (is_array($cached)) {
        return $cached;
    }
    return bm_receive_run('status');
}

function bm_receive_is_active(): bool
{
    $status = bm_receive_status();
    return !empty($status['active']);
}

function bm_receive_start(string $target): array
{
    return bm_receive_run('start', $target);
}

function bm_receive_tune(string $target): array
{
    return bm_receive_run('tune', $target);
}

/* Every BM/TGIF stop caller must observe the same failure contract.
 * Never clear session state or start another network after a rejected stop. */
function require_dmr_stop_result(array $result, string $runningKey, string $payloadKey, string $label): array
{
    if (($result['ok'] ?? false) !== true ||
        ($result['active'] ?? null) !== false ||
        ($result[$runningKey] ?? null) !== false ||
        ($result['recovery_pending'] ?? null) !== false) {
        $_SESSION['last_status'] = 'ERROR: ' . $label . ' STOP FAILED; DESTINATION NOT STARTED';
        respond(session_payload($_SESSION['last_status'], ['ok' => false, $payloadKey => $result]), 503);
    }
    return $result;
}

function bm_receive_stop(): array
{
    return require_dmr_stop_result(bm_receive_run('stop'), 'bmtd_running', 'bm_receive', 'BMTD');
}


function tgifd_helper_path(): string
{
    return '/var/www/html/alltune2/tgif/alltune2-tgifd-helper.sh';
}

function tgifd_run(string $action, ?string $target = null): array
{
    $helperPath = tgifd_helper_path();
    $command = 'sudo ' . escapeshellarg($helperPath) . ' ' . escapeshellarg($action);

    if ($target !== null && $target !== '') {
        $command .= ' ' . escapeshellarg($target);
    }

    $output = shell_run($command);
    $decoded = json_decode($output, true);

    if (is_array($decoded)) {
        $GLOBALS['tgifd_status_cache'] = $decoded;
        StatusHelperCache::put('tgif', $decoded);
        return $decoded;
    }

    return [
        'ok' => false,
        'action' => $action,
        'message' => 'TGIFD HELPER RETURNED INVALID JSON',
        'raw_output' => $output,
        'active' => false,
    ];
}

function tgifd_status(bool $fresh = false): array
{
    if ($fresh) {
        $GLOBALS['tgifd_status_cache'] = null;
    }

    $cached = $GLOBALS['tgifd_status_cache'] ?? null;
    if (is_array($cached)) {
        return $cached;
    }
    return tgifd_run('status');
}

function tgifd_is_active(): bool
{
    $status = tgifd_status();
    return !empty($status['active']);
}

function tgifd_start(string $target): array
{
    return tgifd_run('start', $target);
}

function tgifd_tune(string $target): array
{
    return tgifd_run('tune', $target);
}

function tgifd_stop(): array
{
    return require_dmr_stop_result(tgifd_run('stop'), 'tgif_running', 'tgifd', 'TGIFD');
}

// Root helper transfers the recovery marker and starts the destination in a
// single lifecycle operation. A fallback is allowed ONLY before any
// state was changed (unsupported native configuration). No blind retry after
// failed handoff. The API retains responsibility for verified private link mode.
function try_bm_tgif_handoff(string $source, string $target): ?array
{
    if (!in_array($source, ['BM', 'TGIF'], true)) {
        throw new LogicException('Unsupported handoff source');
    }
    $helper = $source === 'BM' ? bm_receive_helper_path() : tgifd_helper_path();
    $_SESSION['private_node_grace_until'] = microtime(true) + 30.0;
    $raw = shell_run('sudo ' . escapeshellarg($helper) . ' handoff ' . escapeshellarg($target));
    $result = json_decode($raw, true);
    if (is_array($result) && ($result['ok'] ?? null) === false && ($result['handoff_unavailable'] ?? null) === true) {
        return null;
    }
    // The result is from the DESTINATION helper; invalidate both cached owners.
    $GLOBALS['bm_receive_status_cache'] = null;
    $GLOBALS['tgifd_status_cache'] = null;
    $sourceStatus = $source === 'BM' ? bm_receive_status(true) : tgifd_status(true);
    $sourceKey = $source === 'BM' ? 'bmtd_running' : 'tgif_running';
    $runningKey = $source === 'BM' ? 'tgif_running' : 'bmtd_running';
    if (!is_array($result) || ($result['ok'] ?? null) !== true ||
        ($result['active'] ?? null) !== true || ($result[$runningKey] ?? null) !== true ||
        ($result['recovery_pending'] ?? null) !== false ||
        ($sourceStatus['ok'] ?? null) !== true || ($sourceStatus['active'] ?? null) !== false ||
        ($sourceStatus[$sourceKey] ?? null) !== false || ($sourceStatus['recovery_pending'] ?? null) !== false) {
        if ($source === 'BM') tgifd_status(true); else bm_receive_status(true);
        $_SESSION['last_status'] = 'ERROR: NATIVE HANDOFF FAILED; CHECK AUDIO RECOVERY';
        respond(session_payload($_SESSION['last_status'], ['ok' => false, 'handoff' => $result]), 503);
    }
    clear_runtime_targets();
    $GLOBALS[$source === 'BM' ? 'tgifd_status_cache' : 'bm_receive_status_cache'] = $result;
    StatusHelperCache::put($source === 'BM' ? 'tgif' : 'bm', $result);
    return $result;
}

// Extend the existing direct native-DMR handoff to IPSC3. The source
// helper owns retirement/marker transfer; PHP does not restore legacy audio
// or retry a failed transfer. Full stop/start remains a pre-mutation fallback.
function try_ipsc3_dmr_handoff(string $source, string $destination, string $target, string $slot, string $server): ?array
{
    $helpers = [
        'BM' => bm_receive_helper_path(),
        'TGIF' => tgifd_helper_path(),
        'IPSC3' => dirname(__DIR__) . '/ipsc3/alltune2-ipsc3d-helper.sh',
    ];
    $keys = ['BM' => 'bmtd_running', 'TGIF' => 'tgif_running', 'IPSC3' => 'ipsc3d_running'];
    if (!isset($helpers[$source], $helpers[$destination]) || $source === $destination ||
        ($source !== 'IPSC3' && $destination !== 'IPSC3')) {
        throw new LogicException('Unsupported IPSC3 handoff');
    }
    $command = 'sudo -n ' . escapeshellarg($helpers[$source]);
    if ($destination === 'IPSC3') {
        $command .= ' handoff-ipsc3 ' . escapeshellarg($target) . ' ' . escapeshellarg($slot) . ' ' . escapeshellarg($server);
    } else {
        $command .= ($destination === 'BM' ? ' handoff-bm ' : ' handoff-tgif ') . escapeshellarg($target);
    }
    $_SESSION['private_node_grace_until'] = microtime(true) + 30.0;
    $result = json_decode(shell_run($command), true);
    if (is_array($result) && ($result['ok'] ?? null) === false && ($result['handoff_unavailable'] ?? null) === true) {
        return null;
    }
    $GLOBALS['bm_receive_status_cache'] = null;
    $GLOBALS['tgifd_status_cache'] = null;
    $sourceStatus = match ($source) {
        'BM' => bm_receive_status(true),
        'TGIF' => tgifd_status(true),
        'IPSC3' => ipsc3d_runtime_status(),
    };
    if (!is_array($result) || ($result['ok'] ?? null) !== true ||
        ($result['active'] ?? null) !== true || ($result[$keys[$destination]] ?? null) !== true ||
        ($result['recovery_pending'] ?? null) !== false || ($result['target'] ?? null) !== $target ||
        ($sourceStatus['ok'] ?? null) !== true || ($sourceStatus['active'] ?? null) !== false ||
        ($sourceStatus[$keys[$source]] ?? null) !== false || ($sourceStatus['recovery_pending'] ?? null) !== false) {
        respond(session_payload('ERROR: NATIVE HANDOFF FAILED; CHECK AUDIO RECOVERY', ['ok' => false, 'handoff' => $result]), 503);
    }
    clear_runtime_targets();
    if ($destination === 'BM') $GLOBALS['bm_receive_status_cache'] = $result;
    if ($destination === 'TGIF') $GLOBALS['tgifd_status_cache'] = $result;
    StatusHelperCache::put(strtolower($destination), $result);
    return $result;
}

// Atomic native M17/DMR transfers own retirement and recovery inside the
// privileged helpers. Only an explicit pre-mutation fallback is retryable.
function try_m17_dmr_handoff(string $source, string $destination, string $target, string $slot, string $server): ?array
{
    $helpers = [
        'BM' => bm_receive_helper_path(), 'TGIF' => tgifd_helper_path(),
        'IPSC3' => dirname(__DIR__) . '/ipsc3/alltune2-ipsc3d-helper.sh',
        'M17' => dirname(__DIR__) . '/m17d/alltune2-m17d-helper.sh',
    ];
    $keys = ['BM' => 'bmtd_running', 'TGIF' => 'tgif_running', 'IPSC3' => 'ipsc3d_running', 'M17' => 'running'];
    if (!isset($helpers[$source], $helpers[$destination]) || $source === $destination ||
        ($source !== 'M17' && $destination !== 'M17')) {
        throw new LogicException('Unsupported M17 handoff');
    }
    $command = 'sudo -n ' . escapeshellarg($helpers[$source]) . ' handoff-' . strtolower($destination) . ' ' . escapeshellarg($target);
    if ($destination === 'IPSC3') $command .= ' ' . escapeshellarg($slot) . ' ' . escapeshellarg($server);
    $_SESSION['private_node_grace_until'] = microtime(true) + 30.0;
    $result = json_decode(shell_run($command), true);
    if (is_array($result) && ($result['ok'] ?? null) === false && ($result['handoff_unavailable'] ?? null) === true) {
        return null;
    }
    $GLOBALS['bm_receive_status_cache'] = null;
    $GLOBALS['tgifd_status_cache'] = null;
    $sourceStatus = match ($source) {
        'BM' => bm_receive_status(true), 'TGIF' => tgifd_status(true),
        'IPSC3' => ipsc3d_runtime_status(), 'M17' => m17d_runtime_status(),
    };
    if (!is_array($result) || ($result['ok'] ?? null) !== true ||
        ($result['active'] ?? null) !== true || ($result[$keys[$destination]] ?? null) !== true ||
        ($result['recovery_pending'] ?? null) !== false || ($result['target'] ?? null) !== $target ||
        ($destination === 'M17' && ($result['ready'] ?? null) !== true) ||
        ($sourceStatus['ok'] ?? null) !== true || ($sourceStatus['active'] ?? null) !== false ||
        ($sourceStatus[$keys[$source]] ?? null) !== false || ($sourceStatus['recovery_pending'] ?? null) !== false) {
        respond(session_payload('ERROR: NATIVE M17 HANDOFF FAILED; CHECK AUDIO RECOVERY', ['ok' => false, 'handoff' => $result]), 503);
    }
    clear_runtime_targets();
    if ($destination === 'BM') $GLOBALS['bm_receive_status_cache'] = $result;
    if ($destination === 'TGIF') $GLOBALS['tgifd_status_cache'] = $result;
    StatusHelperCache::put(strtolower($destination), $result);
    return $result;
}

function publish_m17_connection(string $target, array $result): never
{
    $_SESSION['selected_mode'] = 'M17';
    $_SESSION['last_mode'] = 'M17';
    $_SESSION['last_target'] = $target;
    $_SESSION['pending_target'] = $target;
    $_SESSION['private_node_grace_until'] = microtime(true) + 10.0;
    $_SESSION['last_status'] = 'CONNECTED: M17 ' . $target;
    respond(session_payload($_SESSION['last_status'], [
        'm17d' => $result,
        'm17' => ['state' => 'Connected: ' . $target, 'label' => 'Connected: ' . $target,
            'status' => 'Connected: ' . $target, 'active' => true, 'target' => $target],
    ]));
}

// Publish only after the helper result and configured private link have been
// verified. The same session vocabulary is used by status.php and the UI.
function publish_native_dmr_connection(string $mode, string $target, array $result, string $slot = '', string $server = ''): never
{
    $_SESSION['selected_mode'] = $mode;
    $_SESSION['last_mode'] = $mode;
    $_SESSION['last_target'] = $target;
    $_SESSION['pending_target'] = $target;
    $_SESSION['pending_tg'] = $target;
    $_SESSION['dmr_ready'] = true;
    $_SESSION['dmr_network'] = $mode;
    $_SESSION['dmr_active_network'] = $mode;
    $_SESSION['dmr_active_target'] = $target;
    $_SESSION['dvswitch_autoloaded'] = true;
    $_SESSION['private_node_grace_until'] = microtime(true) + 10.0;
    if ($mode === 'IPSC3') {
        $_SESSION['ipsc3_slot'] = $slot;
        $_SESSION['ipsc3_server'] = $server;
    }
    set_managed_dvswitch_state($mode, $target);
    $_SESSION['last_status'] = 'CONNECTED: TG ' . $target . ' (' . $mode . ')';
    $payloadKey = match ($mode) { 'BM' => 'bmtd', 'TGIF' => 'tgifd', 'IPSC3' => 'ipsc3d' };
    respond(session_payload($_SESSION['last_status'], [$payloadKey => $result]));
}

function m17d_run(string $action, ?string $target = null): array
{
    $script = dirname(__DIR__) . '/m17d/alltune2-m17d-helper.sh';
    $cmd = 'sudo -n ' . escapeshellarg($script) . ' ' . escapeshellarg($action);
    if ($target !== null) $cmd .= ' ' . escapeshellarg($target);
    $raw = shell_run($cmd);
    $result = json_decode($raw, true);
    if (is_array($result)) {
        StatusHelperCache::put('m17', $result);
        return $result;
    }
    return [
        'ok' => false, 'active' => false, 'running' => true, 'ready' => false, 'audio_recovered' => false, 'target' => '',
        'message' => 'M17D helper failed or did not return JSON.',
    ];
}

function ipsc3d_run(string $action, ?string $target = null, ?string $slot = null, ?string $server = null): array
{
    $script = dirname(__DIR__) . '/ipsc3/alltune2-ipsc3d-helper.sh';
    $cmd = 'sudo -n ' . escapeshellarg($script) . ' ' . escapeshellarg($action);

    if ($target !== null && $target !== '') {
        $cmd .= ' ' . escapeshellarg($target);
    }

    if ($slot !== null && $slot !== '') {
        $cmd .= ' ' . escapeshellarg($slot);
    }

    if ($server !== null && $server !== '') {
        $cmd .= ' ' . escapeshellarg($server);
    }

    $raw = shell_run($cmd);
    $result = json_decode($raw, true);

    if (is_array($result)) {
        if (($result['ok'] ?? false) === true) {
            StatusHelperCache::put('ipsc3', $result);
        } else {
            StatusHelperCache::recordFailure('ipsc3', 'command_failed', StatusHelperCache::revision('ipsc3'));
        }
        return $result;
    }

    return [
        'ok' => false,
        'active' => false,
        'target' => '',
        'ipsc3d_running' => true,
        'message' => 'IPSC3D helper failed or did not return JSON.',
        'raw_output' => $raw,
    ];
}

function m17d_status_running(array $status): bool
{
    return !empty($status['running']) || !empty($status['active']);
}

function ipsc3d_status_running(array $status): bool
{
    return !empty($status['ipsc3d_running']) || !empty($status['active']);
}

// A failed helper observation cannot establish that recovery completed.
function m17d_runtime_status(): array
{
    return m17d_run('status');
}

function ipsc3d_runtime_status(): array
{
    return ipsc3d_run('status');
}

// One fresh ownership inventory under the existing transition lock. Only
// running/pending owners need a detailed helper response. Never publish the
// minimal inactive observations to the display cache or reuse it across requests.
function collect_native_transition_observations(): array
{
    $inventory = json_decode(shell_run('sudo -n ' . escapeshellarg(bm_receive_helper_path()) . ' lifecycle-inventory'), true);
    $keys = ['BM' => 'bmtd_running', 'TGIF' => 'tgif_running', 'IPSC3' => 'ipsc3d_running', 'M17' => 'running'];
    if (!is_array($inventory) || count($inventory) !== count($keys)) {
        respond(['ok' => false, 'status_text' => 'ERROR: NATIVE OWNERSHIP INVENTORY UNVERIFIED; TRANSITION BLOCKED'], 503);
    }
    $observations = [];
    foreach ($keys as $mode => $key) {
        $probe = $inventory[$mode] ?? null;
        if (!is_array($probe) || ($probe['ok'] ?? null) !== true || ($probe['active'] ?? null) !== false ||
            !is_bool($probe[$key] ?? null) || !is_bool($probe['recovery_pending'] ?? null) ||
            ($probe[$key] && $probe['recovery_pending'])) {
            respond(['ok' => false, 'status_text' => 'ERROR: ' . $mode . ' OWNERSHIP INVENTORY UNVERIFIED; TRANSITION BLOCKED'], 503);
        }
        if ($probe[$key] || $probe['recovery_pending']) {
            $detail = match ($mode) {
                'BM' => bm_receive_status(true),
                'TGIF' => tgifd_status(true),
                'IPSC3' => ipsc3d_runtime_status(),
                'M17' => m17d_runtime_status(),
            };
            if (($detail['ok'] ?? null) !== true || !is_bool($detail['active'] ?? null) ||
                ($detail[$key] ?? null) !== $probe[$key] ||
                ($detail['recovery_pending'] ?? null) !== $probe['recovery_pending'] ||
                ($detail['active'] && !$probe[$key])) {
                respond(['ok' => false, 'status_text' => 'ERROR: ' . $mode . ' OWNERSHIP CHANGED; TRANSITION BLOCKED'], 503);
            }
            $probe = $detail;
        } else {
            if ($mode === 'BM') $GLOBALS['bm_receive_status_cache'] = $probe;
            if ($mode === 'TGIF') $GLOBALS['tgifd_status_cache'] = $probe;
        }
        $observations[$mode] = [$probe, $key];
    }
    return $observations;
}

function acquire_native_lifecycle_lock(): void
{
    if (!LifecycleAuthority::acquire()) {
        respond(['ok' => false, 'status_text' => 'ERROR: NODE TRANSITION BUSY OR LOCK UNAVAILABLE'], 409);
    }
}

function begin_native_lifecycle_transition(): void
{
    if (!LifecycleAuthority::advance()) {
        respond(['ok' => false, 'status_text' => 'ERROR: LIFECYCLE GENERATION UNAVAILABLE'], 503);
    }
}

function require_m17_status(): array
{
    $status = m17d_run('status');
    if (empty($status['ok'])) {
        respond(session_payload('ERROR: M17D STATUS UNAVAILABLE; TRANSITION BLOCKED', ['ok' => false, 'm17d' => $status]), 503);
    }
    return $status;
}

function require_ipsc3_status(): array
{
    $status = ipsc3d_run('status');
    if (empty($status['ok'])) {
        respond(session_payload('ERROR: IPSC3D STATUS UNAVAILABLE; TRANSITION BLOCKED', ['ok' => false, 'ipsc3d' => $status]), 503);
    }
    return $status;
}

function stop_m17_and_verify_recovery(): array
{
    $stopped = m17d_run('stop');
    if (empty($stopped['ok']) || m17d_status_running($stopped) || empty($stopped['audio_recovered']) || ($stopped['recovery_pending'] ?? null) !== false) {
        respond(session_payload('ERROR: M17 AUDIO PATH RECOVERY FAILED; DESTINATION NOT STARTED', ['ok' => false, 'm17d' => $stopped]), 503);
    }
    $verify = require_m17_status();
    if (m17d_status_running($verify) || empty($verify['audio_recovered']) || ($verify['recovery_pending'] ?? null) !== false) {
        respond(session_payload('ERROR: M17D STILL PRESENT OR AUDIO RECOVERY UNVERIFIED; DESTINATION NOT STARTED', ['ok' => false, 'm17d' => $verify]), 503);
    }
    return $stopped;
}

function stop_ipsc3_and_verify(): array
{
    $stopped = ipsc3d_run('stop');
    if (empty($stopped['ok']) || ipsc3d_status_running($stopped) || ($stopped['recovery_pending'] ?? null) !== false) {
        respond(session_payload('ERROR: IPSC3D STOP FAILED; DESTINATION NOT STARTED', ['ok' => false, 'ipsc3d' => $stopped]), 503);
    }
    $verify = require_ipsc3_status();
    if (ipsc3d_status_running($verify) || ($verify['recovery_pending'] ?? null) !== false) {
        respond(session_payload('ERROR: IPSC3D PROCESS STILL PRESENT; DESTINATION NOT STARTED', ['ok' => false, 'ipsc3d' => $verify]), 503);
    }
    return $stopped;
}

function asterisk_rpt_fun(string $node, string $digits): string
{
    $command = 'sudo /usr/sbin/asterisk -rx ' . escapeshellarg("rpt fun {$node} {$digits}");
    return shell_run($command);
}

function asterisk_rpt_cmd(string $node, string $command): string
{
    $full = 'sudo /usr/sbin/asterisk -rx ' . escapeshellarg("rpt cmd {$node} {$command}");
    return shell_run($full);
}

function asterisk_ilink_disconnect(string $node, string $remoteNode): string
{
    return asterisk_rpt_cmd($node, "ilink 1 {$remoteNode}");
}

function asterisk_ilink_connect(string $node, string $remoteNode, string $linkMode): string
{
    $ilink = $linkMode === 'local_monitor' ? '8' : '3';
    return asterisk_rpt_cmd($node, "ilink {$ilink} {$remoteNode}");
}

function load_dvswitch_link(string $myNode, string $dvSwitchNode, string $autoloadMode): string
{
    return asterisk_ilink_connect($myNode, $dvSwitchNode, $autoloadMode);
}

/*
 * Read the configured private link from Asterisk, not PHP session history.
 * rpt lstats proves a direct established link. rpt nodes reports the mode;
 * ASL3 intentionally omits local-monitor links from its ordinary link list.
 * An established direct link omitted from a valid list is Local Monitor.
 */
function private_link_mode_from_cli(string $lstats, string $nodes, string $dvSwitchNode): string
{
    $presence = managed_private_link_presence($lstats, $dvSwitchNode);
    if ($presence !== 'present') {
        return $presence;
    }

    $direct = [];
    foreach (preg_split('/\R/', $lstats) ?: [] as $line) {
        $parts = preg_split('/\s+/', trim($line)) ?: [];
        if (($parts[0] ?? '') === $dvSwitchNode) {
            $direct[] = $parts;
        }
    }
    if ($direct === []) {
        return 'absent';
    }
    if (count($direct) !== 1) {
        return 'connecting';
    }
    if (!in_array('ESTABLISHED', $direct[0], true)) {
        return in_array('CONNECTING', $direct[0], true) ? 'connecting' : 'unknown';
    }
    if (preg_match('/^\*+\h*CONNECTED NODES\h*\*+\h*\R(.*)\z/msi', $nodes, $list) !== 1) {
        return 'unknown';
    }
    $body = trim($list[1]);
    if ($body === '') {
        return 'unknown';
    }
    $codes = [];
    if ($body !== '<NONE>') {
        $tokens = preg_split('/[\s,]+/', $body, -1, PREG_SPLIT_NO_EMPTY) ?: [];
        foreach ($tokens as $token) {
            if (preg_match('/^[TRLC].+$/D', $token) !== 1) {
                return 'unknown';
            }
            if (substr($token, 1) === $dvSwitchNode) {
                $codes[] = $token[0];
            }
        }
        // A truncated network list cannot prove that an omitted node is local.
        if ($codes === [] && in_array('R000000', $tokens, true)) {
            return 'unknown';
        }
    }
    if (count($codes) > 1) {
        return 'connecting';
    }
    return match ($codes[0] ?? '') {
        'T' => 'transceive',
        'R' => 'monitor',
        'L', '' => 'local_monitor',
        'C' => 'connecting',
        default => 'unknown',
    };
}

function read_private_link_mode(string $myNode, string $dvSwitchNode): string
{
    if (!ctype_digit($myNode) || !ctype_digit($dvSwitchNode) || $myNode === $dvSwitchNode) {
        return 'unknown';
    }
    $prefix = '/usr/bin/timeout 3 sudo /usr/sbin/asterisk -rx ';
    $lstats = shell_run($prefix . escapeshellarg("rpt lstats {$myNode}"));
    $mode = private_link_mode_from_cli($lstats, '', $dvSwitchNode);
    if ($mode !== 'unknown' || stripos($lstats, 'CONNECT STATE') === false) {
        return $mode;
    }
    $nodes = shell_run($prefix . escapeshellarg("rpt nodes {$myNode}"));
    $mode = private_link_mode_from_cli($lstats, $nodes, $dvSwitchNode);
    if ($mode === 'local_monitor') {
        // The local-monitor omission must not be mistaken for the short gap
        // while app_rpt replaces an IAX link. Confirm that the direct link
        // remains established after reading the mode list.
        $lstats = shell_run($prefix . escapeshellarg("rpt lstats {$myNode}"));
        $mode = private_link_mode_from_cli($lstats, $nodes, $dvSwitchNode);
    }
    return $mode;
}

// Strict direct-table observation for managed-network teardown. Do not
// confuse truncated/malformed output with a completed private unlink.
function managed_private_link_presence(string $table, string $remote): string
{
    $header = false;
    $rule = false;
    $found = 0;
    foreach (preg_split('/\R/', $table) ?: [] as $line) {
        $line = trim($line);
        if ($line === '') continue;
        $parts = preg_split('/\s+/', $line) ?: [];
        if (!$header) {
            if ($parts !== ['NODE', 'PEER', 'RECONNECTS', 'DIRECTION', 'CONNECT', 'TIME', 'CONNECT', 'STATE']) return 'unknown';
            $header = true;
            continue;
        }
        if (!$rule) {
            if ($parts !== ['----', '----', '----------', '---------', '------------', '-------------']) return 'unknown';
            $rule = true;
            continue;
        }
        $n = count($parts);
        if (!preg_match('/^[[:alnum:]_.:-]+$/D', $parts[0]) ||
            ($n !== 6 && ($n !== 5 || !ctype_digit($parts[0]) || $parts[0] === $remote)) ||
            !ctype_digit($parts[$n - 4]) || !in_array($parts[$n - 3], ['IN', 'OUT'], true) ||
            !preg_match('/^[0-9]+:[0-9]+:[0-9]+:[0-9]+$/D', $parts[$n - 2]) ||
            !in_array($parts[$n - 1], ['ESTABLISHED', 'CONNECTING', 'DISCONNECTING', 'DISCONNECTED'], true)) return 'unknown';
        if ($parts[0] === $remote) ++$found;
    }
    if (!$header || !$rule || $found > 1) return 'unknown';
    return $found === 1 ? 'present' : 'absent';
}

function disconnect_managed_private_link_verified(string $myNode, string $remote): void
{
    if (!ctype_digit($myNode) || !ctype_digit($remote) || $myNode === $remote) {
        respond(session_payload('ERROR: PRIVATE LINK CONFIGURATION INVALID', ['ok' => false]), 503);
    }
    $read = static fn (): string => managed_private_link_presence(
        shell_run('/usr/bin/timeout 3 sudo /usr/sbin/asterisk -rx ' . escapeshellarg("rpt lstats {$myNode}")), $remote
    );
    $state = $read();
    if ($state === 'absent') return;
    if ($state !== 'present') {
        respond(session_payload('ERROR: PRIVATE LINK STATE UNVERIFIED; TRANSITION BLOCKED', ['ok' => false]), 503);
    }
    // Bounded targeted unlink, never an all-node disconnect.
    shell_run('/usr/bin/timeout 3 sudo /usr/sbin/asterisk -rx ' . escapeshellarg("rpt cmd {$myNode} ilink 1 {$remote}"));
    $deadline = hrtime(true) + 4_000_000_000;
    do {
        $state = $read();
        if ($state === 'absent') return;
        if ($state !== 'present' || hrtime(true) >= $deadline) break;
        pause_seconds(0.1);
    } while (true);
    respond(session_payload('ERROR: PRIVATE LINK DISCONNECT UNVERIFIED; DESTINATION NOT STARTED', ['ok' => false]), 503);
}

function wait_private_link_mode(string $myNode, string $dvSwitchNode, ?string $expectedMode = null, bool $stableReplacement = false): string
{
    $deadline = microtime(true) + 4.0;
    $actual = 'unknown';
    $matches = 0;
    for ($attempt = 0; $attempt < 21; ++$attempt) {
        $actual = read_private_link_mode($myNode, $dvSwitchNode);
        // Before dispatch, uncertainty must still block a new link command.
        if ($expectedMode === null && $actual !== 'connecting') {
            return $actual;
        }
        // app_rpt replaces a link asynchronously. Duplicate direct rows or
        // temporarily inconsistent CLI samples are unknown, not a terminal
        // failure, AFTER the single authorized link command was dispatched.
        // Never weaken the strict teardown/presence parser to accept them.
        if ($expectedMode !== null && $actual === $expectedMode) {
            ++$matches;
            if (!$stableReplacement || $matches >= 2) {
                return $actual;
            }
        } else {
            $matches = 0;
        }
        if (microtime(true) >= $deadline || $attempt === 20) {
            break;
        }
        pause_seconds(0.2);
    }
    // A single matching sample at the deadline is not a confirmed replacement.
    return $stableReplacement && $actual === $expectedMode ? 'unknown' : $actual;
}

function private_link_mode_failure(string $message, string $actual, int $statusCode): never
{
    if (in_array($actual, ['transceive', 'local_monitor'], true)) {
        $_SESSION['dvswitch_active_mode'] = $actual;
    } else {
        unset($_SESSION['dvswitch_active_mode']);
    }
    respond([
        'ok' => false,
        'status' => $message,
        'status_text' => $message,
        'dvswitch_active_mode' => (string) ($_SESSION['dvswitch_active_mode'] ?? ''),
    ], $statusCode);
}

function enforce_dvswitch_link_mode(string $myNode, string $dvSwitchNode, string $autoloadMode, bool $requireExisting = false): void
{
    $requestedMode = normalize_autoload_dvswitch_mode($autoloadMode);
    $actual = wait_private_link_mode($myNode, $dvSwitchNode);

    if ($actual === 'unknown' || $actual === 'connecting') {
        private_link_mode_failure('ERROR: PRIVATE NODE LINK MODE COULD NOT BE VERIFIED', $actual, 503);
    }
    if ($requireExisting && $actual === 'absent') {
        private_link_mode_failure('ERROR: PRIVATE NODE IS NOT CONNECTED', $actual, 409);
    }

    if ($actual !== $requestedMode) {
        // app_rpt handles replacement of an existing link on ilink 3/8.
        // Do not issue a separate unlink, retune the network, or restart a backend.
        // Protect against a delayed private-link-loss cleanup while it reconnects.
        $_SESSION['private_node_grace_until'] = max(
            (float) ($_SESSION['private_node_grace_until'] ?? 0), microtime(true) + 10.0
        );
        load_dvswitch_link($myNode, $dvSwitchNode, $requestedMode);
        $actual = wait_private_link_mode($myNode, $dvSwitchNode, $requestedMode, $requireExisting);
        if ($actual !== $requestedMode) {
            private_link_mode_failure('ERROR: PRIVATE NODE MODE SWITCH WAS NOT CONFIRMED', $actual, 503);
        }
    }

    $_SESSION['dvswitch_active_mode'] = $requestedMode;
    if (!$requireExisting) {
        $_SESSION['dvswitch_autoloaded'] = true;
    }
}

// Check the local dispatch contract. The upstream utility sends UDP; a zero
// exit does NOT prove a remote reflector has accepted a connection.
function legacy_command(string $command, int $timeoutSeconds = 12): array
{
    $lines = [];
    $rc = 1;
    exec('/usr/bin/timeout -k 2 ' . max(1, min(12, $timeoutSeconds)) . ' ' . $command . ' 2>&1', $lines, $rc);
    $output = trim(implode(PHP_EOL, $lines));
    return ['ok' => $rc === 0 && !preg_match('/(?:^|\n)\s*(?:error\b|can not find\b|cannot find\b|traceback\b|getABInfoValue:|parseIniFile:|remoteControlCommand:)/i', $output), 'output' => $output];
}

function legacy_dispatch_failure(string $label): never
{
    // A failed dispatch is not a successful tune. Do not announce a new
    // destination. Keep the prior managed identity for explicit cleanup.
    $_SESSION['last_status'] = 'ERROR: ' . $label . ' DISPATCH FAILED; VERIFY DIGITAL PATH';
    respond(session_payload($_SESSION['last_status'], ['ok' => false]), 503);
}

function dvswitch_tune(string $value): string
{
    $result = legacy_command('/opt/MMDVM_Bridge/dvswitch.sh tune ' . escapeshellarg($value));
    if (!$result['ok']) legacy_dispatch_failure('DIGITAL TUNE');
    return $result['output'];
}

// A synchronous systemctl request can already have completed. Observe first
// and then wait only while an expected transitional state is still present.
// Unit activity is local readiness, not a remote gateway acknowledgement.
function legacy_unit_state(string $unit): string
{
    return trim(shell_run('/usr/bin/timeout 3 /usr/bin/systemctl is-active ' . escapeshellarg($unit) . ' 2>/dev/null || true'));
}

function legacy_wait_unit(string $unit, string $wanted, float $seconds = 3.0): bool
{
    $deadline = hrtime(true) + (int) ($seconds * 1000000000);
    do {
        $state = legacy_unit_state($unit);
        if ($state === $wanted) return true;
        if (!in_array($state, ['activating', 'deactivating', 'reloading'], true) || hrtime(true) >= $deadline) return false;
        pause_seconds(0.1);
    } while (true);
}

function ensure_legacy_service_active(string $unit, string $label): void
{
    $state = legacy_unit_state($unit);
    if ($state === 'active') return;
    if ($state === 'activating' || $state === 'reloading') {
        if (legacy_wait_unit($unit, 'active')) return;
        legacy_dispatch_failure($label . ' READINESS');
    }
    if (!in_array($state, ['inactive', 'failed'], true)) legacy_dispatch_failure($label . ' STATE');
    $result = legacy_command('sudo -n /usr/bin/systemctl start ' . escapeshellarg($unit));
    if (!$result['ok'] || !legacy_wait_unit($unit, 'active')) legacy_dispatch_failure($label . ' START');
}

// Read-only, optional fast retune proof. The upstream `mode` setter resets
// both TLV ports and includes two internal one-second waits; skip it only
// when a fresh report from the current bridge confirms the exact route.
// Missing/unreadable/ambiguous telemetry simply uses the normal setter.
function legacy_ini_port(array $ini, string $section, string $key): ?int
{
    $sections = array_change_key_case($ini, CASE_LOWER);
    $values = $sections[strtolower($section)] ?? null;
    if (!is_array($values)) return null;
    $values = array_change_key_case($values, CASE_LOWER);
    $value = $values[strtolower($key)] ?? null;
    if ((!is_string($value) && !is_int($value)) || !preg_match('/^[0-9]{1,5}$/D', (string) $value)) return null;
    $port = (int) $value;
    return $port >= 1 && $port <= 65535 ? $port : null;
}

function legacy_route_matches(array $snapshot, string $mode, int $rxPort, int $txPort): bool
{
    $tlv = $snapshot['tlv'] ?? null;
    if (!is_array($tlv) || ($tlv['ambe_mode'] ?? null) !== $mode) return false;
    foreach (['rx_port' => $rxPort, 'tx_port' => $txPort] as $key => $expected) {
        $value = $tlv[$key] ?? null;
        if ((!is_int($value) && !is_string($value)) || !preg_match('/^[0-9]{1,5}$/D', (string) $value) || (int) $value !== $expected) return false;
    }
    return true;
}

function legacy_bridge_identity(): ?array
{
    $raw = shell_run('/usr/bin/timeout 2 /usr/bin/systemctl show analog_bridge.service --property=ActiveState,MainPID');
    $state = [];
    foreach (preg_split('/\R/', trim($raw)) ?: [] as $line) {
        if (!str_contains($line, '=')) return null;
        [$key, $value] = explode('=', $line, 2);
        if (isset($state[$key])) return null;
        $state[$key] = $value;
    }
    if (($state['ActiveState'] ?? '') !== 'active' || !preg_match('/^[1-9][0-9]*$/D', $state['MainPID'] ?? '')) return null;
    $pid = $state['MainPID'];
    $proc = @stat('/proc/' . $pid);
    // PID and process start time distinguish a restarted bridge.
    $stat = @file_get_contents('/proc/' . $pid . '/stat');
    if (!is_array($proc) || !is_string($stat) || ($end = strrpos($stat, ') ')) === false) return null;
    $fields = preg_split('/\s+/', trim(substr($stat, $end + 2))) ?: [];
    if (!ctype_digit($fields[19] ?? '')) return null;
    return ['pid' => $pid, 'uid' => $proc['uid'], 'start' => $fields[19]];
}

function legacy_abinfo_stamp(string $path, int $uid): ?string
{
    clearstatcache(true, $path);
    $meta = @lstat($path);
    if (!is_array($meta) || ($meta['mode'] & 0170000) !== 0100000 || $meta['uid'] !== $uid ||
        ($meta['mode'] & 0022) !== 0 || $meta['nlink'] !== 1 || $meta['size'] < 2 || $meta['size'] > 65536) return null;
    // PHP's stat time is whole-second resolution; require a changed actual
    // high-resolution write stamp, not just a cached JSON file.
    $stamp = shell_run('/usr/bin/timeout 1 /usr/bin/stat -c ' . escapeshellarg('%d:%i:%y:%s') . ' -- ' . escapeshellarg($path));
    return preg_match('/^[0-9]+:[0-9]+:[0-9]{4}-[0-9]{2}-[0-9]{2} .+:[0-9]+$/D', $stamp) === 1 ? $stamp : null;
}

function legacy_verified_same_route(string $mode): bool
{
    if (!in_array($mode, ['YSF', 'DSTAR', 'P25', 'NXDN'], true)) return false;
    $analog = @parse_ini_file('/opt/Analog_Bridge/Analog_Bridge.ini', true, INI_SCANNER_RAW);
    $routes = @parse_ini_file('/opt/MMDVM_Bridge/DVSwitch.ini', true, INI_SCANNER_RAW);
    if (!is_array($analog) || !is_array($routes)) return false;
    $usrp = legacy_ini_port($analog, 'USRP', 'rxPort');
    $rx = legacy_ini_port($routes, $mode, 'TXPort');
    $tx = legacy_ini_port($routes, $mode, 'RXPort');
    if ($usrp === null || $rx === null || $tx === null) return false;
    $path = '/tmp/ABInfo_' . $usrp . '.json';
    // The existing dvswitch.sh mode/tune calls choose the newest ABInfo
    // when no ABINFO override is set. Require exactly the expected report.
    if (glob('/tmp/ABInfo_*.json') !== [$path]) return false;
    $identity = legacy_bridge_identity();
    if ($identity === null) return false;
    $before = legacy_abinfo_stamp($path, $identity['uid']);
    if ($before === null) return false;
    $request = legacy_command('/usr/bin/env ABINFO=' . escapeshellarg($path) . ' /opt/MMDVM_Bridge/dvswitch.sh info', 2);
    if (!$request['ok']) return false;
    $deadline = hrtime(true) + 350000000;
    do {
        $after = legacy_abinfo_stamp($path, $identity['uid']);
        if ($after === null) return false;
        if ($after !== $before) {
            $raw = @file_get_contents($path, false, null, 0, 65537);
            $data = is_string($raw) ? json_decode($raw, true) : null;
            if (is_array($data) && legacy_abinfo_stamp($path, $identity['uid']) === $after && legacy_bridge_identity() === $identity) {
                return legacy_route_matches($data, $mode, $rx, $tx);
            }
        }
        if (hrtime(true) >= $deadline) return false;
        pause_seconds(0.05);
    } while (true);
}

function ensure_mmdvm_bridge_active_for_managed_digital(string $modeLabel): void
{
    ensure_legacy_service_active('mmdvm_bridge.service', 'MMDVM_BRIDGE FOR ' . $modeLabel);
}

function ensure_ysfgateway_active_for_ysf(): void
{
    ensure_legacy_service_active('ysfgateway.service', 'YSFGATEWAY FOR YSF');
}

function stop_ysfgateway_after_ysf_disconnect(): string
{
    $state = legacy_unit_state('ysfgateway.service');
    if ($state === 'inactive') return '';
    if (!in_array($state, ['active', 'activating', 'deactivating', 'reloading', 'failed'], true)) {
        legacy_dispatch_failure('YSFGATEWAY STATE');
    }
    $result = legacy_command('sudo -n /usr/bin/systemctl stop ysfgateway.service');
    if (!$result['ok'] || !legacy_wait_unit('ysfgateway.service', 'inactive')) legacy_dispatch_failure('YSFGATEWAY STOP');
    return $result['output'];
}

function managed_digital_mode_label(string $mode): string
{
    return match (normalize_mode($mode)) {
        'DSTAR' => 'D-STAR',
        'P25' => 'P25',
        'NXDN' => 'NXDN',
        default => strtoupper(trim($mode)),
    };
}

function is_managed_digital_mode(string $mode): bool
{
    return in_array(normalize_mode($mode), ['DSTAR', 'P25', 'NXDN'], true);
}

function gateway_udp_command(string $label, int $port, string $payload, bool $required = false): string
{
    $socket = @stream_socket_client(
        'udp://127.0.0.1:' . $port,
        $errno,
        $errstr,
        1.0,
        STREAM_CLIENT_CONNECT
    );

    if ($socket === false) {
        if ($required) legacy_dispatch_failure($label . ' GATEWAY CLEANUP');
        return sprintf(
            '%s gateway cleanup failed on UDP port %d: %s',
            $label,
            $port,
            $errstr !== '' ? $errstr : ('error ' . (string) $errno)
        );
    }

    $written = @fwrite($socket, $payload);
    fclose($socket);
    if ($written !== strlen($payload)) {
        if ($required) legacy_dispatch_failure($label . ' GATEWAY CLEANUP');
        return $label . ' gateway cleanup send failed';
    }

    return sprintf('%s gateway cleanup sent: %s to UDP port %d', $label, $payload, $port);
}

function cleanup_all_dvswitch_gateway_links(): string
{
    $messages = [];

    $messages[] = gateway_udp_command('YSF', 6073, 'disconnect');
    $messages[] = gateway_udp_command('P25', 6074, 'TalkGroup0');
    $messages[] = gateway_udp_command('NXDN', 6075, 'TalkGroup0');

    $messages[] = dvswitch_mode('DSTAR');
    pause_seconds(0.5);
    $messages[] = dvswitch_tune('       U');
    pause_seconds(0.5);
    $messages[] = dvswitch_mode('DMR');
    pause_seconds(0.5);
    $messages[] = dvswitch_tune('0');

    return trim(implode(PHP_EOL, array_filter($messages)));
}


function cleanup_previous_managed_gateway_link(string $mode, bool $allowVerifiedDstarRoute = false): string
{
    $normalized = normalize_mode($mode);

    if ($normalized === 'YSF') {
        $messages = [];
        $messages[] = gateway_udp_command('YSF', 6073, 'disconnect', true);
        $messages[] = stop_ysfgateway_after_ysf_disconnect();

        return trim(implode(PHP_EOL, array_filter($messages)));
    }

    if ($normalized === 'P25') {
        return gateway_udp_command('P25', 6074, 'TalkGroup0', true);
    }

    if ($normalized === 'NXDN') {
        return gateway_udp_command('NXDN', 6075, 'TalkGroup0', true);
    }

    if ($normalized === 'DSTAR') {
        $messages = [];
        // Avoid repeating the upstream mode setter only when fresh telemetry
        // confirms that this exact D-Star route is already configured.
        if (!$allowVerifiedDstarRoute || !legacy_verified_same_route('DSTAR')) {
            $messages[] = dvswitch_mode('DSTAR');
            pause_seconds(0.5);
        }
        $messages[] = dvswitch_tune('       U');
        pause_seconds(0.5);
        return trim(implode(PHP_EOL, array_filter($messages)));
    }

    return '';
}

function reset_mmdvm_runtime_to_idle_dmr(): string
{
    $messages = [];
    $messages[] = dvswitch_mode('DMR');
    pause_seconds(0.5);
    $messages[] = dvswitch_tune('0');

    return trim(implode(PHP_EOL, array_filter($messages)));
}

function dvswitch_disconnect_mode(string $mode, bool $allowVerifiedDstarRoute = false): string
{
    $normalized = normalize_mode($mode);

    if (in_array($normalized, ['YSF', 'P25', 'NXDN'], true)) {
        $messages = [];
        $messages[] = cleanup_previous_managed_gateway_link($normalized);
        $messages[] = reset_mmdvm_runtime_to_idle_dmr();

        return trim(implode(PHP_EOL, array_filter($messages)));
    }

    if ($normalized === 'DSTAR') {
        return trim(cleanup_previous_managed_gateway_link($normalized, $allowVerifiedDstarRoute));
    }

    $output = cleanup_all_dvswitch_gateway_links();

    if ($output !== '') {
        pause_seconds(0.5);
    }

    $output .= PHP_EOL . dvswitch_tune('disconnect');
    return trim($output);
}

function dvswitch_mode(string $value): string
{
    $result = legacy_command('/opt/MMDVM_Bridge/dvswitch.sh mode ' . escapeshellarg($value));
    if (!$result['ok']) legacy_dispatch_failure('DIGITAL MODE');
    return $result['output'];
}

function pause_seconds(float $seconds): void
{
    usleep((int) round($seconds * 1000000));
}

function is_dmr_mode(string $mode): bool
{
    return in_array($mode, ['BM', 'TGIF'], true);
}

function normalize_mode(string $mode): string
{
    $mode = strtoupper(trim($mode));

    if (in_array($mode, ['ALLSTAR', 'ALLSTAR LINK', 'ALLSTARLINK'], true)) {
        return 'ASL';
    }

    if (in_array($mode, ['ECHO', 'ECHO LINK', 'ECHOLINK', 'EL', 'E/L'], true)) {
        return 'ECHO';
    }

    if (in_array($mode, ['D-STAR', 'D STAR', 'DSTAR'], true)) {
        return 'DSTAR';
    }

    if (in_array($mode, ['P-25', 'P 25', 'P25'], true)) {
        return 'P25';
    }

    if (in_array($mode, ['N-XDN', 'N XDN', 'NXDN'], true)) {
        return 'NXDN';
    }

    return $mode;
}

function normalize_direct_ui_mode(string $mode): string
{
    return normalize_mode($mode) === 'ECHO' ? 'ECHO' : 'ASL';
}

function direct_node_status_label(string $mode): string
{
    return normalize_direct_ui_mode($mode) === 'ECHO'
        ? 'ECHOLINK NODE'
        : 'ALLSTAR NODE';
}

function echolink_node_from_mapped_target(string $target): string
{
    $target = trim($target);
    if (preg_match('/^3(\d{6})$/', $target, $matches) !== 1) {
        return '';
    }

    $node = ltrim($matches[1], '0');
    return $node === '' ? '0' : $node;
}

function echolink_node_exists(string $echolinkNode): bool
{
    $echolinkNode = trim($echolinkNode);
    if ($echolinkNode === '' || preg_match('/^\d+$/', $echolinkNode) !== 1) {
        return false;
    }

    $output = shell_run('/usr/bin/timeout 5 sudo /usr/sbin/asterisk -rx ' . escapeshellarg("echolink dbget nodename {$echolinkNode}"));
    foreach (preg_split('/\R/', $output) ?: [] as $line) {
        if (preg_match('/^' . preg_quote($echolinkNode, '/') . '\|/', trim((string) $line)) === 1) {
            return true;
        }
    }

    return false;
}

function validate_echolink_target_or_fail(string $target, callable $fail): void
{
    $echolinkNode = echolink_node_from_mapped_target($target);
    if ($echolinkNode === '') {
        $fail('ERROR: INVALID ECHOLINK NODE - USE 3 PLUS ZERO-PADDED 6-DIGIT NODE', 422);
    }

    if (!echolink_node_exists($echolinkNode)) {
        $fail('ERROR: ECHOLINK NODE NOT FOUND: ' . $echolinkNode, 404);
    }
}

function normalize_autoload_dvswitch_mode(mixed $mode): string
{
    $value = strtolower(trim((string) $mode));
    return $value === 'local_monitor' ? 'local_monitor' : 'transceive';
}

function normalize_bm_target(string $target): string
{
    $value = trim($target);

    if ($value === '') {
        return '';
    }

    if (substr_count($value, '#') > 1) {
        return '';
    }

    if (str_contains($value, '#')) {
        if (!preg_match('/^\d+#$/', $value)) {
            return '';
        }

        return $value;
    }

    if (!preg_match('/^\d+$/', $value)) {
        return '';
    }

    return $value;
}

function normalize_dtmf_code(string $value): string
{
    $value = preg_replace('/\s+/', '', trim($value)) ?? '';
    return trim((string) $value);
}

function validate_dtmf_code(string $value): string
{
    $normalized = normalize_dtmf_code($value);

    if ($normalized === '') {
        return '';
    }

    if (strlen($normalized) > 14) {
        return '';
    }

    if (!preg_match('/^[0-9*#]+$/', $normalized)) {
        return '';
    }

    return $normalized;
}

function dtmf_command_failed(string $output): bool
{
    $normalized = strtoupper(trim($output));

    if ($normalized === '') {
        return false;
    }

    return str_contains($normalized, 'NO SUCH COMMAND')
        || str_contains($normalized, 'INVALID')
        || str_contains($normalized, 'ERROR')
        || str_contains($normalized, 'FAILED')
        || str_contains($normalized, 'USAGE:');
}

function is_placeholder_config_value(mixed $value): bool
{
    $normalized = strtoupper(trim((string) $value));

    if ($normalized === '') {
        return true;
    }

    return in_array($normalized, [
        'CHANGE_ME',
        'YOUR NODE',
        'YOUR DVSWITCH NODE',
        'YOUR_REAL_PASSWORD',
        'YOUR_REAL_KEY',
        'YOUR PASSWORD',
        'YOUR KEY',
    ], true);
}

function has_real_config_value(mixed $value): bool
{
    return !is_placeholder_config_value($value);
}

function config_flag_enabled(Config $config, string $key): bool
{
    $value = strtolower(trim($config->getString($key, '0')));
    return in_array($value, ['1', 'true', 'yes', 'on'], true);
}

function dvswitch_script_available(): bool
{
    return is_file('/opt/MMDVM_Bridge/dvswitch.sh');
}

function normalize_dstar_target(string $target): string
{
    $value = strtoupper(trim($target));

    if ($value === '') {
        return '';
    }

    if (!preg_match('/^[A-Z0-9]{4,16}$/', $value)) {
        return '';
    }

    return $value;
}

function normalize_managed_digital_target(string $mode, string $target): string
{
    $normalizedMode = normalize_mode($mode);

    if ($normalizedMode === 'DSTAR') {
        return normalize_dstar_target($target);
    }

    $value = strtoupper(trim($target));

    if ($value === '') {
        return '';
    }

    if (!preg_match('/^[A-Z0-9._:-]{1,64}$/', $value)) {
        return '';
    }

    return $value;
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

function track_allstar_link(string $node, string $mode, string $uiMode = 'ASL'): void
{
    ensure_allstar_tracking_structures();

    $_SESSION['allstar_link_modes'][$node] = normalize_autoload_dvswitch_mode($mode);
    $_SESSION['allstar_link_ui_modes'][$node] = normalize_direct_ui_mode($uiMode);

    $order = array_values(array_filter(
        $_SESSION['allstar_link_order'],
        static fn ($value) => trim((string) $value) !== '' && trim((string) $value) !== $node
    ));

    $order[] = $node;
    $_SESSION['allstar_link_order'] = $order;
}

function tracked_allstar_ui_mode(string $node): string
{
    ensure_allstar_tracking_structures();

    $node = trim($node);
    if ($node === '') {
        return 'ASL';
    }

    $stored = $_SESSION['allstar_link_ui_modes'][$node] ?? '';
    if (is_string($stored) && $stored !== '') {
        return normalize_direct_ui_mode($stored);
    }

    $lastMode = normalize_mode((string) ($_SESSION['last_mode'] ?? ''));
    $lastTarget = trim((string) ($_SESSION['last_target'] ?? ''));

    if ($lastTarget === $node && in_array($lastMode, ['ASL', 'ECHO'], true)) {
        return normalize_direct_ui_mode($lastMode);
    }

    return 'ASL';
}

function untrack_allstar_link(string $node): void
{
    ensure_allstar_tracking_structures();

    unset($_SESSION['allstar_link_modes'][$node]);
    unset($_SESSION['allstar_link_ui_modes'][$node]);

    $_SESSION['allstar_link_order'] = array_values(array_filter(
        $_SESSION['allstar_link_order'],
        static fn ($value) => trim((string) $value) !== '' && trim((string) $value) !== $node
    ));
}

function clear_allstar_tracking(): void
{
    $_SESSION['allstar_link_modes'] = [];
    $_SESSION['allstar_link_order'] = [];
    $_SESSION['allstar_link_ui_modes'] = [];
}

function sanitize_allstar_tracking(?string $excludedNode = null): void
{
    ensure_allstar_tracking_structures();

    $excludedNode = trim((string) $excludedNode);
    $seen = [];
    $cleanOrder = [];

    foreach ($_SESSION['allstar_link_order'] as $value) {
        $node = trim((string) $value);

        if ($node === '' || ($excludedNode !== '' && $node === $excludedNode) || isset($seen[$node])) {
            continue;
        }

        $seen[$node] = true;
        $cleanOrder[] = $node;
    }

    $_SESSION['allstar_link_order'] = $cleanOrder;

    foreach (array_keys($_SESSION['allstar_link_modes']) as $node) {
        $node = trim((string) $node);

        if ($node === '' || ($excludedNode !== '' && $node === $excludedNode)) {
            unset($_SESSION['allstar_link_modes'][$node]);
        }
    }

    foreach (array_keys($_SESSION['allstar_link_ui_modes']) as $node) {
        $node = trim((string) $node);

        if ($node === '' || ($excludedNode !== '' && $node === $excludedNode)) {
            unset($_SESSION['allstar_link_ui_modes'][$node]);
        }
    }
}

function last_tracked_allstar_node(?string $excludedNode = null): string
{
    sanitize_allstar_tracking($excludedNode);

    $order = $_SESSION['allstar_link_order'];
    if ($order === []) {
        return '';
    }

    $last = end($order);
    return is_string($last) ? trim($last) : '';
}

function last_tracked_allstar_ui_mode(?string $excludedNode = null): string
{
    $node = last_tracked_allstar_node($excludedNode);
    return $node !== '' ? tracked_allstar_ui_mode($node) : 'ASL';
}

function sync_last_direct_target_from_tracking(?string $excludedNode = null): void
{
    $remainingTracked = last_tracked_allstar_node($excludedNode);

    if ($remainingTracked !== '') {
        $_SESSION['last_mode'] = last_tracked_allstar_ui_mode($excludedNode);
        $_SESSION['last_target'] = $remainingTracked;
        $_SESSION['pending_target'] = $remainingTracked;
        return;
    }

    unset($_SESSION['last_mode'], $_SESSION['last_target'], $_SESSION['pending_target']);
}

function clear_dmr_session_state(): void
{
    unset($_SESSION['pending_tg']);
}

function clear_dmr_active_state(): void
{
    unset(
        $_SESSION['dmr_active_network'],
        $_SESSION['dmr_active_target']
    );
}

function is_managed_dvswitch_session_mode(string $mode): bool
{
    return in_array(normalize_mode($mode), ['BM', 'TGIF', 'IPSC3', 'M17', 'YSF', 'DSTAR', 'P25', 'NXDN'], true);
}

function set_managed_dvswitch_state(string $mode, string $target): void
{
    $_SESSION['managed_dvswitch_mode'] = normalize_mode($mode);
    $_SESSION['managed_dvswitch_target'] = trim($target);
}

function clear_managed_dvswitch_state(): void
{
    unset(
        $_SESSION['managed_dvswitch_mode'],
        $_SESSION['managed_dvswitch_target'],
        $_SESSION['legacy_cleanup_pending']
    );
}

function active_managed_dvswitch_mode(): string
{
    $managedMode = normalize_mode((string) ($_SESSION['managed_dvswitch_mode'] ?? ''));
    if (is_managed_dvswitch_session_mode($managedMode)) {
        return $managedMode;
    }

    $lastMode = normalize_mode((string) ($_SESSION['last_mode'] ?? ''));
    return is_managed_dvswitch_session_mode($lastMode) ? $lastMode : '';
}

// Store shared recovery identity before any gateway route dispatch, and
// retire it only after verified local teardown. The lifecycle lock is held.
function legacy_route_commit(string $phase, string $mode = '', string $target = '', float $graceUntil = 0): void
{
    try {
        if (LifecycleAuthority::writeLegacyRoute($phase, $mode, $target, $graceUntil)) {
            $_SESSION = LifecycleAuthority::overlayLegacyRoute($_SESSION, [
                'phase' => $phase, 'mode' => $mode, 'target' => $target, 'grace_until' => $graceUntil,
            ]);
            return;
        }
    } catch (RuntimeException $e) {
        // Do not expose filesystem paths or continue after an invalid record.
    }
    respond(['ok' => false, 'status_text' => 'ERROR: SHARED LEGACY ROUTE STATE UNAVAILABLE; TRANSITION BLOCKED'], 503);
}

function legacy_cleanup_source_mode(): string
{
    $pending = (string) ($_SESSION['legacy_cleanup_pending'] ?? '');
    return in_array($pending, ['YSF', 'DSTAR', 'P25', 'NXDN'], true) ? $pending : active_managed_dvswitch_mode();
}

function active_managed_dvswitch_target(): string
{
    $managedTarget = trim((string) ($_SESSION['managed_dvswitch_target'] ?? ''));
    if ($managedTarget !== '') {
        return $managedTarget;
    }

    return trim((string) ($_SESSION['last_target'] ?? ''));
}

function clear_dvswitch_link_state(): void
{
    unset(
        $_SESSION['dvswitch_autoloaded'],
        $_SESSION['dvswitch_active_mode'],
        $_SESSION['dmr_network'],
        $_SESSION['dmr_ready'],
        $_SESSION['pending_tg']
    );

    clear_dmr_active_state();
    clear_managed_dvswitch_state();
}

function clear_runtime_targets(): void
{
    unset(
        $_SESSION['last_mode'],
        $_SESSION['last_target'],
        $_SESSION['pending_target']
    );

    clear_dvswitch_link_state();
}

// Called once under the lifecycle lock after destination validation. The
// inventory, not a previous PHP mode flag, determines the native owner.
function verify_legacy_private_link_absent(string $myNode, string $privateNode): void
{
    foreach ([[$myNode, $privateNode], [$privateNode, $myNode]] as [$node, $remote]) {
        if (!ctype_digit($node) || !ctype_digit($remote) || $node === $remote ||
            managed_private_link_presence(shell_run('/usr/bin/timeout 3 sudo /usr/sbin/asterisk -rx ' . escapeshellarg("rpt lstats {$node}")), $remote) !== 'absent') {
            legacy_dispatch_failure('PRIVATE LINK RELEASE');
        }
    }
}

// Per-request timing for the managed digital handoffs only. Fixed labels,
// monotonic clock, no credentials or destination information. No disk writes.
function legacy_transition_timing_begin(): void
{
    $GLOBALS['legacy_transition_timing_last'] = hrtime(true);
}

function legacy_transition_timing_mark(string $stage): void
{
    $last = $GLOBALS['legacy_transition_timing_last'] ?? null;
    if (!is_int($last) || !in_array($stage, ['retire', 'services', 'route', 'link', 'tune', 'gateway_cleanup', 'unlink', 'settle', 'native_start'], true)) return;
    $now = hrtime(true);
    $GLOBALS['legacy_transition_timing_last'] = $now;
    if (!headers_sent()) header('Server-Timing: ' . $stage . ';dur=' . sprintf('%.2F', max(0, ($now - $last) / 1000000)), false);
}

function connect_legacy_destination(string $mode, string $target, string $source, string $myNode, string $privateNode, string $linkMode): never
{
    legacy_transition_timing_begin();
    $previous = legacy_cleanup_source_mode();
    $pending = !empty($_SESSION['legacy_cleanup_pending']);
    $legacyModes = ['YSF', 'DSTAR', 'P25', 'NXDN'];
    $_SESSION['private_node_grace_until'] = microtime(true) + 30.0;
    if ($source !== '') {
        if ($pending) legacy_dispatch_failure('CONFLICTING LEGACY CLEANUP');
        match ($source) {
            'BM' => bm_receive_stop(),
            'TGIF' => tgifd_stop(),
            'IPSC3' => stop_ipsc3_and_verify(),
            'M17' => stop_m17_and_verify_recovery(),
            default => throw new LogicException('Unknown native owner'),
        };
        // Refresh ownership after retirement; a stale session must not cause
        // gateway cleanup or a second native stop after the audio is restored.
        $fresh = collect_native_transition_observations();
        foreach ($fresh as [$state, $runningKey]) {
            if (($state['ok'] ?? null) !== true || ($state['active'] ?? null) !== false ||
                ($state[$runningKey] ?? null) !== false || ($state['recovery_pending'] ?? null) !== false) {
                legacy_dispatch_failure('NATIVE AUDIO RECOVERY');
            }
        }
        disconnect_managed_private_link_verified($myNode, $privateNode);
        verify_legacy_private_link_absent($myNode, $privateNode);
        clear_runtime_targets();
        $previous = '';
        // M17 return: verify the freshly configured bridge route before
        // opening the private audio link (below). Retain the full extra
        // settlement wait when that proof is unavailable.
    } elseif ($pending) {
        // An earlier dispatch may have applied only part of the route.
        // Retire that exact attempted gateway before another destination.
        legacy_route_commit('pending', $previous, '', microtime(true) + 30.0);
        dvswitch_disconnect_mode($previous);
        pause_seconds(1.0);
        disconnect_managed_private_link_verified($myNode, $privateNode);
        verify_legacy_private_link_absent($myNode, $privateNode);
        legacy_route_commit('idle');
        clear_runtime_targets();
        $previous = '';
    } elseif (in_array($previous, $legacyModes, true) && $previous !== $mode) {
        legacy_route_commit('pending', $previous, active_managed_dvswitch_target(), microtime(true) + 30.0);
        $cleanup = cleanup_previous_managed_gateway_link($previous, true);
        if ($cleanup !== '') pause_seconds(0.3);
        // Old gateway retired. Do not publish it as connected if new startup fails.
        clear_runtime_targets();
    } elseif (in_array($previous, ['BM', 'TGIF', 'IPSC3', 'M17'], true)) {
        // No verified live native owner, but stale native session state.
        // Do not trust it as a gateway mode or blindly tune over its link.
        disconnect_managed_private_link_verified($myNode, $privateNode);
        verify_legacy_private_link_absent($myNode, $privateNode);
        clear_runtime_targets();
        $previous = '';
    }
    legacy_transition_timing_mark('retire');
    $label = managed_digital_mode_label($mode);
    if (legacy_unit_state('analog_bridge.service') !== 'active') legacy_dispatch_failure('ANALOG_BRIDGE READINESS');
    ensure_mmdvm_bridge_active_for_managed_digital($label);
    if ($mode === 'YSF') ensure_ysfgateway_active_for_ysf();
    legacy_transition_timing_mark('services');
    // Keep the established link/mode/tune ordering, but never load a link
    // to an audio path before the required local services are ready.
    clear_runtime_targets();
    legacy_route_commit('pending', $mode, $target, microtime(true) + 30.0);
    $_SESSION['legacy_cleanup_pending'] = $mode;
    if ($source === 'M17') {
        // M17's verified recovery has restored the bridge. Configure it
        // with the private link still absent, then require a fresh report
        // of the destination's actual mode and both TLV ports. Neither a
        // service's active state nor a successful UDP send alone is proof.
        dvswitch_mode($mode);
        pause_seconds(0.5);
        if (!legacy_verified_same_route($mode)) pause_seconds(5.0);
        legacy_transition_timing_mark('route');
        enforce_dvswitch_link_mode($myNode, $privateNode, $linkMode);
        legacy_transition_timing_mark('link');
    } else {
        enforce_dvswitch_link_mode($myNode, $privateNode, $linkMode);
        legacy_transition_timing_mark('link');
        // After verified IPSC3 recovery the fresh bridge might already
        // have the requested mode and ports. Never rely on session history.
        if ((($previous !== $mode && $source !== 'IPSC3')) || !legacy_verified_same_route($mode)) {
            dvswitch_mode($mode);
            pause_seconds($previous === $mode && $mode !== 'YSF' ? 0.2 : 0.5);
        }
        legacy_transition_timing_mark('route');
    }
    dvswitch_tune($target);
    legacy_transition_timing_mark('tune');
    legacy_route_commit('active', $mode, $target, microtime(true) + 5.0);
    unset($_SESSION['legacy_cleanup_pending']);
    $_SESSION['last_mode'] = $mode;
    $_SESSION['last_target'] = $target;
    $_SESSION['pending_target'] = $target;
    set_managed_dvswitch_state($mode, $target);
    clear_dmr_session_state();
    clear_dmr_active_state();
    $_SESSION['dvswitch_autoloaded'] = true;
    $_SESSION['private_node_grace_until'] = microtime(true) + 5.0;
    $_SESSION['last_status'] = 'CONNECTED: ' . $label . ' TARGET ' . $target;
    respond(session_payload($_SESSION['last_status']));
}

// For a standard local M17 start the guarded runner stops MMDVM, Analog_Bridge
// and md380-emu, verifies exclusive USRP ownership and waits for reflector ACK.
// A remote gateway acknowledgement is not assumed. The existing targeted
// gateway cleanup and one-second grace are still required before this check.
function m17_standard_legacy_isolation(string $myNode, string $privateNode): bool
{
    $native = @parse_ini_file(dirname(__DIR__) . '/m17d/config/m17d.ini', true, INI_SCANNER_RAW);
    $analog = @parse_ini_file('/opt/Analog_Bridge/Analog_Bridge.ini', true, INI_SCANNER_RAW);
    if (!is_array($native) || !is_array($analog)) return false;
    $nodes = $native['private_node'] ?? [];
    $audio = $native['native_audio'] ?? [];
    if (!is_array($nodes) || !is_array($audio) ||
        ($nodes['mynode'] ?? null) !== $myNode || ($nodes['private_node'] ?? null) !== $privateNode ||
        !in_array(($nodes['analog_bridge_service'] ?? ''), ['', 'analog_bridge'], true) ||
        !in_array(($nodes['asterisk_bin'] ?? ''), ['', '/usr/sbin/asterisk'], true) ||
        ($audio['usrp_host'] ?? null) !== '127.0.0.1') return false;
    $listen = legacy_ini_port($native, 'native_audio', 'usrp_listen_port');
    $send = legacy_ini_port($native, 'native_audio', 'usrp_send_port');
    if ($listen === null || $send === null || $listen === $send ||
        $listen !== legacy_ini_port($analog, 'USRP', 'rxPort') ||
        $send !== legacy_ini_port($analog, 'USRP', 'txPort')) return false;
    return legacy_unit_state('analog_bridge.service') === 'active' &&
        legacy_unit_state('mmdvm_bridge.service') === 'active' &&
        legacy_unit_state('md380-emu.service') === 'active';
}

// IPSC3D uses the shared guarded DMR helper: it stops all three legacy
// services, verifies released USRP ownership, then checks local login/target
// readiness. Only bypass the historic fixed wait on the standard local path.
function ipsc3_standard_legacy_isolation(string $myNode, string $privateNode): bool
{
    $native = @parse_ini_file(dirname(__DIR__) . '/ipsc3/config/ipsc3d.ini', true, INI_SCANNER_RAW);
    $analog = @parse_ini_file('/opt/Analog_Bridge/Analog_Bridge.ini', true, INI_SCANNER_RAW);
    if (!is_array($native) || !is_array($analog)) return false;
    $nodes = $native['private_node'] ?? [];
    $audio = $native['native_audio'] ?? [];
    if (!is_array($nodes) || !is_array($audio) ||
        ($nodes['mynode'] ?? null) !== $myNode || ($nodes['private_node'] ?? null) !== $privateNode ||
        !in_array(strtolower((string) ($audio['enabled'] ?? '')), ['true', 'yes', 'on', '1'], true) ||
        ($audio['usrp_host'] ?? null) !== '127.0.0.1') return false;
    $listen = legacy_ini_port($native, 'native_audio', 'usrp_listen_port');
    $send = legacy_ini_port($native, 'native_audio', 'usrp_send_port');
    if ($listen === null || $send === null || $listen === $send ||
        $listen !== legacy_ini_port($analog, 'USRP', 'rxPort') ||
        $send !== legacy_ini_port($analog, 'USRP', 'txPort')) return false;
    return legacy_unit_state('analog_bridge.service') === 'active' &&
        legacy_unit_state('mmdvm_bridge.service') === 'active' &&
        legacy_unit_state('md380-emu.service') === 'active';
}

// Legacy source cleanup is shared by all native destinations. The caller
// has already validated the destination and observed the native inventory.
function prepare_legacy_source_for_native(string $incoming, string $observedNative, string $myNode, string $privateNode): bool
{
    if ($observedNative !== '' || !in_array($incoming, ['BM', 'TGIF', 'IPSC3', 'M17'], true)) return false;
    $previous = legacy_cleanup_source_mode();
    if (!in_array($previous, ['YSF', 'DSTAR', 'P25', 'NXDN'], true)) return false;
    $wasPending = !empty($_SESSION['legacy_cleanup_pending']);
    if ($incoming === 'IPSC3') legacy_transition_timing_begin();
    $_SESSION['private_node_grace_until'] = microtime(true) + 30.0;
    legacy_route_commit('pending', $previous, active_managed_dvswitch_target(), microtime(true) + 30.0);
    dvswitch_disconnect_mode($previous, $incoming === 'IPSC3' && !$wasPending);
    if ($incoming === 'IPSC3') legacy_transition_timing_mark('gateway_cleanup');
    pause_seconds(1.0);
    disconnect_managed_private_link_verified($myNode, $privateNode);
    verify_legacy_private_link_absent($myNode, $privateNode);
    if ($incoming === 'IPSC3') legacy_transition_timing_mark('unlink');
    untrack_allstar_link($privateNode);
    legacy_route_commit('idle');
    clear_runtime_targets();
    // The standard M17 runner isolates all three legacy services and
    // verifies USRP ownership before starting. Remote gateway cleanup was
    // still dispatched above. Keep the extra grace for nonstandard or
    // uncertain configurations. IPSC3 now also verifies its local login and
    // target before the private link can be opened.
    if (($incoming === 'IPSC3' && ($wasPending || !ipsc3_standard_legacy_isolation($myNode, $privateNode))) ||
        ($incoming === 'M17' && ($wasPending || !m17_standard_legacy_isolation($myNode, $privateNode)))) {
        pause_seconds(5.0);
    }
    if ($incoming === 'IPSC3') legacy_transition_timing_mark('settle');
    return true;
}

function disconnect_dvswitch_runtime(string $myNode, string $dvSwitchNode): void
{
    if (bm_receive_is_active()) {
        bm_receive_stop();
        pause_seconds(0.5);
        clear_runtime_targets();

        return;
    }

    if (tgifd_is_active()) {
        tgifd_stop();
        pause_seconds(0.5);

        clear_runtime_targets();

        return;
    }

    $ipsc3Status = ipsc3d_runtime_status();
    if (ipsc3d_status_running($ipsc3Status)) {
        stop_ipsc3_and_verify();
        clear_runtime_targets();
        return;
    }

    $lastMode = legacy_cleanup_source_mode();
    $dvswitchAutoloaded = !empty($_SESSION['dvswitch_autoloaded']);
    $dmrNetwork = normalize_mode((string) ($_SESSION['dmr_network'] ?? ''));

    $hasDmrRuntime = in_array($dmrNetwork, ['BM', 'TGIF', 'IPSC3'], true);
    $hasYsfRuntime = in_array($lastMode, ['YSF', 'DSTAR', 'P25', 'NXDN'], true);
    $shouldDisconnectDvSwitchNode = $dvSwitchNode !== '' && (
        $dvswitchAutoloaded ||
        $hasDmrRuntime ||
        $hasYsfRuntime
    );

    if ($hasYsfRuntime && ($dvSwitchNode === '' || $myNode === '')) legacy_dispatch_failure('PRIVATE LINK CONFIGURATION');
    if ($hasDmrRuntime || $hasYsfRuntime) {
        if ($hasYsfRuntime) legacy_route_commit('pending', $lastMode, '', microtime(true) + 30.0);
        dvswitch_disconnect_mode($lastMode);
        pause_seconds(1.0);
    }

    if ($shouldDisconnectDvSwitchNode) {
        if ($hasYsfRuntime) {
            disconnect_managed_private_link_verified($myNode, $dvSwitchNode);
            verify_legacy_private_link_absent($myNode, $dvSwitchNode);
            legacy_route_commit('idle');
        } else {
            asterisk_ilink_disconnect($myNode, $dvSwitchNode);
        }
        pause_seconds(0.5);
    }

    unset(
        $_SESSION['dvswitch_autoloaded'],
        $_SESSION['dvswitch_active_mode'],
        $_SESSION['dmr_network'],
        $_SESSION['dmr_ready'],
        $_SESSION['pending_tg'],
        $_SESSION['last_mode'],
        $_SESSION['last_target'],
        $_SESSION['pending_target']
    );
    clear_dmr_active_state();
    clear_managed_dvswitch_state();
}

function disconnect_only_dvswitch_link(string $myNode, string $dvSwitchNode): void
{
    if ($dvSwitchNode === '') {
        return;
    }

    if (bm_receive_is_active()) {
        bm_receive_stop();

        clear_runtime_targets();
        return;
    }

    if (tgifd_is_active()) {
        tgifd_stop();

        clear_runtime_targets();
        return;
    }

    $ipsc3Status = ipsc3d_runtime_status();
    if (ipsc3d_status_running($ipsc3Status)) {
        stop_ipsc3_and_verify();
        clear_runtime_targets();
        return;
    }

    $lastMode = legacy_cleanup_source_mode();
    $dmrNetwork = normalize_mode((string) ($_SESSION['dmr_network'] ?? ''));
    $hasDmrRuntime = in_array($dmrNetwork, ['BM', 'TGIF', 'IPSC3'], true);
    $hasYsfRuntime = in_array($lastMode, ['YSF', 'DSTAR', 'P25', 'NXDN'], true);

    if ($hasDmrRuntime || $hasYsfRuntime) {
        if ($hasYsfRuntime) legacy_route_commit('pending', $lastMode, '', microtime(true) + 30.0);
        dvswitch_disconnect_mode($lastMode);
        pause_seconds(1.0);
    }

    /*
     * Disconnect DVSwitch means disconnect the configured private node itself.
     * That must work even when the private node was loaded as a plain AllStar
     * link and no managed BM/TGIF/YSF/D-Star/P25/NXDN session flags are active.
     */
    disconnect_managed_private_link_verified($myNode, $dvSwitchNode);
    if ($hasYsfRuntime) {
        verify_legacy_private_link_absent($myNode, $dvSwitchNode);
        legacy_route_commit('idle');
    }
    untrack_allstar_link($dvSwitchNode);

    clear_dvswitch_link_state();

    if ($hasYsfRuntime || $hasDmrRuntime) {
        unset($_SESSION['last_mode'], $_SESSION['last_target'], $_SESSION['pending_target']);
    }
}

function disconnect_all_managed_links(string $myNode, string $dvSwitchNode): void
{
    ensure_allstar_tracking_structures();

    if (bm_receive_is_active()) {
        bm_receive_stop();
        pause_seconds(0.5);
    }

    $trackedOrder = array_reverse($_SESSION['allstar_link_order']);
    foreach ($trackedOrder as $trackedNode) {
        $trackedNode = trim((string) $trackedNode);
        if ($trackedNode === '') {
            continue;
        }

        asterisk_ilink_disconnect($myNode, $trackedNode);
        pause_seconds(0.5);
        untrack_allstar_link($trackedNode);
    }

    disconnect_dvswitch_runtime($myNode, $dvSwitchNode);
    clear_allstar_tracking();
    clear_runtime_targets();
}

function session_may_have_bm_runtime(): bool
{
    $lastMode = normalize_mode((string) ($_SESSION['last_mode'] ?? ''));
    $selectedMode = normalize_mode((string) ($_SESSION['selected_mode'] ?? ''));
    $dmrNetwork = normalize_mode((string) ($_SESSION['dmr_network'] ?? ''));
    $dmrActiveNetwork = normalize_mode((string) ($_SESSION['dmr_active_network'] ?? ''));
    $lastStatus = strtoupper(trim((string) ($_SESSION['last_status'] ?? '')));

    return $lastMode === 'BM'
        || $selectedMode === 'BM'
        || $dmrNetwork === 'BM'
        || $dmrActiveNetwork === 'BM'
        || str_contains($lastStatus, '(BM)')
        || str_contains($lastStatus, ' BM');
}

function session_may_have_tgif_runtime(): bool
{
    $lastMode = normalize_mode((string) ($_SESSION['last_mode'] ?? ''));
    $selectedMode = normalize_mode((string) ($_SESSION['selected_mode'] ?? ''));
    $dmrNetwork = normalize_mode((string) ($_SESSION['dmr_network'] ?? ''));
    $dmrActiveNetwork = normalize_mode((string) ($_SESSION['dmr_active_network'] ?? ''));
    $lastStatus = strtoupper(trim((string) ($_SESSION['last_status'] ?? '')));

    return $lastMode === 'TGIF'
        || $selectedMode === 'TGIF'
        || $dmrNetwork === 'TGIF'
        || $dmrActiveNetwork === 'TGIF'
        || str_contains($lastStatus, '(TGIF)')
        || str_contains($lastStatus, ' TGIF');
}

function session_forces_private_node(): bool
{
    $selectedMode = normalize_mode((string) ($_SESSION['selected_mode'] ?? ''));
    $lastMode = normalize_mode((string) ($_SESSION['last_mode'] ?? ''));
    $dmrNetwork = normalize_mode((string) ($_SESSION['dmr_network'] ?? ''));
    $dmrActiveNetwork = normalize_mode((string) ($_SESSION['dmr_active_network'] ?? ''));

    return is_managed_dvswitch_session_mode($selectedMode)
        || is_managed_dvswitch_session_mode($lastMode)
        || in_array($dmrNetwork, ['BM', 'TGIF', 'IPSC3'], true)
        || in_array($dmrActiveNetwork, ['BM', 'TGIF', 'IPSC3'], true)
        || !empty($_SESSION['dmr_ready'])
        || !empty($_SESSION['dvswitch_autoloaded']);
}

function session_payload(string $statusText, array $extra = []): array
{
    $bmActive = session_may_have_bm_runtime() ? bm_receive_is_active() : false;
    $tgifActive = session_may_have_tgif_runtime() ? tgifd_is_active() : false;
    $forcedAutoload = session_forces_private_node();

    return array_merge([
        'ok' => !str_starts_with($statusText, 'ERROR:'),
        'status' => $statusText,
        'status_text' => $statusText,
        'last_status' => $statusText,
        'selected_mode' => (string) ($_SESSION['selected_mode'] ?? 'BM'),
        'last_mode' => (string) ($_SESSION['last_mode'] ?? ''),
        'last_target' => (string) ($_SESSION['last_target'] ?? ''),
        'managed_dvswitch_mode' => active_managed_dvswitch_mode(),
        'managed_dvswitch_target' => active_managed_dvswitch_target(),
        'legacy_recovery_pending' => !empty($_SESSION['legacy_cleanup_pending']),
        'pending_target' => (string) ($_SESSION['pending_target'] ?? ''),
        'pending_tg' => (string) ($_SESSION['pending_tg'] ?? ''),
        'autoload_dvswitch' => $forcedAutoload || !empty($_SESSION['autoload_dvswitch']),
        'autoload_dvswitch_mode' => (string) ($_SESSION['autoload_dvswitch_mode'] ?? 'transceive'),
        'disconnect_before_connect' => !empty($_SESSION['disconnect_before_connect']),
        'dmr_network' => (string) ($_SESSION['dmr_network'] ?? ''),
        'dmr_ready' => !empty($_SESSION['dmr_ready']),
        'dmr_active_network' => (string) ($_SESSION['dmr_active_network'] ?? ''),
        'dmr_active_target' => (string) ($_SESSION['dmr_active_target'] ?? ''),
        'dvswitch_active_mode' => (string) ($_SESSION['dvswitch_active_mode'] ?? ''),
        'bm_receive_active' => $bmActive,
        'tgifd_active' => $tgifActive,
        'dvswitch_link_active' => !empty($_SESSION['dvswitch_autoloaded']) || !empty($_SESSION['dmr_ready']) || active_managed_dvswitch_mode() !== '' || $bmActive || $tgifActive,
    ], $extra);
}

$request = request_data();

$action = strtolower(trim((string) ($request['action'] ?? $request['action_type'] ?? '')));
$rawTarget = trim((string) ($request['target'] ?? $request['tgNum'] ?? ''));

// Resolve a private-row disconnect to the same verified backend stop path
// as Disconnect DVSwitch. Never treat it as an ordinary direct-link drop.
if ($action === 'disconnect_selected') {
    $privateNode = trim($config->getString('DVSWITCH_NODE', ''));
    $requestedNode = preg_replace('/[^0-9]/', '', (string) ($request['selected_node'] ?? '')) ?? '';
    if (ctype_digit($privateNode) && $requestedNode === $privateNode) {
        $action = 'disconnect_dvswitch';
    }
}

// Every command capable of changing links acquires the SAME authority before
// observing ownership or changing session state. A cleanup request is only
// an observation hint, never unconditional permission to stop a backend.
if (in_array($action, ['connect', 'disconnect', 'disconnect_all', 'disconnect_dvswitch',
    'disconnect_selected', 'private_node_lost_cleanup', 'switch_private_mode', 'send_dtmf'], true)) {
    acquire_native_lifecycle_lock();
    try {
        $sharedLegacyRoute = LifecycleAuthority::legacyRoute();
        $_SESSION = LifecycleAuthority::overlayLegacyRoute($_SESSION, $sharedLegacyRoute);
    } catch (RuntimeException $e) {
        respond(['ok' => false, 'status_text' => 'ERROR: SHARED LEGACY ROUTE STATE INVALID; TRANSITION BLOCKED'], 503);
    }
    if ($action === 'private_node_lost_cleanup') {
        $decision = LifecycleAuthority::cleanupDecision(
            $request['lifecycle_generation'] ?? null,
            (float) ($_SESSION['private_node_grace_until'] ?? 0),
            static fn (): string => read_private_link_mode(
                $config->getString('MYNODE', ''), $config->getString('DVSWITCH_NODE', '')
            )
        );
        if ($decision !== 'authorized') {
            respond([
                'ok' => true,
                'private_node_loss_cleaned' => false,
                'private_node_cleanup_deferred' => true,
                'cleanup_reason' => $decision,
            ]);
        }
    }
    // An unfinished shutdown is neither a live connection nor verified idle.
    // Only an explicit Disconnect or Disconnect DVSwitch may retry a sole pending native owner.
    // Never use an old marker to unlink an unproven current connection.
    // All four stop helpers perform privileged record/socket/two-sided link
    // validation before retiring a remaining private link.
    if ($action !== 'disconnect_selected' && $action !== 'send_dtmf') {
        $observations = collect_native_transition_observations();
        $pending = [];
        $running = [];
        foreach ($observations as $backend => [$observed, $runningKey]) {
            if (($observed['ok'] ?? null) !== true ||
                !is_bool($observed['active'] ?? null) ||
                !is_bool($observed[$runningKey] ?? null) ||
                !is_bool($observed['recovery_pending'] ?? null)) {
                respond(['ok' => false, 'status_text' => 'ERROR: ' . $backend . ' STATUS UNVERIFIED; TRANSITION BLOCKED'], 503);
            }
            if ($observed['active'] || $observed[$runningKey]) {
                $running[] = $backend;
            }
            if (($observed['recovery_pending'] ?? false) === true) {
                $pending[] = $backend;
            }
        }
        if (($running !== [] || $pending !== []) && is_array($sharedLegacyRoute ?? null) && $sharedLegacyRoute['phase'] !== 'idle') {
            respond(['ok' => false, 'status_text' => 'ERROR: CONFLICTING SHARED LEGACY AND NATIVE OWNERSHIP; TRANSITION BLOCKED'], 409);
        }
        if (count($running) > 1) {
            respond(['ok' => false, 'status_text' => 'ERROR: MULTIPLE NATIVE OWNERS; TRANSITION BLOCKED',
                'running_backends' => $running], 409);
        }
        if ($pending !== []) {
            $owner = $pending[0];
            if (!in_array($action, ['disconnect_dvswitch', 'disconnect'], true) || count($pending) !== 1 || $running !== []) {
                respond(['ok' => false, 'status_text' => 'ERROR: NATIVE RECOVERY PENDING; TRANSITION BLOCKED',
                    'recovery_pending' => $pending], 409);
            }
            begin_native_lifecycle_transition();
            match ($owner) {
                'BM' => bm_receive_stop(),
                'TGIF' => tgifd_stop(),
                'IPSC3' => stop_ipsc3_and_verify(),
                'M17' => stop_m17_and_verify_recovery(),
                default => throw new LogicException('Unknown native recovery owner'),
            };
            clear_runtime_targets();
            $_SESSION['last_status'] = 'DISCONNECTED: ' . $owner . ' RECOVERY VERIFIED';
            respond(session_payload($_SESSION['last_status'], ['recovery_pending' => [], 'lifecycle_generation' => LifecycleAuthority::current()]));
        }
    }
    // Main Disconnect always retires the actual managed owner first. Only a
    // verified managed-idle observation permits delegating to direct_link.php.
    // The generation closes the gap between the two requests.
    if ($action === 'disconnect') {
        if (array_key_exists('disconnect_before_connect', $request)) {
            $_SESSION['disconnect_before_connect'] = !empty($request['disconnect_before_connect']);
        }
        $main = trim($config->getString('MYNODE', ''));
        $private = trim($config->getString('DVSWITCH_NODE', ''));
        if (!has_real_config_value($main)) {
            respond(session_payload('ERROR: MYNODE NOT CONFIGURED'), 500);
        }
        if ($running !== []) {
            begin_native_lifecycle_transition();
            $owner = $running[0];
            $result = match ($owner) {
                'BM' => bm_receive_stop(),
                'TGIF' => tgifd_stop(),
                'IPSC3' => stop_ipsc3_and_verify(),
                'M17' => stop_m17_and_verify_recovery(),
                default => throw new LogicException('Unknown native owner'),
            };
            clear_runtime_targets();
            sync_last_direct_target_from_tracking($private);
            $_SESSION['last_status'] = 'DISCONNECTED: ' . $owner;
            respond(session_payload($_SESSION['last_status'], ['native_stop' => $result]));
        }
        $legacy = legacy_cleanup_source_mode();
        $privatePresence = has_real_config_value($private)
            ? managed_private_link_presence(shell_run('/usr/bin/timeout 3 sudo /usr/sbin/asterisk -rx ' .
                escapeshellarg("rpt lstats {$main}")), $private) : 'absent';
        if (in_array($legacy, ['YSF', 'DSTAR', 'P25', 'NXDN'], true) || $privatePresence === 'present') {
            $action = 'disconnect_dvswitch';
        } elseif ($privatePresence !== 'absent') {
            respond(session_payload('ERROR: PRIVATE LINK STATE UNVERIFIED; TRANSITION BLOCKED', ['ok' => false]), 503);
        } else {
            $generation = LifecycleAuthority::current();
            if ($generation === null) {
                respond(['ok' => false, 'status_text' => 'ERROR: LIFECYCLE GENERATION UNAVAILABLE'], 503);
            }
            respond(['ok' => true, 'direct_disconnect_required' => true, 'lifecycle_generation' => $generation]);
        }
    }
    begin_native_lifecycle_transition();
}


/* A private-node row mode change is not a network Connect or retune. */
if ($action === 'switch_private_mode') {
    $myNode = trim($config->getString('MYNODE', ''));
    $dvSwitchNode = trim($config->getString('DVSWITCH_NODE', ''));
    $selectedNode = trim((string) ($request['selected_node'] ?? ''));
    $requestedMode = trim((string) ($request['link_mode'] ?? ''));
    if (!ctype_digit($myNode) || !ctype_digit($dvSwitchNode) || $myNode === $dvSwitchNode
        || $selectedNode !== $dvSwitchNode
        || !in_array($requestedMode, ['transceive', 'local_monitor'], true)) {
        respond(['ok' => false, 'status_text' => 'ERROR: INVALID PRIVATE NODE MODE REQUEST'], 422);
    }

    enforce_dvswitch_link_mode($myNode, $dvSwitchNode, $requestedMode, true);
    $_SESSION['autoload_dvswitch_mode'] = $requestedMode;
    $label = $requestedMode === 'local_monitor' ? 'LOCAL MONITOR' : 'TRANSCEIVE';
    $message = 'SWITCHED: DVSWITCH LINK TO ' . $label;
    // Preserve the active network/target and its last_status. The row action
    // must never change IPSC3 server/slot, tune a TG, or announce a new network.
    respond([
        'ok' => true,
        'status' => $message,
        'status_text' => $message,
        'autoload_dvswitch_mode' => $requestedMode,
        'dvswitch_active_mode' => $requestedMode,
    ]);
}

$ipsc3Slot = trim((string) ($request['ipsc3_slot'] ?? '1'));
$ipsc3Server = strtolower(trim((string) ($request['ipsc3_server'] ?? ($_SESSION['ipsc3_server'] ?? 'us'))));

if (!in_array($ipsc3Server, ['us', 'vk', 'freedmr_uk', 'uk', 'nz'], true)) {
    $ipsc3Server = 'us';
}
$rawDtmfCode = trim((string) ($request['dtmf_code'] ?? $request['dtmf'] ?? $request['digits'] ?? $request['code'] ?? ''));
$selectedNode = preg_replace('/[^0-9]/', '', (string) ($request['selected_node'] ?? '')) ?? '';
$mode = normalize_mode((string) ($request['mode'] ?? ($_SESSION['selected_mode'] ?? 'BM')));
$uiMode = normalize_mode((string) ($request['ui_mode'] ?? $mode));
$autoloadPosted = array_key_exists('autoload_dvswitch', $request);
$autoloadModePosted = array_key_exists('autoload_dvswitch_mode', $request);
$disconnectBeforeConnectPosted = array_key_exists('disconnect_before_connect', $request);

if ($autoloadPosted) {
    $_SESSION['autoload_dvswitch'] = !empty($request['autoload_dvswitch']);
} elseif (!isset($_SESSION['autoload_dvswitch'])) {
    $_SESSION['autoload_dvswitch'] = true;
}

if ($autoloadModePosted) {
    $_SESSION['autoload_dvswitch_mode'] = normalize_autoload_dvswitch_mode($request['autoload_dvswitch_mode']);
} elseif (!isset($_SESSION['autoload_dvswitch_mode'])) {
    $_SESSION['autoload_dvswitch_mode'] = 'transceive';
}

if ($disconnectBeforeConnectPosted) {
    $_SESSION['disconnect_before_connect'] = !empty($request['disconnect_before_connect']);
} elseif (!isset($_SESSION['disconnect_before_connect'])) {
    $_SESSION['disconnect_before_connect'] = false;
}

ensure_allstar_tracking_structures();

if ($mode === 'ASL') {
    $_SESSION['selected_mode'] = normalize_direct_ui_mode($uiMode);
} else {
    $_SESSION['selected_mode'] = $mode;
}

if (is_managed_dvswitch_session_mode($mode)) {
    $_SESSION['autoload_dvswitch'] = true;
}

$myNode = $config->getString('MYNODE', '');
$dvSwitchNode = $config->getString('DVSWITCH_NODE', '');
$bmPassword = $config->getString('BM_SelfcarePassword', '');
$tgifPassword = $config->getString('TGIF_HotspotSecurityKey', '');
$dstarEnabled = config_flag_enabled($config, 'DSTAR_ENABLED');
$p25Enabled = config_flag_enabled($config, 'P25_ENABLED');
$nxdnEnabled = config_flag_enabled($config, 'NXDN_ENABLED');
$autoloadDvSwitchMode = normalize_autoload_dvswitch_mode($_SESSION['autoload_dvswitch_mode'] ?? 'transceive');
$disconnectBeforeConnect = !empty($_SESSION['disconnect_before_connect']);

$hasRealMyNode = has_real_config_value($myNode);
$hasRealDvSwitchNode = has_real_config_value($dvSwitchNode);
$hasRealBmPassword = has_real_config_value($bmPassword);
$hasRealTgifPassword = has_real_config_value($tgifPassword);
$hasDstarConfigured = $hasRealMyNode && $hasRealDvSwitchNode && $dstarEnabled && dvswitch_script_available();
$hasP25Configured = $hasRealMyNode && $hasRealDvSwitchNode && $p25Enabled && dvswitch_script_available();
$hasNxdnConfigured = $hasRealMyNode && $hasRealDvSwitchNode && $nxdnEnabled && dvswitch_script_available();

$managedDigitalConfigured = [
    'DSTAR' => $hasDstarConfigured,
    'P25' => $hasP25Configured,
    'NXDN' => $hasNxdnConfigured,
];

if ($action === 'remember_autoload') {
    $status = (string) ($_SESSION['last_status'] ?? 'IDLE - NO CONNECTIONS');
    respond(session_payload($status));
}

if ($action === '') {
    respond(session_payload((string) ($_SESSION['last_status'] ?? 'IDLE - NO CONNECTIONS')));
}

if (
    $action !== 'connect' &&
    $action !== 'disconnect' &&
    $action !== 'disconnect_all' &&
    $action !== 'disconnect_selected' &&
    $action !== 'disconnect_dvswitch' &&
    $action !== 'private_node_lost_cleanup' &&
    $action !== 'send_dtmf'
) {
    respond(session_payload('ERROR: INVALID ACTION'), 400);
}

// Validate the requested destination before stopping a healthy source. These
// are the same destination constraints used later by the individual routes.
// Preserve the established YSF target syntax and all gateway timing safeguards.
if ($action === 'connect' && in_array($mode, ['BM', 'TGIF', 'IPSC3', 'YSF', 'DSTAR', 'P25', 'NXDN', 'M17'], true)) {
    if (!$hasRealMyNode || !$hasRealDvSwitchNode) {
        respond(session_payload('ERROR: DIGITAL NODE CONFIGURATION MISSING', ['ok' => false]), 503);
    }
    $preflightTarget = preg_replace('/[^0-9]/', '', $rawTarget) ?? '';
    $destinationValid = match ($mode) {
        'BM' => preg_match('/^[0-9]{1,7}#?$/', $rawTarget) === 1 && (!str_ends_with($rawTarget, '#') || (int) $rawTarget > 0),
        'TGIF' => preg_match('/^[0-9]{1,8}$/', $preflightTarget) === 1 && (int) $preflightTarget <= 16777215 && $hasRealTgifPassword,
        'IPSC3' => preg_match('/^[0-9]{1,8}$/', $preflightTarget) === 1 &&
            (int) $preflightTarget >= 1 && (int) $preflightTarget <= 16777215 && in_array($ipsc3Slot, ['1', '2'], true),
        'M17' => preg_match('/^(M17-M17#|M17-[A-Z0-9-]+ [A-Z])$/', strtoupper(trim((string) preg_replace('/\s+/', ' ', $rawTarget)))) === 1,
        'YSF' => $rawTarget !== '' && dvswitch_script_available(),
        default => !empty($managedDigitalConfigured[$mode]) && normalize_managed_digital_target($mode, $rawTarget) !== '',
    };
    if (!$destinationValid) {
        respond(session_payload('ERROR: INVALID OR UNCONFIGURED DESTINATION; CURRENT AUDIO PATH UNCHANGED', ['ok' => false]), 422);
    }
    // Validate private user audio settings before the previous network is retired.
    $nativeConfig = match ($mode) {
        'BM' => ['bmtd', 'bmtd/config/bmtd.ini'],
        'TGIF' => ['tgifd', 'tgif/config/tgifd.ini'],
        'IPSC3' => ['ipsc3d', 'ipsc3/config/ipsc3d.ini'],
        'M17' => ['m17d', 'm17d/config/m17d.ini'],
        default => null,
    };
    if ($nativeConfig !== null) {
        $base = dirname(__DIR__);
        $validation = shell_run('/usr/bin/python3 ' . escapeshellarg($base . '/bin/alltune2-native-config-check.py') .
            ' ' . escapeshellarg($nativeConfig[0]) . ' ' . escapeshellarg($base . '/' . $nativeConfig[1]));
        if ($validation !== 'OK') {
            // Only the validator's fixed, non-secret error vocabulary reaches clients.
            $detail = str_starts_with($validation, 'INVALID: ') ? substr($validation, 9) : 'configuration validation unavailable';
            respond(session_payload('ERROR: ' . $mode . ' AUDIO CONFIGURATION INVALID: ' . $detail .
                '; CURRENT AUDIO PATH UNCHANGED', ['ok' => false]), 422);
        }
    }
}

if ($action === 'connect' && !empty($_SESSION['legacy_cleanup_pending']) && !empty($running)) {
    respond(session_payload('ERROR: CONFLICTING LEGACY AND NATIVE CLEANUP; DISCONNECT DVSWITCH BEFORE SWITCHING', ['ok' => false]), 409);
}

// All four legacy gateway destinations share a single entry path. This
// executes before native-specific stop branches and never falls through.
if ($action === 'connect' && in_array($mode, ['YSF', 'DSTAR', 'P25', 'NXDN'], true)) {
    $legacyTarget = $mode === 'YSF' ? $rawTarget : normalize_managed_digital_target($mode, $rawTarget);
    connect_legacy_destination($mode, $legacyTarget, $running[0] ?? '', $myNode, $dvSwitchNode, $autoloadDvSwitchMode);
}

if ($action === 'connect' && in_array($mode, ['BM', 'TGIF', 'IPSC3', 'M17'], true) &&
    isset($running[0]) && $running[0] !== $mode &&
    ($observations[$running[0]][0]['active'] ?? null) !== true) {
    // A process which exists but has not established audio must not be
    // mistaken for idle by the ordinary native-start fallbacks.
    respond(session_payload('ERROR: PREVIOUS NATIVE BACKEND NOT READY; DISCONNECT DVSWITCH BEFORE SWITCHING', ['ok' => false]), 409);
}

/*
 * ALLTUNE2 BM SAME-NETWORK FAST RETUNE
 *
 * A live BMTD instance already owns the native BM audio path.  A BM->BM
 * talkgroup change must not walk through M17/IPSC3/cross-network recovery.
 * Keep the lifecycle lock for concurrency protection, tune BMTD in place,
 * update normal AllTune2 session state, then return immediately.
 *
 * If BMTD is not already active, fall through unchanged to the normal
 * cross-network/fresh-start BM path below.
 */
if ($action === 'connect' && $mode === 'BM') {
    $bmFastTarget = trim($rawTarget);

    if (
        $bmFastTarget === '' ||
        preg_match('/^[0-9]{1,7}#?$/', $bmFastTarget) !== 1
    ) {
        respond(
            session_payload(
                'ERROR: INVALID BRANDMEISTER TALKGROUP',
                ['ok' => false]
            ),
            422
        );
    }

    $bmFastHelper =
        '/var/www/html/alltune2/bmtd/alltune2-bmtd-helper.sh';

    if (is_file($bmFastHelper)) {
        // Reuse the fresh observation obtained under the lifecycle authority.
        $bmFastStatus = bm_receive_status();

        if (
            is_array($bmFastStatus) &&
            !empty($bmFastStatus['ok']) &&
            !empty($bmFastStatus['active']) &&
            !empty($bmFastStatus['bmtd_running'])
        ) {
            $bmFastResult = bm_receive_tune($bmFastTarget);

            if (
                empty($bmFastResult['ok']) ||
                empty($bmFastResult['active']) ||
                empty($bmFastResult['bmtd_running'])
            ) {
                respond(
                    session_payload(
                        'ERROR: BMTD FAST RETUNE FAILED',
                        [
                            'ok' => false,
                            'bmtd' => $bmFastResult,
                        ]
                    ),
                    500
                );
            }

            $_SESSION['selected_mode'] = 'BM';
            $_SESSION['last_mode'] = 'BM';

            $_SESSION['dmr_ready'] = true;
            $_SESSION['dmr_network'] = 'BM';
            $_SESSION['dmr_active_network'] = 'BM';
            $_SESSION['dmr_active_target'] = $bmFastTarget;

            set_managed_dvswitch_state(
                'BM',
                $bmFastTarget
            );

            if ($hasRealMyNode && $hasRealDvSwitchNode) {
                enforce_dvswitch_link_mode($myNode, $dvSwitchNode, $autoloadDvSwitchMode);
            }

            $_SESSION['last_status'] =
                'CONNECTED: TG ' . $bmFastTarget . ' (BM)';

            respond(
                session_payload(
                    $_SESSION['last_status'],
                    [
                        'ok' => true,
                        'bmtd' => $bmFastResult,
                        'fast_retune' => true,
                    ]
                )
            );
        }
    }
}

/* Native IPSC3 handoffs and same-network TGIF retunes use the observations
 * already collected under the lifecycle lock. No repeated full legacy
 * teardown before an eligible native-to-native transfer. */
if ($action === 'connect' && $hasRealMyNode && $hasRealDvSwitchNode && isset($observations)) {
    $nativeSource = $running[0] ?? '';
    $sourceObservation = $observations[$nativeSource][0] ?? [];
    $nativeTarget = match ($mode) {
        'BM' => trim($rawTarget),
        'M17' => strtoupper(trim((string) preg_replace('/\s+/', ' ', $rawTarget))),
        default => preg_replace('/[^0-9]/', '', $rawTarget) ?? '',
    };
    $validDestination = match ($mode) {
        'BM' => preg_match('/^[0-9]{1,7}#?$/', $nativeTarget) === 1 && (!str_ends_with($nativeTarget, '#') || (int) $nativeTarget > 0),
        'TGIF' => preg_match('/^[0-9]{1,8}$/', $nativeTarget) === 1 && (int) $nativeTarget <= 16777215 && $hasRealTgifPassword,
        'M17' => preg_match('/^(M17-M17#|M17-[A-Z0-9-]+ [A-Z])$/', $nativeTarget) === 1,
        'IPSC3' => preg_match('/^[0-9]{1,8}$/', $nativeTarget) === 1 &&
            (int) $nativeTarget >= 1 && (int) $nativeTarget <= 16777215 && in_array($ipsc3Slot, ['1', '2'], true),
        default => false,
    };
    if ($validDestination && ($sourceObservation['active'] ?? null) === true) {
        if ($nativeSource !== $mode && in_array($nativeSource, ['BM', 'TGIF', 'IPSC3', 'M17'], true) &&
            ($nativeSource === 'M17' || $mode === 'M17')) {
            if ($mode === 'IPSC3') $nativeTarget = (string) (int) $nativeTarget;
            $result = try_m17_dmr_handoff($nativeSource, $mode, $nativeTarget, $ipsc3Slot, $ipsc3Server);
            if ($result !== null) {
                enforce_dvswitch_link_mode($myNode, $dvSwitchNode, $autoloadDvSwitchMode);
                if ($mode === 'M17') publish_m17_connection($nativeTarget, $result);
                publish_native_dmr_connection($mode, $nativeTarget, $result, $ipsc3Slot, $ipsc3Server);
            }
        }
        if ($mode === 'TGIF' && $nativeSource === 'TGIF') {
            $result = tgifd_tune($nativeTarget);
            if (($result['ok'] ?? null) !== true || ($result['active'] ?? null) !== true ||
                ($result['tgif_running'] ?? null) !== true || ($result['recovery_pending'] ?? null) !== false ||
                ($result['target'] ?? null) !== $nativeTarget) {
                respond(session_payload('ERROR: TGIFD RETUNE FAILED', ['ok' => false, 'tgifd' => $result]), 503);
            }
            enforce_dvswitch_link_mode($myNode, $dvSwitchNode, $autoloadDvSwitchMode);
            publish_native_dmr_connection('TGIF', $nativeTarget, $result);
        }
        // M17 has its own handoff family. If its fast transfer is unavailable,
        // fall through only to the ordinary verified stop/start path.
        if ($nativeSource !== $mode && in_array($nativeSource, ['BM', 'TGIF', 'IPSC3'], true) &&
            in_array($mode, ['BM', 'TGIF', 'IPSC3'], true) &&
            ($nativeSource === 'IPSC3' || $mode === 'IPSC3')) {
            if ($mode === 'IPSC3') $nativeTarget = (string) (int) $nativeTarget;
            $result = try_ipsc3_dmr_handoff($nativeSource, $mode, $nativeTarget, $ipsc3Slot, $ipsc3Server);
            if ($result !== null) {
                enforce_dvswitch_link_mode($myNode, $dvSwitchNode, $autoloadDvSwitchMode);
                publish_native_dmr_connection($mode, $nativeTarget, $result, $ipsc3Slot, $ipsc3Server);
            }
        }
    }
}

/*
 * M17D / IPSC3D native backend safety:
 * Keep each network on its dedicated backend and preserve the existing
 * Analog_Bridge configuration.
 */
if ($action === 'connect' && $mode === 'M17') {
    if (!(is_file(dirname(__DIR__) . '/m17d/alltune2-m17d-helper.sh') && is_file(dirname(__DIR__) . '/m17d/alltune2-m17d-runner.sh') && (is_file(dirname(__DIR__) . '/m17d/bin/m17d-arm64') || is_file(dirname(__DIR__) . '/m17d/bin/m17amd64')))) {
        respond(session_payload('ERROR: M17D NOT INSTALLED', ['ok' => false]), 503);
    }
    $m17Target = strtoupper(trim((string) preg_replace('/\s+/', ' ', $rawTarget)));
    if (!preg_match('/^(M17-M17#|M17-[A-Z0-9-]+ [A-Z])$/', $m17Target)) {
        respond(session_payload(
            'ERROR: M17 TARGET MUST BE REFLECTOR MODULE, FOR EXAMPLE M17-432 C, OR M17-M17# FOR PARROT',
            ['ok' => false]
        ), 422);
    }
    // A network switch to M17 uses the established targeted digital
    // teardown. This stops BM/TGIF or clears MMDVM gateway routes and only
    // disconnects only the configured private DVSwitch node, not unrelated ASL/EchoLink callers.
    $previousDigital = active_managed_dvswitch_mode();
    $bmWasActive = bm_receive_is_active();
    $tgifWasActive = tgifd_is_active();
    $ipsc3Status = $observations['IPSC3'][0];
    $m17Status = $observations['M17'][0];
    $ipsc3WasRunning = ipsc3d_status_running($ipsc3Status);
    $ipsc3Handoff = $ipsc3WasRunning;
    $m17WasRunning = m17d_status_running($m17Status);
    $m17WasActive = !empty($m17Status['active']);

    if (!$m17WasActive || ($m17Status['target'] ?? null) !== $m17Target) {
        $preflight = json_decode(shell_run('sudo -n ' . escapeshellarg(dirname(__DIR__) . '/m17d/alltune2-m17d-helper.sh') .
            ' preflight ' . escapeshellarg($m17Target)), true);
        if (!is_array($preflight) || ($preflight['ok'] ?? null) !== true || ($preflight['target'] ?? null) !== $m17Target) {
            respond(session_payload('ERROR: M17 DESTINATION UNAVAILABLE; CURRENT AUDIO PATH UNCHANGED',
                ['ok' => false, 'm17_preflight' => $preflight]), 503);
        }
    }

    if (prepare_legacy_source_for_native('M17', $running[0] ?? '', $myNode, $dvSwitchNode)) {
        $previousDigital = '';
    }

    if ($m17WasRunning && !$m17WasActive) {
        stop_m17_and_verify_recovery();
        $m17WasRunning = false;
    }

    // Even if M17 itself is healthy, an IPSC3 process must never coexist
    // with it. Repair an already-overlapped state before tune/start.
    if ($ipsc3WasRunning) {
        stop_ipsc3_and_verify();
        $ipsc3WasRunning = false;

        // IPSC3 is a first-class managed native backend. Its helper has
        // stopped the daemon and removed the configured private link; clear
        // the old runtime state before M17 is allowed to start or be announced.
        clear_runtime_targets();
        if ($hasRealMyNode && $hasRealDvSwitchNode && read_private_link_mode($myNode, $dvSwitchNode) !== 'absent') {
            respond(session_payload(
                'ERROR: IPSC3 PRIVATE LINK STILL PRESENT; M17 NOT STARTED',
                ['ok' => false]
            ), 503);
        }
    }

    if (!$m17WasRunning && ($ipsc3Handoff || $bmWasActive || $tgifWasActive || $previousDigital !== '')) {
        if (!$hasRealMyNode || !$hasRealDvSwitchNode) {
            respond(session_payload('ERROR: DIGITAL HANDOFF NODE CONFIGURATION MISSING', ['ok' => false]), 503);
        }
        $_SESSION['private_node_grace_until'] = microtime(true) + 30.0;

        // IPSC3 stop already disconnects the configured private node. For every other family use
        // the proven targeted Disconnect-DVSwitch teardown. Do not issue a
        // second blind disconnect after a verified IPSC3 stop.
        if (!$ipsc3Handoff) {
            disconnect_only_dvswitch_link($myNode, $dvSwitchNode);
        }

        // Stopping a native backend and reclaiming USRP must be completed
        // before the M17 wrapper takes UDP34001 from Analog_Bridge.
        if (
            bm_receive_is_active() ||
            tgifd_is_active() ||
            ipsc3d_status_running(ipsc3d_runtime_status())
        ) {
            respond(session_payload(
                'ERROR: DIGITAL BACKEND STILL ACTIVE; M17 NOT STARTED',
                ['ok' => false]
            ), 503);
        }
        clear_runtime_targets();
        // This is AFTER the accepted cleanup (not a replacement for it).
        // Never shorten existing MMDVM/DMR settlement logic.
        // MMDVM-backed modes require the longer proven cleanup/settle;
        // BM/TGIF handoff uses the verified M17 startup readiness instead.
        if (in_array($previousDigital, ['YSF', 'DSTAR', 'P25', 'NXDN'], true)) {
            pause_seconds(5.0);
        }
    }
    // The M17 guarded launcher additionally checks BOTH nodes are idle,
    // existing USRP port ownership, and reflector link readiness.
    $result = m17d_run($m17WasActive ? 'tune' : 'start', $m17Target);
    if (empty($result['ok']) || empty($result['active'])) {
        $detail = trim((string) ($result['message'] ?? ''));
        $message = 'ERROR: M17D START FAILED';
        if ($detail !== '') {
            $message .= ' - ' . $detail;
        }
        respond(session_payload($message, ['ok' => false, 'm17d' => $result]), 503);
    }

    $requestedLinkMode = normalize_autoload_dvswitch_mode(
        (string) ($_SESSION['autoload_dvswitch_mode'] ?? 'transceive')
    );

    if ($hasRealMyNode && $hasRealDvSwitchNode) {
        enforce_dvswitch_link_mode($myNode, $dvSwitchNode, $requestedLinkMode);
    }

    publish_m17_connection($m17Target, $result);
}

$m17Current = $observations['M17'][0] ?? m17d_runtime_status();
if (m17d_status_running($m17Current)) {
    if ($action === 'disconnect_dvswitch') {
        $result = stop_m17_and_verify_recovery();
        clear_runtime_targets();
        $_SESSION['last_mode'] = '';
        $_SESSION['last_status'] = 'DISCONNECTED: M17';
        respond(session_payload($_SESSION['last_status'], ['m17d' => $result, 'lifecycle_generation' => LifecycleAuthority::current()]));
    }

    if (in_array($action, ['disconnect_all', 'private_node_lost_cleanup'], true)) {
        stop_m17_and_verify_recovery();
        clear_runtime_targets();
        /* Continue into the common cleanup so direct links/state are also cleared. */
    }

    if ($action === 'connect' && in_array($mode, ['BM', 'TGIF', 'IPSC3'], true)) {
        // M17 owns USRP 34001 directly. Its stop helper verifies complete
        // unlink of the configured private node and Analog_Bridge rebind before we start the normal
        // existing destination branch (which performs its OWN mode setup).
        $_SESSION['private_node_grace_until'] = microtime(true) + 30.0;
        $m17Stopped = stop_m17_and_verify_recovery();
        clear_runtime_targets();
        // Native destination uses its own verified readiness path.
        // Continue into the established destination logic.
    } elseif ($action === 'connect') {
        respond(session_payload('ERROR: M17 HANDOFF ACTION UNSUPPORTED', ['ok' => false]), 409);
    }
}

/*
 * IPSC3D native backend control.
 * Native audio owns USRP directly; the helper/backend control channel handles
 * tune/state independently of the legacy MMDVM_Bridge/Analog_Bridge audio path.
 * Analog_Bridge.ini is never changed here.
 */
if ($action === 'connect' && $mode === 'IPSC3') {
    if (!(is_file(dirname(__DIR__) . '/ipsc3/alltune2-ipsc3d-helper.sh') && (is_file(dirname(__DIR__) . '/ipsc3/bin/ipsc3d-arm64') || is_file(dirname(__DIR__) . '/ipsc3/bin/ipsc3d-amd64')) && is_file(dirname(__DIR__) . '/ipsc3/config/ipsc3d.ini'))) {
        respond(session_payload('ERROR: IPSC3D NOT INSTALLED', ['ok' => false]), 503);
    }

    $ipsc3Target = preg_replace('/[^0-9]/', '', $rawTarget) ?? '';

    if ($ipsc3Target === '') {
        respond(session_payload(
            'ERROR: IPSC3 TARGET MUST BE A NUMERIC TALKGROUP',
            ['ok' => false]
        ), 422);
    }

    if (!in_array($ipsc3Slot, ['1', '2'], true)) {
        respond(session_payload(
            'ERROR: IPSC3 TIMESLOT MUST BE 1 OR 2',
            ['ok' => false]
        ), 422);
    }

    prepare_legacy_source_for_native('IPSC3', $running[0] ?? '', $myNode, $dvSwitchNode);

    $current = $observations['IPSC3'][0];
    $alreadyActive = !empty($current['active']);
    $alreadyRunning = ipsc3d_status_running($current);
    // M17 was already observed and, if necessary, stopped in its guarded
    // branch above under the same lifecycle authority.

    if (!$alreadyRunning) {
        $previousDigital = active_managed_dvswitch_mode();
        $bmWasActive = bm_receive_is_active();
        $tgifWasActive = tgifd_is_active();

        if ($bmWasActive || $tgifWasActive || ($previousDigital !== '' && $previousDigital !== 'IPSC3')) {
            if (!$hasRealMyNode || !$hasRealDvSwitchNode) {
                respond(session_payload(
                    'ERROR: DIGITAL HANDOFF NODE CONFIGURATION MISSING',
                    ['ok' => false]
                ), 503);
            }

            $_SESSION['private_node_grace_until'] = microtime(true) + 30.0;

            disconnect_only_dvswitch_link($myNode, $dvSwitchNode);

            if (bm_receive_is_active() || tgifd_is_active()) {
                respond(session_payload(
                    'ERROR: PREVIOUS DIGITAL BACKEND STILL ACTIVE; IPSC3 NOT STARTED',
                    ['ok' => false]
                ), 503);
            }

            clear_runtime_targets();

            if (in_array($previousDigital, ['YSF', 'DSTAR', 'P25', 'NXDN'], true)) {
                pause_seconds(5.0);
            }
        }
    }

    $result = ipsc3d_run($alreadyActive ? 'tune' : 'start', $ipsc3Target, $ipsc3Slot, $ipsc3Server);
    legacy_transition_timing_mark('native_start');

    if (empty($result['ok']) || empty($result['active'])) {
        respond(session_payload(
            'ERROR: IPSC3D START FAILED',
            ['ok' => false, 'ipsc3d' => $result]
        ), 503);
    }

    $requestedLinkMode = normalize_autoload_dvswitch_mode(
        (string) ($_SESSION['autoload_dvswitch_mode'] ?? 'transceive')
    );

    if ($hasRealMyNode && $hasRealDvSwitchNode) {
        enforce_dvswitch_link_mode($myNode, $dvSwitchNode, $requestedLinkMode);
    }
    legacy_transition_timing_mark('link');

    $_SESSION['selected_mode'] = 'IPSC3';
    $_SESSION['ipsc3_slot'] = $ipsc3Slot;
    $_SESSION['ipsc3_server'] = $ipsc3Server;
    $_SESSION['last_mode'] = 'IPSC3';
    $_SESSION['last_target'] = $ipsc3Target;
    $_SESSION['pending_target'] = $ipsc3Target;
    $_SESSION['pending_tg'] = $ipsc3Target;

    $_SESSION['dmr_network'] = 'IPSC3';
    $_SESSION['dmr_ready'] = true;
    $_SESSION['dmr_active_network'] = 'IPSC3';
    $_SESSION['dmr_active_target'] = $ipsc3Target;

    $_SESSION['managed_dvswitch_mode'] = 'IPSC3';
    $_SESSION['managed_dvswitch_target'] = $ipsc3Target;
    $_SESSION['dvswitch_autoloaded'] = true;

    $_SESSION['private_node_grace_until'] = microtime(true) + 10.0;
    $_SESSION['last_status'] = 'CONNECTED: TG ' . $ipsc3Target . ' (IPSC3)';

    respond(session_payload(
        $_SESSION['last_status'],
        ['ipsc3d' => $result]
    ));
}

$ipsc3Current = $observations['IPSC3'][0] ?? ipsc3d_runtime_status();

if (ipsc3d_status_running($ipsc3Current)) {
    if ($action === 'disconnect_dvswitch') {
        $result = stop_ipsc3_and_verify();

        clear_runtime_targets();
        $_SESSION['last_mode'] = '';
        $_SESSION['last_status'] = 'DISCONNECTED: IPSC3';

        respond(session_payload(
            $_SESSION['last_status'],
            ['ipsc3d' => $result, 'lifecycle_generation' => LifecycleAuthority::current()]
        ));
    }

    if (
        $action === 'connect' &&
        in_array($mode, ['BM', 'TGIF'], true)
    ) {
        $_SESSION['private_node_grace_until'] = microtime(true) + 30.0;

        $result = stop_ipsc3_and_verify();

        clear_runtime_targets();
        /* Continue into the existing destination branch. */
    }

    if ($action === 'disconnect_all' || $action === 'private_node_lost_cleanup') {
        $result = stop_ipsc3_and_verify();

        clear_runtime_targets();
        /* Continue into the existing handler below. */
    }
}

if ($action === 'send_dtmf') {
    $baseStatus = (string) ($_SESSION['last_status'] ?? 'IDLE - NO CONNECTIONS');

    if (!$hasRealMyNode) {
        respond(session_payload($baseStatus, [
            'ok' => false,
            'status' => 'ERROR: MYNODE NOT CONFIGURED',
            'status_text' => 'ERROR: MYNODE NOT CONFIGURED',
            'dtmf_code' => '',
        ]), 500);
    }

    $dtmfCode = validate_dtmf_code($rawDtmfCode);

    if ($dtmfCode === '') {
        respond(session_payload($baseStatus, [
            'ok' => false,
            'status' => 'ERROR: INVALID DTMF CODE',
            'status_text' => 'ERROR: INVALID DTMF CODE',
            'dtmf_code' => normalize_dtmf_code($rawDtmfCode),
        ]), 422);
    }

    $dtmfResult = asterisk_rpt_fun($myNode, $dtmfCode);

    if (dtmf_command_failed($dtmfResult)) {
        respond(session_payload($baseStatus, [
            'ok' => false,
            'status' => 'ERROR: DTMF SEND FAILED',
            'status_text' => 'ERROR: DTMF SEND FAILED',
            'dtmf_code' => $dtmfCode,
            'dtmf_result' => $dtmfResult,
        ]), 500);
    }

    respond(session_payload($baseStatus, [
        'ok' => true,
        'status' => 'DTMF SENT: ' . $dtmfCode,
        'status_text' => 'DTMF SENT: ' . $dtmfCode,
        'dtmf_code' => $dtmfCode,
        'dtmf_result' => $dtmfResult,
    ]));
}

if ($action === 'disconnect_all') {
    /*
     * Disconnect All must clear every backend family by actual runtime state,
     * not by whichever dashboard mode happens to be selected. M17/IPSC3 may
     * already have been stopped by their guarded blocks above.
     */
    $m17Now = m17d_runtime_status();
    if (m17d_status_running($m17Now)) {
        stop_m17_and_verify_recovery();
    }

    $ipsc3Now = ipsc3d_runtime_status();
    if (ipsc3d_status_running($ipsc3Now)) {
        stop_ipsc3_and_verify();
    }

    if (bm_receive_is_active()) {
        bm_receive_stop();
        pause_seconds(0.5);
    }

    if (tgifd_is_active()) {
        tgifd_stop();
        pause_seconds(0.5);
    }

    $managedModeForDisconnectAll = legacy_cleanup_source_mode();
    if (in_array($managedModeForDisconnectAll, ['YSF', 'DSTAR', 'P25', 'NXDN'], true)) {
        legacy_route_commit('pending', $managedModeForDisconnectAll, '', microtime(true) + 30.0);
        dvswitch_disconnect_mode($managedModeForDisconnectAll);
        pause_seconds(1.0);
    }

    shell_run('sudo /usr/bin/systemctl restart asterisk.service');
    pause_seconds(2.0);
    if (in_array($managedModeForDisconnectAll, ['YSF', 'DSTAR', 'P25', 'NXDN'], true)) {
        verify_legacy_private_link_absent($myNode, $dvSwitchNode);
        legacy_route_commit('idle');
    }

    clear_allstar_tracking();
    clear_runtime_targets();

    $_SESSION['last_status'] = 'IDLE - NO CONNECTIONS';
    respond(session_payload($_SESSION['last_status']));
}

if ($action === 'disconnect_dvswitch') {
    if (!$hasRealMyNode) {
        $_SESSION['last_status'] = 'ERROR: MYNODE NOT CONFIGURED';
        respond(session_payload($_SESSION['last_status']), 500);
    }

    if (!$hasRealDvSwitchNode) {
        $_SESSION['last_status'] = 'ERROR: DVSWITCH NOT CONFIGURED';
        respond(session_payload($_SESSION['last_status']), 500);
    }

    disconnect_only_dvswitch_link($myNode, $dvSwitchNode);

    $_SESSION['last_status'] = 'DISCONNECTED: DVSWITCH LINK ' . $dvSwitchNode;
    respond(session_payload($_SESSION['last_status'], ['lifecycle_generation' => LifecycleAuthority::current()]));
}

if ($action === 'private_node_lost_cleanup') {
    if ($hasRealMyNode && $hasRealDvSwitchNode) {
        disconnect_only_dvswitch_link($myNode, $dvSwitchNode);
    } else {
        clear_runtime_targets();
    }

    $_SESSION['last_status'] = 'IDLE - NO CONNECTIONS';
    respond(session_payload($_SESSION['last_status'], [
        'private_node_loss_cleaned' => true,
    ]));
}

if ($action === 'disconnect_selected') {
    if (!$hasRealMyNode) {
        $_SESSION['last_status'] = 'ERROR: MYNODE NOT CONFIGURED';
        respond(session_payload($_SESSION['last_status']), 500);
    }

    if ($selectedNode === '') {
        $_SESSION['last_status'] = 'ERROR: INVALID ALLSTAR NODE';
        respond(session_payload($_SESSION['last_status']), 422);
    }

    ensure_allstar_tracking_structures();

    $trackedModes = $_SESSION['allstar_link_modes'];
    $trackedOrder = $_SESSION['allstar_link_order'];

    $isTrackedDirectNode =
        array_key_exists($selectedNode, $trackedModes) ||
        in_array($selectedNode, $trackedOrder, true);

    if (!$isTrackedDirectNode) {
        $_SESSION['last_status'] = 'ERROR: ALLSTAR NODE NOT TRACKED';
        respond(session_payload($_SESSION['last_status']), 404);
    }

    $selectedUiMode = tracked_allstar_ui_mode($selectedNode);

    asterisk_ilink_disconnect($myNode, $selectedNode);
    pause_seconds(0.5);
    untrack_allstar_link($selectedNode);
    sync_last_direct_target_from_tracking($dvSwitchNode);

    $_SESSION['last_status'] = 'DISCONNECTED: ' . direct_node_status_label($selectedUiMode) . ' ' . $selectedNode;
    respond(session_payload($_SESSION['last_status']));
}

if ($action === 'connect') {
    $digitsOnlyTarget = preg_replace('/[^0-9]/', '', $rawTarget) ?? '';
    $bmTarget = $mode === 'BM' ? normalize_bm_target($rawTarget) : '';
    $directUiMode = $mode === 'ASL' || $mode === 'ECHO'
        ? normalize_direct_ui_mode($uiMode === 'BM' || $uiMode === 'TGIF' || $uiMode === 'YSF' ? $mode : $uiMode)
        : $mode;

    if ($mode === 'ASL' || $mode === 'ECHO') {
        $_SESSION['selected_mode'] = $directUiMode;
    } else {
        $_SESSION['selected_mode'] = $mode;
    }

    if (is_dmr_mode($mode)) {
        $previousModeForTargetFallback = normalize_mode((string) ($_SESSION['last_mode'] ?? $_SESSION['selected_mode'] ?? ''));
        $pendingTarget = (string) ($_SESSION['pending_tg'] ?? '');

        if ($pendingTarget === '' && in_array($previousModeForTargetFallback, ['BM', 'TGIF'], true)) {
            $pendingTarget = (string) ($_SESSION['pending_target'] ?? '');
        }

        $effectiveTarget = $mode === 'BM' ? $bmTarget : $digitsOnlyTarget;

        if ($effectiveTarget === '' && $pendingTarget !== '') {
            $rawTarget = $pendingTarget;
            $digitsOnlyTarget = preg_replace('/[^0-9]/', '', $pendingTarget) ?? '';
            $bmTarget = $mode === 'BM' ? normalize_bm_target($pendingTarget) : '';
        }
    }

    if ($rawTarget === '' && $digitsOnlyTarget === '' && $bmTarget === '') {
        $_SESSION['last_status'] = 'ERROR: INVALID TG / NODE / YSF / DIGITAL TARGET';
        respond(session_payload($_SESSION['last_status']), 422);
    }

    if ($mode === 'ASL' || $mode === 'ECHO') {
        if (!$hasRealMyNode) {
            $_SESSION['last_status'] = 'ERROR: ALLSTAR NOT CONFIGURED';
            respond(session_payload($_SESSION['last_status']), 500);
        }

        if ($digitsOnlyTarget === '') {
            $_SESSION['last_status'] = 'ERROR: INVALID ALLSTAR NODE';
            respond(session_payload($_SESSION['last_status']), 422);
        }

        if ($directUiMode === 'ECHO') {
            validate_echolink_target_or_fail($digitsOnlyTarget, static function (string $message, int $statusCode): never {
                $_SESSION['last_status'] = $message;
                respond(session_payload($_SESSION['last_status']), $statusCode);
            });
        }

        if ($disconnectBeforeConnect) {
            disconnect_all_managed_links($myNode, $dvSwitchNode);
        }

        asterisk_ilink_connect($myNode, $digitsOnlyTarget, $autoloadDvSwitchMode);
        track_allstar_link($digitsOnlyTarget, $autoloadDvSwitchMode, $directUiMode);

        $_SESSION['last_mode'] = $directUiMode;
        $_SESSION['last_target'] = $digitsOnlyTarget;
        $_SESSION['pending_target'] = $digitsOnlyTarget;

        $_SESSION['last_status'] = 'CONNECTED: ' . direct_node_status_label($directUiMode) . ' ' . $digitsOnlyTarget;
        respond(session_payload($_SESSION['last_status']));
    }

    /*
     * Managed networks already replace the previous private-network target in
     * their normal handoff paths. Disconnect Before Connect must not invoke the
     * broad direct-link teardown here; doing so disconnects unrelated ASL/EchoLink
     * rows and doubles the network-to-network wait. The checkbox remains global
     * for direct ASL/EchoLink Connect actions above.
     */

    /*
     * ALLTUNE2 NATIVE BMTD BM CONTROL
     *
     * BrandMeister is owned by the BMTD helper.  Intercept BM here so
     * the older Analog_Bridge/STFU BM path below cannot take ownership.
     *
     * M17 and IPSC3 handoff/recovery has already occurred above this
     * point.  The existing cross-family helper handles transitions from
     * MMDVM-backed YSF/D-Star/P25/NXDN.  TGIFD is explicitly stopped
     * because it shares the direct native DMR audio path with BMTD.
     */
    if ($mode === 'BM') {
        $connectTarget = trim($rawTarget);

        if (
            $connectTarget === '' ||
            preg_match('/^[0-9]{1,7}#?$/', $connectTarget) !== 1
        ) {
            $_SESSION['last_status'] =
                'ERROR: INVALID BRANDMEISTER TALKGROUP';

            respond(
                session_payload(
                    $_SESSION['last_status'],
                    ['ok' => false]
                ),
                422
            );
        }

        /*
         * Cross from YSF/D-Star/P25/NXDN into the native-DMR family.
         * This preserves the existing targeted handoff behavior rather
         * than doing a broad AllStar/EchoLink disconnect.
         */
        prepare_legacy_source_for_native('BM', $running[0] ?? '', $myNode, $dvSwitchNode);

        /*
         * BMTD and TGIFD must never own the native DMR audio path at the
         * same time.
         */
        $handoffResult = null;
        if (tgifd_is_active()) {
            $handoffResult = try_bm_tgif_handoff('TGIF', $connectTarget);
            if ($handoffResult === null) {
                tgifd_stop();
            }
        }

        $bmHelper =
            '/var/www/html/alltune2/bmtd/alltune2-bmtd-helper.sh';

        if (!is_file($bmHelper)) {
            $_SESSION['last_status'] =
                'ERROR: BMTD HELPER NOT INSTALLED';

            respond(
                session_payload(
                    $_SESSION['last_status'],
                    ['ok' => false]
                ),
                503
            );
        }

        /*
         * Same-network TG changes should use tune.  A fresh BM entry
         * starts BMTD and lets its helper claim the native USRP path.
         */
        $bmAction =
            $handoffResult === null && bm_receive_is_active()
                ? 'tune'
                : 'start';

        $command =
            'sudo ' .
            escapeshellarg($bmHelper) .
            ' ' .
            escapeshellarg($bmAction) .
            ' ' .
            escapeshellarg($connectTarget);

        $bmRaw = $handoffResult === null ? trim(shell_run($command)) : '';
        $bmResult = $handoffResult ?? json_decode($bmRaw, true);

        if (!is_array($bmResult)) {
            $_SESSION['last_status'] =
                'ERROR: BMTD HELPER RETURNED INVALID JSON';

            respond(
                session_payload(
                    $_SESSION['last_status'],
                    [
                        'ok' => false,
                        'bmtd_raw' => $bmRaw,
                    ]
                ),
                500
            );
        }

        if (
            empty($bmResult['ok']) ||
            empty($bmResult['active']) ||
            empty($bmResult['bmtd_running'])
        ) {
            $_SESSION['last_status'] =
                'ERROR: BMTD FAILED TO START/TUNE';

            respond(
                session_payload(
                    $_SESSION['last_status'],
                    [
                        'ok' => false,
                        'bmtd' => $bmResult,
                    ]
                ),
                500
            );
        }

        /*
         * Keep the established AllTune2 runtime/session vocabulary so
         * status.php and the dashboard know BM owns the digital session.
         */
        $_SESSION['selected_mode'] = 'BM';
        $_SESSION['last_mode'] = 'BM';

        $_SESSION['dmr_ready'] = true;
        $_SESSION['dmr_network'] = 'BM';
        $_SESSION['dmr_active_network'] = 'BM';
        $_SESSION['dmr_active_target'] = $connectTarget;

        set_managed_dvswitch_state(
            'BM',
            $connectTarget
        );

        if ($hasRealMyNode && $hasRealDvSwitchNode) {
            enforce_dvswitch_link_mode($myNode, $dvSwitchNode, $autoloadDvSwitchMode);
        }

        $_SESSION['last_status'] =
            'CONNECTED: TG ' . $connectTarget . ' (BM)';

        respond(
            session_payload(
                $_SESSION['last_status'],
                [
                    'ok' => true,
                    'bmtd' => $bmResult,
                ]
            )
        );
    }

    /* BrandMeister is handled exclusively by the native BMTD branch above. */

    if ($mode === 'TGIF') {
        if (!$hasRealMyNode || !$hasRealDvSwitchNode) {
            $_SESSION['last_status'] = 'ERROR: TGIF NOT CONFIGURED';
            respond(session_payload($_SESSION['last_status']), 500);
        }

        $connectTarget = $digitsOnlyTarget;

        if ($connectTarget === '') {
            $_SESSION['last_status'] = 'ERROR: INVALID TG';
            respond(session_payload($_SESSION['last_status']), 422);
        }

        if (!$hasRealTgifPassword) {
            $_SESSION['last_status'] = 'ERROR: TGIF NOT CONFIGURED';
            respond(session_payload($_SESSION['last_status']), 500);
        }

        prepare_legacy_source_for_native('TGIF', $running[0] ?? '', $myNode, $dvSwitchNode);
        $tgifWasActive = tgifd_is_active();
        $handoffResult = null;

        if (bm_receive_is_active()) {
            $handoffResult = try_bm_tgif_handoff('BM', $connectTarget);
            if ($handoffResult === null) {
                bm_receive_stop();
                pause_seconds(0.5);
            }

            clear_runtime_targets();
            $tgifWasActive = false;
        } else {
            $currentNetwork = normalize_mode((string) ($_SESSION['dmr_network'] ?? ''));
            $currentLastMode = normalize_mode((string) ($_SESSION['last_mode'] ?? ''));

            if (in_array($currentLastMode, ['YSF', 'DSTAR', 'P25', 'NXDN'], true)) {
                $cleanupOutput = cleanup_previous_managed_gateway_link($currentLastMode);
                if ($cleanupOutput !== '') {
                    pause_seconds(0.3);
                }
                clear_runtime_targets();
                $tgifWasActive = false;
            } elseif ($currentNetwork === 'BM') {
                disconnect_dvswitch_runtime($myNode, $dvSwitchNode);
                clear_runtime_targets();
                $tgifWasActive = false;
            }
        }

        $tgifResult = $handoffResult ?? ($tgifWasActive
            ? tgifd_tune($connectTarget)
            : tgifd_start($connectTarget));

        if (($tgifResult['ok'] ?? null) !== true || ($tgifResult['active'] ?? null) !== true ||
            ($tgifResult['tgif_running'] ?? null) !== true || ($tgifResult['recovery_pending'] ?? null) !== false ||
            ($tgifResult['target'] ?? null) !== $connectTarget) {
            $_SESSION['last_status'] = 'ERROR: TGIFD FAILED';
            respond(session_payload($_SESSION['last_status'], ['tgifd' => $tgifResult]), 503);
        }

        enforce_dvswitch_link_mode($myNode, $dvSwitchNode, $autoloadDvSwitchMode);

        $_SESSION['last_mode'] = 'TGIF';
        $_SESSION['last_target'] = $connectTarget;
        $_SESSION['pending_target'] = $connectTarget;
        set_managed_dvswitch_state('TGIF', $connectTarget);
        $_SESSION['pending_tg'] = $connectTarget;
        $_SESSION['dmr_network'] = 'TGIF';
        $_SESSION['dmr_ready'] = true;
        $_SESSION['dmr_active_network'] = 'TGIF';
        $_SESSION['dmr_active_target'] = $connectTarget;
        $_SESSION['private_node_grace_until'] = microtime(true) + 5.0;
        $_SESSION['last_status'] = 'CONNECTED: TG ' . $connectTarget . ' (TGIF)';

        respond(session_payload($_SESSION['last_status'], ['tgifd' => $tgifResult]));
    }

    $_SESSION['last_status'] = 'ERROR: INVALID MODE';
    respond(session_payload($_SESSION['last_status']), 422);
}

if (!$hasRealMyNode) {
    $_SESSION['last_status'] = 'ERROR: MYNODE NOT CONFIGURED';
    respond(session_payload($_SESSION['last_status']), 500);
}

respond(session_payload('ERROR: INVALID ACTION', ['ok' => false]), 400);
