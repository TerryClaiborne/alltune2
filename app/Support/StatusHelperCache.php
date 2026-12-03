<?php
declare(strict_types=1);

namespace App\Support;

final class StatusHelperCache
{
    private const KEYS = ['bm', 'tgif', 'm17', 'ipsc3'];

    public static function directory(): string
    {
        $override = trim((string) getenv('ALLTUNE2_STATUS_CACHE_DIR'));
        return $override !== '' ? $override : dirname(__DIR__, 2) . '/run/status-cache';
    }

    public static function path(string $key): string
    {
        self::assertKey($key);
        return self::directory() . '/' . $key . '.json';
    }

    public static function read(string $key): ?array
    {
        self::assertKey($key);
        $path = self::path($key);
        if (!is_readable($path)) {
            return null;
        }

        $raw = @file_get_contents($path);
        $decoded = is_string($raw) ? json_decode($raw, true) : null;
        if (!is_array($decoded) || !isset($decoded['cached_at'], $decoded['data']) || !is_array($decoded['data'])) {
            return null;
        }

        return $decoded;
    }

    public static function data(string $key, int $maxAgeSeconds = 300): ?array
    {
        $entry = self::read($key);
        if ($entry === null) {
            return null;
        }

        $cachedAt = (int) ($entry['cached_at'] ?? 0);
        if ($cachedAt <= 0 || time() - $cachedAt > max(1, $maxAgeSeconds)) {
            return null;
        }

        return $entry['data'];
    }

    public static function age(string $key): ?int
    {
        $entry = self::read($key);
        if ($entry === null) {
            return null;
        }
        $cachedAt = (int) ($entry['cached_at'] ?? 0);
        return $cachedAt > 0 ? max(0, time() - $cachedAt) : null;
    }

    public static function put(string $key, array $data, ?string $expectedRevision = null): bool
    {
        self::assertKey($key);
        $dir = self::directory();
        if (!is_dir($dir) && !@mkdir($dir, 0775, true) && !is_dir($dir)) {
            return false;
        }

        $lock = @fopen(self::path($key) . '.lock', 'c');
        if ($lock === false) {
            return false;
        }
        try {
            if (!flock($lock, LOCK_EX)) {
                return false;
            }
            // A connect/stop result written while the worker was sampling wins.
            if ($expectedRevision !== null && self::revision($key) !== $expectedRevision) {
                return false;
            }
            $payload = json_encode([
                'cached_at' => time(),
                'revision' => bin2hex(random_bytes(16)),
                'key' => $key,
                'data' => $data,
            ], JSON_UNESCAPED_SLASHES);
            if ($payload === false) {
                return false;
            }
            $path = self::path($key);
            $tmp = $path . '.tmp.' . getmypid() . '.' . bin2hex(random_bytes(3));
            if (@file_put_contents($tmp, $payload . "\n", LOCK_EX) === false) {
                @unlink($tmp);
                return false;
            }
            @chmod($tmp, 0664);
            if (!@rename($tmp, $path)) {
                @unlink($tmp);
                return false;
            }
            return true;
        } finally {
            fclose($lock);
        }
    }

    public static function revision(string $key): string
    {
        $raw = @file_get_contents(self::path($key));
        return is_string($raw) ? hash('sha256', $raw) : '';
    }

    public static function maybeScheduleRefresh(string $preferredKey = ''): void
    {
        $dir = self::directory();
        if (!is_dir($dir) || !is_writable($dir)) {
            return;
        }

        $preferredKey = in_array($preferredKey, self::KEYS, true) ? $preferredKey : '';
        $activeTtl = 15;
        $idleTtl = 60;
        $candidate = '';
        $candidateOverdue = -1;

        foreach (self::KEYS as $key) {
            $age = self::age($key);
            $ttl = $key === $preferredKey ? $activeTtl : $idleTtl;
            $effectiveAge = $age ?? PHP_INT_MAX;
            $overdue = $effectiveAge === PHP_INT_MAX ? PHP_INT_MAX : $effectiveAge - $ttl;
            if ($overdue >= 0 && $overdue > $candidateOverdue) {
                $candidate = $key;
                $candidateOverdue = $overdue;
            }
        }

        if ($candidate === '') {
            return;
        }

        $launchStamp = $dir . '/refresh.launch';
        $launchLock = @fopen($launchStamp, 'c');
        if ($launchLock === false) {
            return;
        }
        try {
            if (!flock($launchLock, LOCK_EX | LOCK_NB)) {
                return;
            }
            clearstatcache(true, $launchStamp);
            $lastLaunch = (int) @filemtime($launchStamp);
            // A new, empty file has a current mtime; defer at most two seconds.
            if ($lastLaunch > 0 && time() - $lastLaunch < 2) {
                return;
            }
            $worker = dirname(__DIR__, 2) . '/bin/alltune2-status-cache-refresh.php';
            if (!is_file($worker) || !@touch($launchStamp)) {
                return;
            }
            $command = '/usr/bin/nohup /usr/bin/nice -n 10 /usr/bin/php '
                . escapeshellarg($worker) . ' ' . escapeshellarg($candidate)
                . ' >/dev/null 2>&1 &';
            @exec($command);
        } finally {
            fclose($launchLock);
        }
    }

    private static function assertKey(string $key): void
    {
        if (!in_array($key, self::KEYS, true)) {
            throw new \InvalidArgumentException('Unknown helper cache key.');
        }
    }
}
