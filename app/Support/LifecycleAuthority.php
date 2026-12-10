<?php
declare(strict_types=1);

namespace App\Support;

require_once __DIR__ . '/DeploymentContext.php';

/** Request-scoped authority for web/API operations that can change node links.
 * Lock order: PHP session, then lifecycle. Status never waits for lifecycle.
 * The generation is an opaque equality token, not a connection-ready flag.
 * The lock inode must not be removed/replaced during normal operation.
 */
final class LifecycleAuthority
{
    private static $handle = null;
    private static ?string $directory = null;

    public static function directory(): string
    {
        return DeploymentContext::hardwareRoot() . '/run';
    }

    private static function open(string $directory)
    {
        return self::openProtected($directory, 'alltune2-native-lifecycle.lock', 'rb', 0644);
    }

    /** The installer pre-creates both inodes. The web user cannot replace them. */
    private static function openProtected(string $directory, string $name, string $mode, int $permissions)
    {
        clearstatcache(true, $directory);
        $d = @lstat($directory);
        if (!is_array($d) || ($d['mode'] & 0170000) !== 0040000 || $d['uid'] !== 0 ||
            ($d['mode'] & 0022) !== 0 || realpath($directory) !== $directory) return false;
        $path = $directory . '/' . $name;
        clearstatcache(true, $path);
        $before = @lstat($path);
        if (!self::protectedFile($before, $permissions)) return false;
        $handle = @fopen($path, $mode);
        if (!is_resource($handle)) return false;
        $after = fstat($handle);
        if (!self::protectedFile($after, $permissions) || $before['dev'] !== $after['dev'] || $before['ino'] !== $after['ino']) {
            fclose($handle); return false;
        }
        return $handle;
    }

    private static function protectedFile(mixed $s, int $permissions): bool
    {
        return is_array($s) && ($s['mode'] & 0170000) === 0100000 && $s['uid'] === 0 &&
            $s['nlink'] === 1 && ($s['mode'] & 07777) === $permissions;
    }

    public static function acquire(float $timeout = 30.0, ?string $directory = null): bool
    {
        if (is_resource(self::$handle)) {
            throw new \LogicException('Nested lifecycle acquisition');
        }
        $directory ??= self::directory();
        $handle = self::open($directory);
        if (!is_resource($handle)) {
            return false;
        }
        $deadline = hrtime(true) + (int) ($timeout * 1e9);
        do {
            if (@flock($handle, LOCK_EX | LOCK_NB)) {
                self::$handle = $handle;
                self::$directory = $directory;
                return true;
            }
            if (hrtime(true) >= $deadline) {
                break;
            }
            usleep(25000);
        } while (true);
        fclose($handle);
        return false;
    }

    public static function release(): void
    {
        if (is_resource(self::$handle)) {
            fclose(self::$handle);
        }
        self::$handle = null;
        self::$directory = null;
    }

    /** Inherit the already-locked open file description on stdin. The
     * privileged transport passes it to the controller with SCM_RIGHTS.
     * Never explicitly unlock a shared description; close our own handle. */
    public static function runWithDescriptor(array $argv): array
    {
        if (!is_resource(self::$handle)) throw new \LogicException('Lifecycle authority required');
        $process = @proc_open($argv, [0 => self::$handle, 1 => ['pipe','w'], 2 => ['pipe','w']], $pipes);
        if (!is_resource($process)) return ['ok'=>false,'message'=>'Native reflector transport unavailable'];
        $raw = stream_get_contents($pipes[1],8193);
        fclose($pipes[1]); fclose($pipes[2]);
        $exit = proc_close($process);
        $result = is_string($raw) && strlen($raw)<=8192 ? json_decode($raw,true) : null;
        if (!is_array($result) || !is_bool($result['ok'] ?? null) || ($exit!==0 && $result['ok']))
            return ['ok'=>false,'message'=>'Native reflector transport returned unverified response'];
        return $result;
    }

    private static function readGeneration(string $directory): ?string
    {
        $handle = self::openProtected($directory, 'alltune2-lifecycle.generation', 'rb', 0660);
        if (!is_resource($handle)) return null;
        try {
            $value = stream_get_contents($handle, 34);
            return is_string($value) && preg_match('/\A[0-9a-f]{32}\n\z/', $value) === 1 ? trim($value) : null;
        } finally { fclose($handle); }
    }

    public static function current(): ?string
    {
        if (!is_resource(self::$handle) || self::$directory === null) {
            throw new \LogicException('Lifecycle authority required');
        }
        return self::readGeneration(self::$directory);
    }

    /** Publish a new generation BEFORE issuing a command. Failure prevents mutation. */
    public static function advance(): bool
    {
        if (!is_resource(self::$handle) || self::$directory === null) {
            throw new \LogicException('Lifecycle authority required');
        }
        // Readers and writers share the lifecycle flock; a partial write is invalid,
        // never an authorization. A later exclusive request can repair it.
        $handle = self::openProtected(self::$directory, 'alltune2-lifecycle.generation', 'r+b', 0660);
        if (!is_resource($handle)) return false;
        $value = bin2hex(random_bytes(16)) . "\n";
        try {
            return ftruncate($handle, 0) && rewind($handle) &&
                fwrite($handle, $value) === strlen($value) && fflush($handle) && fsync($handle);
        } finally { fclose($handle); }
    }

    /** Read only a pre-upgrade route record. No runtime writes to this record. */
    private static function readLegacyRoute(string $directory): ?array
    {
        $path = $directory . '/alltune2-legacy-route.json';
        clearstatcache(true, $path);
        if (!is_dir($directory) || !is_readable($directory) || !is_executable($directory) || is_link($path)) {
            throw new \RuntimeException('Invalid pre-upgrade route record');
        }
        if (!file_exists($path)) return null;
        if (!is_file($path) || filesize($path) > 2048) throw new \RuntimeException('Invalid pre-upgrade route record');
        $raw = @file_get_contents($path);
        $state = is_string($raw) ? json_decode($raw, true) : null;
        if (!self::validLegacyRoute($state)) throw new \RuntimeException('Invalid pre-upgrade route record');
        return $state;
    }

    private static function validLegacyRoute(mixed $state): bool
    {
        if (!is_array($state) || count($state) !== 4 ||
            !in_array($state['phase'] ?? null, ['idle', 'pending', 'active'], true) ||
            !is_string($state['mode'] ?? null) || !is_string($state['target'] ?? null) ||
            strlen($state['target']) > 256 || preg_match('/[\x00-\x1f\x7f]/', $state['target']) !== 0 ||
            (!is_float($state['grace_until'] ?? null) && !is_int($state['grace_until'] ?? null)) ||
            !is_finite((float) $state['grace_until']) || $state['grace_until'] < 0) return false;
        if ($state['phase'] === 'idle') return $state['mode'] === '' && $state['target'] === '' && $state['grace_until'] == 0;
        return in_array($state['mode'], ['YSF', 'DSTAR', 'P25', 'NXDN'], true) &&
            ($state['phase'] === 'pending' || $state['target'] !== '');
    }

    /** Pre-upgrade route state must be retired by verified migration, never by normal requests.
     * Caller must hold the exclusive or shared lifecycle lock.
     */
    public static function migrationRouteClear(?string $observedDirectory = null): bool
    {
        $directory = $observedDirectory ?? self::$directory;
        if ($directory === null || ($observedDirectory === null && !is_resource(self::$handle))) {
            throw new \LogicException('Lifecycle authority required');
        }
        try {
            $route = self::readLegacyRoute($directory);
            return $route === null || $route['phase'] === 'idle';
        } catch (\RuntimeException $e) {
            return false;
        }
    }

    /** Remove only reflector hints; no ownership decision or persistent write. */
    public static function clearReflectorSessionHints(array $session): array
    {
        $modes = ['YSF', 'DSTAR', 'P25', 'NXDN'];
        $oldLast = in_array($session['last_mode'] ?? '', $modes, true);
        $oldManaged = in_array($session['managed_dvswitch_mode'] ?? '', $modes, true);
        $oldPending = isset($session['legacy_cleanup_pending']);
        unset($session['legacy_cleanup_pending']);
        if ($oldLast) unset($session['last_mode'], $session['last_target'], $session['pending_target'], $session['last_status']);
        if ($oldManaged) unset($session['managed_dvswitch_mode'], $session['managed_dvswitch_target']);
        if ($oldLast || $oldManaged || $oldPending) unset($session['dvswitch_autoloaded'], $session['dvswitch_active_mode']);
        return $session;
    }

    /** Observe only a stable, non-transitioning generation. No slow work under a read lock. */
    public static function observe(?string $directory = null): ?string
    {
        return self::withObservation(static fn (?string $generation): ?string => $generation, $directory);
    }

    /** Callback must be short and must not acquire the PHP session or lifecycle lock. */
    public static function withObservation(callable $callback, ?string $directory = null): mixed
    {
        $directory ??= self::directory();
        $handle = self::open($directory);
        if (!is_resource($handle)) {
            return null;
        }
        try {
            if (!@flock($handle, LOCK_SH | LOCK_NB)) {
                return null;
            }
            return $callback(self::readGeneration($directory));
        } finally {
            fclose($handle);
        }
    }

    /** Evaluate cleanup authorization before any helper/teardown call. */
    public static function cleanupDecision(mixed $observed, float $graceUntil, callable $readLink): string
    {
        $current = self::current();
        if (!is_string($observed) || $current === null || !hash_equals($current, $observed)) {
            return 'stale_observation';
        }
        if (microtime(true) < $graceUntil) {
            return 'transition_grace';
        }
        return $readLink() === 'absent' ? 'authorized' : 'link_not_confirmed_absent';
    }
}
