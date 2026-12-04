<?php
declare(strict_types=1);

require_once dirname(__DIR__) . '/app/Support/StatusHelperCache.php';

use App\Support\StatusHelperCache;

$key = trim((string) ($argv[1] ?? ''));
$scripts = [
    'bm' => 'bmtd/alltune2-bmtd-helper.sh',
    'tgif' => 'tgif/alltune2-tgifd-helper.sh',
    'm17' => 'm17d/alltune2-m17d-helper.sh',
    'ipsc3' => 'ipsc3/alltune2-ipsc3d-helper.sh',
];

if (!isset($scripts[$key])) {
    exit(2);
}

$dir = StatusHelperCache::directory();
if (!is_dir($dir) && !@mkdir($dir, 0775, true) && !is_dir($dir)) {
    exit(3);
}

$lockHandle = @fopen($dir . '/refresh.lock', 'c');
if ($lockHandle === false || !@flock($lockHandle, LOCK_EX | LOCK_NB)) {
    exit(0);
}

try {
    $scriptPath = dirname(__DIR__) . '/' . $scripts[$key];
    $revision = StatusHelperCache::revision($key);
    if (!is_file($scriptPath)) {
        StatusHelperCache::recordFailure($key, 'missing_helper', $revision);
        exit(0);
    }

    $lines = [];
    $code = 0;
    exec('/usr/bin/timeout --kill-after=2s 12s sudo -n '
        . escapeshellarg($scriptPath) . ' status 2>&1', $lines, $code);
    $decoded = json_decode(implode("\n", $lines), true);
    if ($code !== 0) {
        StatusHelperCache::recordFailure($key, in_array($code, [124, 137], true) ? 'timeout' : 'command_failed', $revision);
    } elseif (!is_array($decoded) || ($decoded['ok'] ?? null) !== true
        || ($decoded['action'] ?? null) !== 'status' || !is_bool($decoded['active'] ?? null)) {
        StatusHelperCache::recordFailure($key, 'invalid_status', $revision);
    } else {
        StatusHelperCache::put($key, $decoded, $revision);
    }
} finally {
    @flock($lockHandle, LOCK_UN);
    @fclose($lockHandle);
}
