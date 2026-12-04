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
        if (!is_array($decoded) || !isset($decoded['cached_at']) || !array_key_exists('data', $decoded)
            || ($decoded['data'] !== null && !is_array($decoded['data']))) {
            return null;
        }

        return $decoded;
    }

    // One atomic record read supplies both last-known data and its provenance.
    // Display retention is not confirmation of a successful observation.
    public static function observation(string $key, int $maxAgeSeconds = 300): array
    {
        $entry = self::read($key);
        $now = time();
        $at = (int) ($entry['cached_at'] ?? 0);
        $age = $at > 0 && $at <= $now ? $now - $at : null;
        $data = $age !== null && $age <= max(1, $maxAgeSeconds) ? ($entry['data'] ?? null) : null;
        $error = $entry['refresh_error'] ?? null;
        $health = $error !== null ? 'refresh_failed' : (
            $data === null ? ($entry === null || $at === 0 ? 'checking' : 'expired') : (
                ($data['ok'] ?? null) === true && is_bool($data['active'] ?? null)
                    ? 'verified' : 'invalid_status'
            )
        );
        if ($health === 'verified' && $key === 'ipsc3' && ($data['active'] ?? false) === true) {
            if (($data['target_verified'] ?? null) === false) $health = 'target_unverified';
            elseif (($data['target_config_matches'] ?? null) === false) $health = 'target_config_mismatch';
        }
        return [
            'data' => $data,
            'health' => $health,
            'verified' => $health === 'verified',
            'age_seconds' => $age,
            'refresh_error' => $error,
            'observed_active' => $health === 'verified' ? $data['active'] : null,
        ];
    }

    public static function data(string $key, int $maxAgeSeconds = 300): ?array
    {
        return self::observation($key, $maxAgeSeconds)['data'];
    }

    public static function age(string $key): ?int
    {
        $entry = self::read($key);
        if ($entry === null) {
            return null;
        }
        $cachedAt = (int) ($entry['cached_at'] ?? 0);
        return $cachedAt > 0 && $cachedAt <= time() ? time() - $cachedAt : null;
    }

    public static function put(string $key, array $data, ?string $expectedRevision = null): bool
    {
        return self::write($key, $expectedRevision, static fn (?array $old): array => [
            'cached_at' => time(),
            'data' => $data,
        ]);
    }

    // Failed observations are not fresh connection evidence. Keep the last
    // successful data and timestamp, and independently track retry eligibility.
    public static function recordFailure(string $key, string $reason, string $expectedRevision): bool
    {
        if (!in_array($reason, ['missing_helper', 'timeout', 'command_failed', 'invalid_status'], true)) {
            throw new \InvalidArgumentException('Unknown refresh failure reason.');
        }
        return self::write($key, $expectedRevision, static fn (?array $old): array => [
            'cached_at' => (int) ($old['cached_at'] ?? 0),
            'data' => $old['data'] ?? null,
            'last_failed_at' => time(),
            'refresh_error' => $reason,
        ]);
    }

    private static function write(string $key, ?string $expectedRevision, callable $record): bool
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
            $payload = json_encode($record(self::read($key)) + [
                'revision' => bin2hex(random_bytes(16)),
                'key' => $key,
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

    public static function refreshCandidate(string $preferredKey = ''): string
    {
        $preferredKey = in_array($preferredKey, self::KEYS, true) ? $preferredKey : '';
        $activeTtl = 15;
        $idleTtl = 60;
        $candidate = '';
        $candidateOverdue = -1;
        $now = time();

        foreach (self::KEYS as $key) {
            $entry = self::read($key);
            $ttl = $key === $preferredKey ? $activeTtl : $idleTtl;
            $cachedAt = (int) ($entry['cached_at'] ?? 0);
            $failedAt = (int) ($entry['last_failed_at'] ?? 0);
            // Wall-clock changes must not defer refresh indefinitely.
            $last = max($cachedAt <= $now ? $cachedAt : 0, $failedAt <= $now ? $failedAt : 0);
            $overdue = $last > 0 ? $now - $last - $ttl : PHP_INT_MAX;
            if ($overdue >= 0 && $overdue > $candidateOverdue) {
                $candidate = $key;
                $candidateOverdue = $overdue;
            }
        }
        return $candidate;
    }

    public static function maybeScheduleRefresh(string $preferredKey = ''): void
    {
        $dir = self::directory();
        if (!is_dir($dir) || !is_writable($dir)) {
            return;
        }
        if (self::refreshCandidate($preferredKey) === '') {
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
            if ($lastLaunch > 0 && $lastLaunch <= time() && time() - $lastLaunch < 2) {
                return;
            }
            // Do not spawn workers that would immediately exit on the busy lock.
            $workerLock = @fopen($dir . '/refresh.lock', 'c');
            if ($workerLock === false) {
                return;
            }
            $idle = flock($workerLock, LOCK_EX | LOCK_NB);
            fclose($workerLock);
            if (!$idle) {
                return;
            }
            // Recompute under launch serialization, after another request may
            // have published a more recent observation.
            $candidate = self::refreshCandidate($preferredKey);
            if ($candidate === '') {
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
