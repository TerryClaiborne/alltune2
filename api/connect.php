<?php
declare(strict_types=1);

require_once dirname(__DIR__) . '/app/Support/AppSession.php';
\App\Support\AppSession::start();

require_once dirname(__DIR__) . '/app/Support/Config.php';
require_once dirname(__DIR__) . '/app/Support/AppAuth.php';
require_once dirname(__DIR__) . '/app/Support/ApiAuthGuard.php';
require_once dirname(__DIR__) . '/app/Support/StatusHelperCache.php';

require_once dirname(__DIR__) . '/app/Support/LifecycleAuthority.php';
require_once dirname(__DIR__) . '/app/Support/ReflectorNative.php';

use App\Support\LifecycleAuthority;
use App\Support\DeploymentContext;
use App\Support\P25Native;
use App\Support\NxdnNative;
use App\Support\YsfNative;
use App\Support\DstarNative;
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
    return DeploymentContext::hardwareRoot() . '/bmtd/alltune2-bmtd-helper.sh';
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
    return DeploymentContext::hardwareRoot() . '/tgif/alltune2-tgifd-helper.sh';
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
// helper owns retirement/marker transfer; PHP does not restore a separate audio owner
// or retry a failed transfer. Full stop/start remains a pre-mutation fallback.
function try_ipsc3_dmr_handoff(string $source, string $destination, string $target, string $slot, string $server): ?array
{
    $helpers = [
        'BM' => bm_receive_helper_path(),
        'TGIF' => tgifd_helper_path(),
        'IPSC3' => DeploymentContext::hardwareRoot() . '/ipsc3/alltune2-ipsc3d-helper.sh',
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
        'IPSC3' => DeploymentContext::hardwareRoot() . '/ipsc3/alltune2-ipsc3d-helper.sh',
        'M17' => DeploymentContext::hardwareRoot() . '/m17d/alltune2-m17d-helper.sh',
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
    $script = DeploymentContext::hardwareRoot() . '/m17d/alltune2-m17d-helper.sh';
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
    $script = DeploymentContext::hardwareRoot() . '/ipsc3/alltune2-ipsc3d-helper.sh';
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
    $p25 = P25Native::run('inventory');
    if (!P25Native::validInventory($p25)) {
        respond(['ok'=>false,'status_text'=>'ERROR: P25D OWNERSHIP INVENTORY UNVERIFIED - '.P25Native::failure($p25)],503);
    }
    $observations['P25']=[$p25,'p25d_running'];
    $nxdn = NxdnNative::run('inventory');
    if (!NxdnNative::validInventory($nxdn)) {
        respond(['ok'=>false,'status_text'=>'ERROR: NXDND OWNERSHIP INVENTORY UNVERIFIED - '.NxdnNative::failure($nxdn)],503);
    }
    $observations['NXDN']=[$nxdn,'nxdnd_running'];
    $ysf = YsfNative::run('inventory');
    if (!YsfNative::validInventory($ysf)) {
        respond(['ok'=>false,'status_text'=>'ERROR: YSFD OWNERSHIP INVENTORY UNVERIFIED - '.YsfNative::failure($ysf)],503);
    }
    $observations['YSF']=[$ysf,'ysfd_running'];
    $dstar = DstarNative::run('inventory');
    if (!DstarNative::validInventory($dstar)) {
        respond(['ok'=>false,'status_text'=>'ERROR: DSTARD OWNERSHIP INVENTORY UNVERIFIED - '.DstarNative::failure($dstar)],503);
    }
    $observations['DSTAR']=[$dstar,'dstard_running'];
    return $observations;
}

function p25d_stop_verified(): array
{
    $result = P25Native::run('stop');
    if (($result['ok'] ?? null) !== true) {
        respond(session_payload('ERROR: P25D STOP FAILED - ' . P25Native::failure($result), ['ok'=>false, 'p25d'=>$result]),503);
    }
    $verify = P25Native::run('inventory');
    if (!P25Native::validInventory($verify) || $verify['active'] || $verify['p25d_running'] || $verify['recovery_pending']) {
        respond(session_payload('ERROR: P25D RECOVERY UNVERIFIED; DESTINATION NOT STARTED', ['ok'=>false,'p25d'=>$verify]),503);
    }
    return $result;
}

function p25d_overlay_owner(array $state): void
{
    if ($state['active']) {
        set_managed_dvswitch_state('P25',$state['target']);
        $_SESSION['dvswitch_autoloaded'] = true;
        if (!in_array($_SESSION['last_mode'] ?? '', ['ASL','ECHO'],true)) {
            $_SESSION['last_mode']='P25'; $_SESSION['last_target']=$state['target'];
            $_SESSION['last_status']='CONNECTED: P25 TARGET '.$state['target'];
        }
    }
}

function nxdnd_stop_verified(): array
{
    $result = NxdnNative::run('stop');
    if (($result['ok'] ?? null) !== true) {
        respond(session_payload('ERROR: NXDND STOP FAILED - ' . NxdnNative::failure($result), ['ok'=>false, 'nxdnd'=>$result]),503);
    }
    $verify = NxdnNative::run('inventory');
    if (!NxdnNative::validInventory($verify) || $verify['active'] || $verify['nxdnd_running'] || $verify['recovery_pending']) {
        respond(session_payload('ERROR: NXDND RECOVERY UNVERIFIED; DESTINATION NOT STARTED', ['ok'=>false,'nxdnd'=>$verify]),503);
    }
    return $result;
}

function nxdnd_overlay_owner(array $state): void
{
    if ($state['active']) {
        set_managed_dvswitch_state('NXDN',$state['target']);
        $_SESSION['dvswitch_autoloaded'] = true;
        if (!in_array($_SESSION['last_mode'] ?? '', ['ASL','ECHO'],true)) {
            $_SESSION['last_mode']='NXDN'; $_SESSION['last_target']=$state['target'];
            $_SESSION['last_status']='CONNECTED: NXDN TARGET '.$state['target'];
        }
    }
}

function ysfd_stop_verified(): array
{
    $result = YsfNative::run('stop');
    if (($result['ok'] ?? null) !== true) {
        respond(session_payload('ERROR: YSFD STOP FAILED - ' . YsfNative::failure($result), ['ok'=>false, 'ysfd'=>$result]),503);
    }
    $verify = YsfNative::run('inventory');
    if (!YsfNative::validInventory($verify) || $verify['active'] || $verify['ysfd_running'] || $verify['recovery_pending']) {
        respond(session_payload('ERROR: YSFD RECOVERY UNVERIFIED; DESTINATION NOT STARTED', ['ok'=>false,'ysfd'=>$verify]),503);
    }
    return $result;
}

function ysfd_overlay_owner(array $state): void
{
    if ($state['active']) {
        set_managed_dvswitch_state('YSF',$state['target']);
        $_SESSION['dvswitch_autoloaded'] = true;
        if (!in_array($_SESSION['last_mode'] ?? '', ['ASL','ECHO'],true)) {
            $_SESSION['last_mode']='YSF'; $_SESSION['last_target']=$state['target'];
            $_SESSION['last_status']='CONNECTED: YSF TARGET '.$state['target'];
        }
    }
}

function dstard_stop_verified(): array
{
    $result = DstarNative::run('stop');
    if (($result['ok'] ?? null) !== true) {
        respond(session_payload('ERROR: DSTARD STOP FAILED - ' . DstarNative::failure($result), ['ok'=>false, 'dstard'=>$result]),503);
    }
    $verify = DstarNative::run('inventory');
    if (!DstarNative::validInventory($verify) || $verify['active'] || $verify['dstard_running'] || $verify['recovery_pending']) {
        respond(session_payload('ERROR: DSTARD RECOVERY UNVERIFIED; DESTINATION NOT STARTED', ['ok'=>false,'dstard'=>$verify]),503);
    }
    return $result;
}

function dstard_overlay_owner(array $state): void
{
    if ($state['active']) {
        set_managed_dvswitch_state('DSTAR',$state['target']);
        $_SESSION['dvswitch_autoloaded'] = true;
        if (!in_array($_SESSION['last_mode'] ?? '', ['ASL','ECHO'],true)) {
            $_SESSION['last_mode']='DSTAR'; $_SESSION['last_target']=$state['target'];
            $_SESSION['last_status']='CONNECTED: D-STAR TARGET '.$state['target'];
        }
    }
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


/** Fresh inventory is authoritative, never the previous browser target. */
function retire_native_owner(): bool
{
    $owners = [];
    foreach (collect_native_transition_observations() as $mode => [$observed, $runningKey]) {
        if (($observed['ok'] ?? null) !== true || !is_bool($observed['active'] ?? null) ||
            !is_bool($observed[$runningKey] ?? null) || ($observed['recovery_pending'] ?? null) !== false ||
            ($observed['active'] && !$observed[$runningKey])) {
            respond(session_payload('ERROR: NATIVE AUDIO OWNERSHIP OR RECOVERY UNVERIFIED', ['ok' => false]), 503);
        }
        if ($observed['active'] || $observed[$runningKey]) $owners[] = $mode;
    }
    if (count($owners) > 1) respond(session_payload('ERROR: MULTIPLE NATIVE OWNERS; TRANSITION BLOCKED', ['ok' => false]), 409);
    if (!$owners) return false;
    match ($owners[0]) {
        'BM' => bm_receive_stop(), 'TGIF' => tgifd_stop(), 'IPSC3' => stop_ipsc3_and_verify(),
        'M17' => stop_m17_and_verify_recovery(), 'P25' => p25d_stop_verified(),
        'NXDN' => nxdnd_stop_verified(), 'YSF' => ysfd_stop_verified(), 'DSTAR' => dstard_stop_verified(),
        default => throw new LogicException('Unknown native owner'),
    };
    return true;
}

/** Stop the observed owner before unlinking only the configured private node. */
function disconnect_only_dvswitch_link(string $myNode, string $dvSwitchNode): void
{
    if (!ctype_digit($myNode) || !ctype_digit($dvSwitchNode) || $myNode === $dvSwitchNode) {
        respond(session_payload('ERROR: PRIVATE LINK CONFIGURATION INVALID', ['ok' => false]), 503);
    }
    retire_native_owner();
    disconnect_managed_private_link_verified($myNode, $dvSwitchNode);
    // A successful forward unlink is not proof of the reverse link state.
    foreach ([[$myNode, $dvSwitchNode], [$dvSwitchNode, $myNode]] as [$node, $remote]) {
        if (managed_private_link_presence(shell_run('/usr/bin/timeout 3 sudo /usr/sbin/asterisk -rx ' .
            escapeshellarg("rpt lstats {$node}")), $remote) !== 'absent') {
            respond(session_payload('ERROR: PRIVATE LINK RELEASE UNVERIFIED', ['ok' => false]), 503);
        }
    }
    untrack_allstar_link($dvSwitchNode);
    clear_dvswitch_link_state();
    if (is_managed_dvswitch_session_mode((string) ($_SESSION['last_mode'] ?? ''))) {
        unset($_SESSION['last_mode'], $_SESSION['last_target'], $_SESSION['pending_target']);
    }
}

function disconnect_all_managed_links(string $myNode, string $dvSwitchNode): void
{
    if (ctype_digit($dvSwitchNode) && $dvSwitchNode !== $myNode) {
        disconnect_only_dvswitch_link($myNode, $dvSwitchNode);
    } else {
        retire_native_owner();
    }
    ensure_allstar_tracking_structures();
    foreach (array_reverse($_SESSION['allstar_link_order']) as $trackedNode) {
        $trackedNode = trim((string) $trackedNode);
        if ($trackedNode === '' || $trackedNode === $dvSwitchNode) continue;
        asterisk_ilink_disconnect($myNode, $trackedNode);
        pause_seconds(0.5);
        untrack_allstar_link($trackedNode);
    }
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
        'legacy_recovery_pending' => false, // Compatibility field; unresolved upgrades are blocked before mutation.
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
    if (!LifecycleAuthority::migrationRouteClear()) {
        respond(['ok' => false, 'status_text' => 'ERROR: PRE-UPGRADE ROUTE NOT RETIRED; TRANSITION BLOCKED'], 503);
    }
    unset($_SESSION['legacy_cleanup_pending']);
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
    if (in_array($action,['disconnect_selected','send_dtmf'],true)) {
        $p25Fence=P25Native::run('inventory');
        if (!P25Native::validInventory($p25Fence) || $p25Fence['recovery_pending'])
            respond(['ok'=>false,'status_text'=>'ERROR: P25 AUDIO RECOVERY OR INVENTORY UNVERIFIED; USE DISCONNECT DVSWITCH'],503);
        $nxdnFence=NxdnNative::run('inventory');
        if (!NxdnNative::validInventory($nxdnFence) || $nxdnFence['recovery_pending'])
            respond(['ok'=>false,'status_text'=>'ERROR: NXDN AUDIO RECOVERY OR INVENTORY UNVERIFIED; USE DISCONNECT DVSWITCH'],503);
        $ysfFence=YsfNative::run('inventory');
        if (!YsfNative::validInventory($ysfFence) || $ysfFence['recovery_pending'])
            respond(['ok'=>false,'status_text'=>'ERROR: YSF AUDIO RECOVERY OR INVENTORY UNVERIFIED; USE DISCONNECT DVSWITCH'],503);
        $dstarFence=DstarNative::run('inventory');
        if (!DstarNative::validInventory($dstarFence) || $dstarFence['recovery_pending'])
            respond(['ok'=>false,'status_text'=>'ERROR: DSTAR AUDIO RECOVERY OR INVENTORY UNVERIFIED; USE DISCONNECT DVSWITCH'],503);
    }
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
            'P25' => p25d_stop_verified(),
            'NXDN' => nxdnd_stop_verified(),
            'YSF' => ysfd_stop_verified(),
            'DSTAR' => dstard_stop_verified(),
                default => throw new LogicException('Unknown native recovery owner'),
            };
            clear_runtime_targets();
            $_SESSION['last_status'] = 'DISCONNECTED: ' . $owner . ' RECOVERY VERIFIED';
            respond(session_payload($_SESSION['last_status'], ['recovery_pending' => [], 'lifecycle_generation' => LifecycleAuthority::current()]));
        }
        if ($running === [] && (active_managed_dvswitch_mode() !== '' || !empty($_SESSION['dmr_ready']))) {
            $lastWasManaged = is_managed_dvswitch_session_mode((string) ($_SESSION['last_mode'] ?? ''));
            clear_dvswitch_link_state();
            if ($lastWasManaged) unset($_SESSION['last_mode'], $_SESSION['last_target'], $_SESSION['pending_target'], $_SESSION['last_status']);
        }
        p25d_overlay_owner($observations['P25'][0]);
        nxdnd_overlay_owner($observations['NXDN'][0]);
        ysfd_overlay_owner($observations['YSF'][0]);
        dstard_overlay_owner($observations['DSTAR'][0]);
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
            'P25' => p25d_stop_verified(),
            'NXDN' => nxdnd_stop_verified(),
            'YSF' => ysfd_stop_verified(),
            'DSTAR' => dstard_stop_verified(),
                default => throw new LogicException('Unknown native owner'),
            };
            clear_runtime_targets();
            sync_last_direct_target_from_tracking($private);
            $_SESSION['last_status'] = 'DISCONNECTED: ' . $owner;
            respond(session_payload($_SESSION['last_status'], ['native_stop' => $result]));
        }
        $privatePresence = has_real_config_value($private)
            ? managed_private_link_presence(shell_run('/usr/bin/timeout 3 sudo /usr/sbin/asterisk -rx ' .
                escapeshellarg("rpt lstats {$main}")), $private) : 'absent';
        if ($privatePresence === 'present') {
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
$hasDstarConfigured = $hasRealMyNode && $hasRealDvSwitchNode && $dstarEnabled && is_file(dirname(__DIR__).'/bin/alltune2-reflector-request.py') && is_file(dirname(__DIR__).'/dstard/config/dstard.ini');
$hasP25Configured = $hasRealMyNode && $hasRealDvSwitchNode && $p25Enabled && is_file(dirname(__DIR__).'/bin/alltune2-reflector-request.py') && is_file(dirname(__DIR__).'/p25d/config/p25d.ini');
$hasNxdnConfigured = $hasRealMyNode && $hasRealDvSwitchNode && $nxdnEnabled && is_file(dirname(__DIR__).'/bin/alltune2-reflector-request.py') && is_file(dirname(__DIR__).'/nxdnd/config/nxdnd.ini');
$hasYsfConfigured = $hasRealMyNode && $hasRealDvSwitchNode && is_file(dirname(__DIR__).'/bin/alltune2-reflector-request.py') && is_file(dirname(__DIR__).'/ysfd/config/ysfd.ini');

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
// Preserve the established target syntax and validation.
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
        'M17' => preg_match('/^(M17-M17#|(M17-[A-Z0-9-]+|URF[A-Z0-9]{3}|VEX[A-Z0-9]{2,5}) [A-Z])$/', strtoupper(trim((string) preg_replace('/\s+/', ' ', $rawTarget)))) === 1,
        'YSF' => $hasYsfConfigured && YsfNative::target($rawTarget)!==null,
        'DSTAR' => $hasDstarConfigured && DstarNative::target($rawTarget)!==null,
        'P25' => $hasP25Configured && P25Native::target($rawTarget)!==null,
        'NXDN' => $hasNxdnConfigured && NxdnNative::target($rawTarget)!==null,
        default => false,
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
        $base = DeploymentContext::hardwareRoot();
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

// P25 is a native participant, not an additional public network label.
// The full release request authority remains held across every transition.
if ($action === 'connect' && $mode === 'P25') {
    $target=P25Native::target($rawTarget);
    if ($target===null) respond(session_payload('ERROR: INVALID P25 TALKGROUP',['ok'=>false]),422);
    $preflight=P25Native::run('preflight',$target);
    if (($preflight['ok']??null)!==true || ($preflight['target']??null)!==$target)
        respond(session_payload('ERROR: P25 DESTINATION UNAVAILABLE - '.P25Native::failure($preflight).'; CURRENT AUDIO PATH UNCHANGED',['ok'=>false]),503);
    $source=$running[0]??'';
    $_SESSION['private_node_grace_until']=microtime(true)+30.0;
    if ($source!=='' && $source!=='P25') {
        match($source) {
            'BM'=>bm_receive_stop(), 'TGIF'=>tgifd_stop(), 'IPSC3'=>stop_ipsc3_and_verify(), 'M17'=>stop_m17_and_verify_recovery(), 'NXDN'=>nxdnd_stop_verified(), 'YSF'=>ysfd_stop_verified(), 'DSTAR'=>dstard_stop_verified(),
            default=>throw new LogicException('Unknown native owner'),
        };
        clear_runtime_targets();
    }
    $result=P25Native::run('connect',$target);
    if (($result['ok']??null)!==true)
        respond(session_payload('ERROR: P25D - '.P25Native::failure($result),['ok'=>false,'p25d'=>$result]),503);
    $verify=P25Native::run('inventory');
    if (!P25Native::validInventory($verify) || !$verify['active'] || $verify['target']!==$target)
        respond(session_payload('ERROR: P25D TARGET OR AUDIO READINESS UNVERIFIED',['ok'=>false,'p25d'=>$verify]),503);
    enforce_dvswitch_link_mode($myNode,$dvSwitchNode,$autoloadDvSwitchMode);
    clear_dmr_session_state(); clear_dmr_active_state();
    $_SESSION['selected_mode']='P25'; $_SESSION['last_mode']='P25';
    $_SESSION['last_target']=$target; $_SESSION['pending_target']=$target;
    $_SESSION['dvswitch_autoloaded']=true; $_SESSION['private_node_grace_until']=microtime(true)+10.0;
    set_managed_dvswitch_state('P25',$target);
    $_SESSION['last_status']='CONNECTED: P25 TARGET '.$target;
    respond(session_payload($_SESSION['last_status'],['p25d'=>$verify]));
}

if ($action === 'connect' && $mode === 'NXDN') {
    $target=NxdnNative::target($rawTarget);
    if ($target===null) respond(session_payload('ERROR: INVALID NXDN TALKGROUP',['ok'=>false]),422);
    $preflight=NxdnNative::run('preflight',$target);
    if (($preflight['ok']??null)!==true || ($preflight['target']??null)!==$target)
        respond(session_payload('ERROR: NXDN DESTINATION UNAVAILABLE - '.NxdnNative::failure($preflight).'; CURRENT AUDIO PATH UNCHANGED',['ok'=>false]),503);
    $source=$running[0]??'';
    $_SESSION['private_node_grace_until']=microtime(true)+30.0;
    if ($source!=='' && $source!=='NXDN') {
        match($source) {
            'BM'=>bm_receive_stop(), 'TGIF'=>tgifd_stop(), 'IPSC3'=>stop_ipsc3_and_verify(), 'M17'=>stop_m17_and_verify_recovery(), 'P25'=>p25d_stop_verified(), 'YSF'=>ysfd_stop_verified(), 'DSTAR'=>dstard_stop_verified(),
            default=>throw new LogicException('Unknown native owner'),
        };
        clear_runtime_targets();
    }
    $result=NxdnNative::run('connect',$target);
    if (($result['ok']??null)!==true)
        respond(session_payload('ERROR: NXDND - '.NxdnNative::failure($result),['ok'=>false,'nxdnd'=>$result]),503);
    $verify=NxdnNative::run('inventory');
    if (!NxdnNative::validInventory($verify) || !$verify['active'] || $verify['target']!==$target)
        respond(session_payload('ERROR: NXDND TARGET OR AUDIO READINESS UNVERIFIED',['ok'=>false,'nxdnd'=>$verify]),503);
    enforce_dvswitch_link_mode($myNode,$dvSwitchNode,$autoloadDvSwitchMode);
    clear_dmr_session_state(); clear_dmr_active_state();
    $_SESSION['selected_mode']='NXDN'; $_SESSION['last_mode']='NXDN';
    $_SESSION['last_target']=$target; $_SESSION['pending_target']=$target;
    $_SESSION['dvswitch_autoloaded']=true; $_SESSION['private_node_grace_until']=microtime(true)+10.0;
    set_managed_dvswitch_state('NXDN',$target);
    $_SESSION['last_status']='CONNECTED: NXDN TARGET '.$target;
    respond(session_payload($_SESSION['last_status'],['nxdnd'=>$verify]));
}

if ($action === 'connect' && $mode === 'YSF') {
    $target=YsfNative::target($rawTarget);
    if ($target===null) respond(session_payload('ERROR: INVALID YSF DESTINATION',['ok'=>false]),422);
    $preflight=YsfNative::run('preflight',$target);
    if (($preflight['ok']??null)!==true || ($preflight['target']??null)!==$target)
        respond(session_payload('ERROR: YSF DESTINATION UNAVAILABLE - '.YsfNative::failure($preflight).'; CURRENT AUDIO PATH UNCHANGED',['ok'=>false]),503);
    $source=$running[0]??'';
    $_SESSION['private_node_grace_until']=microtime(true)+30.0;
    if ($source!=='' && $source!=='YSF') {
        match($source) {
            'BM'=>bm_receive_stop(), 'TGIF'=>tgifd_stop(), 'IPSC3'=>stop_ipsc3_and_verify(), 'M17'=>stop_m17_and_verify_recovery(), 'P25'=>p25d_stop_verified(), 'NXDN'=>nxdnd_stop_verified(), 'DSTAR'=>dstard_stop_verified(),
            default=>throw new LogicException('Unknown native owner'),
        };
        clear_runtime_targets();
    }
    $result=YsfNative::run('connect',$target);
    if (($result['ok']??null)!==true)
        respond(session_payload('ERROR: YSFD - '.YsfNative::failure($result),['ok'=>false,'ysfd'=>$result]),503);
    $verify=YsfNative::run('inventory');
    if (!YsfNative::validInventory($verify) || !$verify['active'] || $verify['target']!==$target)
        respond(session_payload('ERROR: YSFD TARGET OR AUDIO READINESS UNVERIFIED',['ok'=>false,'ysfd'=>$verify]),503);
    enforce_dvswitch_link_mode($myNode,$dvSwitchNode,$autoloadDvSwitchMode);
    clear_dmr_session_state(); clear_dmr_active_state();
    $_SESSION['selected_mode']='YSF'; $_SESSION['last_mode']='YSF';
    $_SESSION['last_target']=$target; $_SESSION['pending_target']=$target;
    $_SESSION['dvswitch_autoloaded']=true; $_SESSION['private_node_grace_until']=microtime(true)+10.0;
    set_managed_dvswitch_state('YSF',$target);
    $_SESSION['last_status']='CONNECTED: YSF TARGET '.$target;
    respond(session_payload($_SESSION['last_status'],['ysfd'=>$verify]));
}

if ($action === 'connect' && $mode === 'DSTAR') {
    $target=DstarNative::target($rawTarget);
    if ($target===null) respond(session_payload('ERROR: INVALID DSTAR DESTINATION',['ok'=>false]),422);
    $preflight=DstarNative::run('preflight',$target);
    if (($preflight['ok']??null)!==true || ($preflight['target']??null)!==$target)
        respond(session_payload('ERROR: DSTAR DESTINATION UNAVAILABLE - '.DstarNative::failure($preflight).'; CURRENT AUDIO PATH UNCHANGED',['ok'=>false]),503);
    $source=$running[0]??'';
    $_SESSION['private_node_grace_until']=microtime(true)+30.0;
    if ($source!=='' && $source!=='DSTAR') {
        match($source) {
            'BM'=>bm_receive_stop(), 'TGIF'=>tgifd_stop(), 'IPSC3'=>stop_ipsc3_and_verify(), 'M17'=>stop_m17_and_verify_recovery(), 'P25'=>p25d_stop_verified(), 'NXDN'=>nxdnd_stop_verified(), 'YSF'=>ysfd_stop_verified(),
            default=>throw new LogicException('Unknown native owner'),
        };
        clear_runtime_targets();
    }
    $result=DstarNative::run('connect',$target);
    if (($result['ok']??null)!==true)
        respond(session_payload('ERROR: DSTARD - '.DstarNative::failure($result),['ok'=>false,'dstard'=>$result]),503);
    $verify=DstarNative::run('inventory');
    if (!DstarNative::validInventory($verify) || !$verify['active'] || $verify['target']!==$target)
        respond(session_payload('ERROR: DSTARD TARGET OR AUDIO READINESS UNVERIFIED',['ok'=>false,'dstard'=>$verify]),503);
    enforce_dvswitch_link_mode($myNode,$dvSwitchNode,$autoloadDvSwitchMode);
    clear_dmr_session_state(); clear_dmr_active_state();
    $_SESSION['selected_mode']='DSTAR'; $_SESSION['last_mode']='DSTAR';
    $_SESSION['last_target']=$target; $_SESSION['pending_target']=$target;
    $_SESSION['dvswitch_autoloaded']=true; $_SESSION['private_node_grace_until']=microtime(true)+10.0;
    set_managed_dvswitch_state('DSTAR',$target);
    $_SESSION['last_status']='CONNECTED: D-STAR TARGET '.$target;
    respond(session_payload($_SESSION['last_status'],['dstard'=>$verify]));
}

// P25 retirement uses its verified native recovery before the destination
// starts. Direct ASL/EchoLink coexistence remains governed by existing rules.
if (($running[0]??'')==='P25') {
    if ($action==='connect' && $mode==='M17') {
        $m17Target=strtoupper(trim((string)preg_replace('/\s+/', ' ', $rawTarget)));
        $preflight=json_decode(shell_run('sudo -n '.escapeshellarg(DeploymentContext::hardwareRoot() . '/m17d/alltune2-m17d-helper.sh').' preflight '.escapeshellarg($m17Target)),true);
        if (!is_array($preflight) || ($preflight['ok']??null)!==true || ($preflight['target']??null)!==$m17Target)
            respond(session_payload('ERROR: M17 DESTINATION UNAVAILABLE; CURRENT AUDIO PATH UNCHANGED',['ok'=>false,'m17_preflight'=>$preflight]),503);
    }
    if ($action==='disconnect_dvswitch') {
        $result=p25d_stop_verified(); clear_runtime_targets();
        $_SESSION['last_status']='DISCONNECTED: P25';
        respond(session_payload($_SESSION['last_status'],['p25d'=>$result,'lifecycle_generation'=>LifecycleAuthority::current()]));
    }
    if (in_array($action,['disconnect_all','private_node_lost_cleanup'],true) ||
        ($action==='connect' && in_array($mode,['BM','TGIF','IPSC3','M17','YSF','DSTAR','NXDN'],true))) {
        p25d_stop_verified(); clear_runtime_targets(); $running=[];
    }
}

// NXDN retirement uses its verified native recovery before the destination
// starts. Direct ASL/EchoLink coexistence remains governed by existing rules.
if (($running[0]??'')==='NXDN') {
    if ($action==='connect' && $mode==='M17') {
        $m17Target=strtoupper(trim((string)preg_replace('/\s+/', ' ', $rawTarget)));
        $preflight=json_decode(shell_run('sudo -n '.escapeshellarg(DeploymentContext::hardwareRoot() . '/m17d/alltune2-m17d-helper.sh').' preflight '.escapeshellarg($m17Target)),true);
        if (!is_array($preflight) || ($preflight['ok']??null)!==true || ($preflight['target']??null)!==$m17Target)
            respond(session_payload('ERROR: M17 DESTINATION UNAVAILABLE; CURRENT AUDIO PATH UNCHANGED',['ok'=>false,'m17_preflight'=>$preflight]),503);
    }
    if ($action==='disconnect_dvswitch') {
        $result=nxdnd_stop_verified(); clear_runtime_targets();
        $_SESSION['last_status']='DISCONNECTED: NXDN';
        respond(session_payload($_SESSION['last_status'],['nxdnd'=>$result,'lifecycle_generation'=>LifecycleAuthority::current()]));
    }
    if (in_array($action,['disconnect_all','private_node_lost_cleanup'],true) ||
        ($action==='connect' && in_array($mode,['BM','TGIF','IPSC3','M17','YSF','DSTAR','P25'],true))) {
        nxdnd_stop_verified(); clear_runtime_targets(); $running=[];
    }
}

// YSF retirement uses its verified native recovery before the destination
// starts. Direct ASL/EchoLink coexistence remains governed by existing rules.
if (($running[0]??'')==='YSF') {
    if ($action==='connect' && $mode==='M17') {
        $m17Target=strtoupper(trim((string)preg_replace('/\s+/', ' ', $rawTarget)));
        $preflight=json_decode(shell_run('sudo -n '.escapeshellarg(DeploymentContext::hardwareRoot() . '/m17d/alltune2-m17d-helper.sh').' preflight '.escapeshellarg($m17Target)),true);
        if (!is_array($preflight) || ($preflight['ok']??null)!==true || ($preflight['target']??null)!==$m17Target)
            respond(session_payload('ERROR: M17 DESTINATION UNAVAILABLE; CURRENT AUDIO PATH UNCHANGED',['ok'=>false,'m17_preflight'=>$preflight]),503);
    }
    if ($action==='disconnect_dvswitch') {
        $result=ysfd_stop_verified(); clear_runtime_targets();
        $_SESSION['last_status']='DISCONNECTED: YSF';
        respond(session_payload($_SESSION['last_status'],['ysfd'=>$result,'lifecycle_generation'=>LifecycleAuthority::current()]));
    }
    if (in_array($action,['disconnect_all','private_node_lost_cleanup'],true) ||
        ($action==='connect' && in_array($mode,['BM','TGIF','IPSC3','M17','NXDN','DSTAR','P25'],true))) {
        ysfd_stop_verified(); clear_runtime_targets(); $running=[];
    }
}

// DSTAR retirement uses its verified native recovery before the destination
// starts. Direct ASL/EchoLink coexistence remains governed by existing rules.
if (($running[0]??'')==='DSTAR') {
    if ($action==='connect' && $mode==='M17') {
        $m17Target=strtoupper(trim((string)preg_replace('/\s+/', ' ', $rawTarget)));
        $preflight=json_decode(shell_run('sudo -n '.escapeshellarg(DeploymentContext::hardwareRoot() . '/m17d/alltune2-m17d-helper.sh').' preflight '.escapeshellarg($m17Target)),true);
        if (!is_array($preflight) || ($preflight['ok']??null)!==true || ($preflight['target']??null)!==$m17Target)
            respond(session_payload('ERROR: M17 DESTINATION UNAVAILABLE; CURRENT AUDIO PATH UNCHANGED',['ok'=>false,'m17_preflight'=>$preflight]),503);
    }
    if ($action==='disconnect_dvswitch') {
        $result=dstard_stop_verified(); clear_runtime_targets();
        $_SESSION['last_status']='DISCONNECTED: DSTAR';
        respond(session_payload($_SESSION['last_status'],['dstard'=>$result,'lifecycle_generation'=>LifecycleAuthority::current()]));
    }
    if (in_array($action,['disconnect_all','private_node_lost_cleanup'],true) ||
        ($action==='connect' && in_array($mode,['BM','TGIF','IPSC3','M17','NXDN','YSF','P25'],true))) {
        dstard_stop_verified(); clear_runtime_targets(); $running=[];
    }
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
        DeploymentContext::hardwareRoot() . '/bmtd/alltune2-bmtd-helper.sh';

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
 * already collected under the lifecycle lock. No repeated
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
        'M17' => preg_match('/^(M17-M17#|(M17-[A-Z0-9-]+|URF[A-Z0-9]{3}|VEX[A-Z0-9]{2,5}) [A-Z])$/', $nativeTarget) === 1,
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

/* M17D / IPSC3D use dedicated native audio backends. */
if ($action === 'connect' && $mode === 'M17') {
    if (!(is_file(DeploymentContext::hardwareRoot() . '/m17d/alltune2-m17d-helper.sh') && is_file(DeploymentContext::hardwareRoot() . '/m17d/alltune2-m17d-runner.sh') && (is_file(DeploymentContext::hardwareRoot() . '/m17d/bin/m17d-arm64') || is_file(DeploymentContext::hardwareRoot() . '/m17d/bin/m17amd64')))) {
        respond(session_payload('ERROR: M17D NOT INSTALLED', ['ok' => false]), 503);
    }
    $m17Target = strtoupper(trim((string) preg_replace('/\s+/', ' ', $rawTarget)));
    if (!preg_match('/^(M17-M17#|(M17-[A-Z0-9-]+|URF[A-Z0-9]{3}|VEX[A-Z0-9]{2,5}) [A-Z])$/', $m17Target)) {
        respond(session_payload(
            'ERROR: M17 TARGET MUST BE REFLECTOR MODULE, FOR EXAMPLE M17-432 C, URF921 A, VEX777 A, OR M17-M17# FOR PARROT',
            ['ok' => false]
        ), 422);
    }
    // A network switch to M17 retires the observed native owner and only
    // the configured private-node link, not unrelated ASL/EchoLink callers.
    $previousDigital = $running[0] ?? '';
    $bmWasActive = bm_receive_is_active();
    $tgifWasActive = tgifd_is_active();
    $ipsc3Status = $observations['IPSC3'][0];
    $m17Status = $observations['M17'][0];
    $ipsc3WasRunning = ipsc3d_status_running($ipsc3Status);
    $ipsc3Handoff = $ipsc3WasRunning;
    $m17WasRunning = m17d_status_running($m17Status);
    $m17WasActive = !empty($m17Status['active']);

    if (!$m17WasActive || ($m17Status['target'] ?? null) !== $m17Target) {
        $preflight = json_decode(shell_run('sudo -n ' . escapeshellarg(DeploymentContext::hardwareRoot() . '/m17d/alltune2-m17d-helper.sh') .
            ' preflight ' . escapeshellarg($m17Target)), true);
        if (!is_array($preflight) || ($preflight['ok'] ?? null) !== true || ($preflight['target'] ?? null) !== $m17Target) {
            respond(session_payload('ERROR: M17 DESTINATION UNAVAILABLE; CURRENT AUDIO PATH UNCHANGED',
                ['ok' => false, 'm17_preflight' => $preflight]), 503);
        }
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
        // before the M17 wrapper claims the configured native audio endpoint.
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
        // The M17 stop helper verifies private-node unlink and native audio
        // release before the destination claims the configured endpoint.
        $_SESSION['private_node_grace_until'] = microtime(true) + 30.0;
        $m17Stopped = stop_m17_and_verify_recovery();
        clear_runtime_targets();
        // Native destination uses its own verified readiness path.
        // Continue into the established destination logic.
    } elseif ($action === 'connect') {
        respond(session_payload('ERROR: M17 HANDOFF ACTION UNSUPPORTED', ['ok' => false]), 409);
    }
}

/* IPSC3D owns native audio directly and uses acknowledged backend control. */
if ($action === 'connect' && $mode === 'IPSC3') {
    if (!(is_file(DeploymentContext::hardwareRoot() . '/ipsc3/alltune2-ipsc3d-helper.sh') && (is_file(DeploymentContext::hardwareRoot() . '/ipsc3/bin/ipsc3d-arm64') || is_file(DeploymentContext::hardwareRoot() . '/ipsc3/bin/ipsc3d-amd64')) && is_file(DeploymentContext::hardwareRoot() . '/ipsc3/config/ipsc3d.ini'))) {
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


    $current = $observations['IPSC3'][0];
    $alreadyActive = !empty($current['active']);
    $alreadyRunning = ipsc3d_status_running($current);
    // M17 was already observed and, if necessary, stopped in its guarded
    // branch above under the same lifecycle authority.

    if (!$alreadyRunning) {
        $previousDigital = $running[0] ?? '';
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

        }
    }

    $result = ipsc3d_run($alreadyActive ? 'tune' : 'start', $ipsc3Target, $ipsc3Slot, $ipsc3Server);

    if (empty($result['ok']) || empty($result['active'])) {
        respond(session_payload(
            'ERROR: IPSC3D START FAILED - ' . (substr(preg_replace('/[\x00-\x1f\x7f]/', ' ', (string) ($result['message'] ?? 'No helper detail')) ?? '', 0, 300)),
            ['ok' => false, 'ipsc3d' => $result]
        ), 503);
    }

    $requestedLinkMode = normalize_autoload_dvswitch_mode(
        (string) ($_SESSION['autoload_dvswitch_mode'] ?? 'transceive')
    );

    if ($hasRealMyNode && $hasRealDvSwitchNode) {
        enforce_dvswitch_link_mode($myNode, $dvSwitchNode, $requestedLinkMode);
    }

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

    // Never restart Asterisk to implement Disconnect All: that would also
    // interrupt unrelated AllStar and EchoLink sessions. Use the existing
    // verified native-owner and tracked-link cleanup authority instead.
    if (!$hasRealMyNode) {
        respond(session_payload('ERROR: MYNODE NOT CONFIGURED; DISCONNECT ALL REFUSED', ['ok' => false]), 503);
    }
    disconnect_all_managed_links($myNode, $hasRealDvSwitchNode ? $dvSwitchNode : '');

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
     * BrandMeister is owned exclusively by BMTD. Reflector retirement
     * and M17/IPSC3 handoffs have already been handled above. TGIFD
     * uses the existing acknowledged native DMR transfer path.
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
            DeploymentContext::hardwareRoot() . '/bmtd/alltune2-bmtd-helper.sh';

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
