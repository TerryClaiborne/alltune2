<?php
declare(strict_types=1);

require_once dirname(__DIR__) . '/app/Support/StatusHelperCache.php';

use App\Support\StatusHelperCache;

$key = trim((string) ($argv[1] ?? ''));
$commands = [
    'bm' => 'sudo -n ' . escapeshellarg(dirname(__DIR__) . '/bmtd/alltune2-bmtd-helper.sh') . ' status',
    'tgif' => 'sudo -n ' . escapeshellarg(dirname(__DIR__) . '/tgif/alltune2-tgifd-helper.sh') . ' status',
    'm17' => 'sudo -n ' . escapeshellarg(dirname(__DIR__) . '/m17d/alltune2-m17d-helper.sh') . ' status',
    'ipsc3' => 'sudo -n ' . escapeshellarg(dirname(__DIR__) . '/ipsc3/alltune2-ipsc3d-helper.sh') . ' status',
];

if (!isset($commands[$key])) {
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
    $scriptPath = match ($key) {
        'bm' => dirname(__DIR__) . '/bmtd/alltune2-bmtd-helper.sh',
        'tgif' => dirname(__DIR__) . '/tgif/alltune2-tgifd-helper.sh',
        'm17' => dirname(__DIR__) . '/m17d/alltune2-m17d-helper.sh',
        'ipsc3' => dirname(__DIR__) . '/ipsc3/alltune2-ipsc3d-helper.sh',
    };
    if (!is_file($scriptPath)) {
        exit(0);
    }

    $revision = StatusHelperCache::revision($key);
    $output = shell_exec('/usr/bin/timeout --kill-after=2s 12s ' . $commands[$key] . ' 2>&1');
    $decoded = is_string($output) ? json_decode(trim($output), true) : null;
    if (is_array($decoded)) {
        StatusHelperCache::put($key, $decoded, $revision);
    }
} finally {
    @flock($lockHandle, LOCK_UN);
    @fclose($lockHandle);
}
