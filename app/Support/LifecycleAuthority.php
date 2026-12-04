<?php
declare(strict_types=1);

namespace App\Support;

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
        return dirname(__DIR__, 2) . '/run';
    }

    private static function open(string $directory)
    {
        return @fopen($directory . '/alltune2-native-lifecycle.lock', 'c+');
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

    private static function readGeneration(string $directory): ?string
    {
        $path = $directory . '/alltune2-lifecycle.generation';
        clearstatcache(true, $path);
        if (!file_exists($path)) {
            return 'initial';
        }
        $value = @file_get_contents($path);
        return is_string($value) && preg_match('/\A[0-9a-f]{32}\n\z/', $value) === 1
            ? trim($value) : null;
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
        $path = self::$directory . '/alltune2-lifecycle.generation';
        $value = bin2hex(random_bytes(16)) . "\n";
        $temporary = @tempnam(self::$directory, '.lifecycle-');
        if ($temporary === false) {
            return false;
        }
        try {
            // tempnam can fall back to the system temp directory. Never publish
            // from there: atomic replacement requires the same directory.
            return dirname($temporary) === self::$directory
                && @file_put_contents($temporary, $value) === strlen($value)
                && @chmod($temporary, 0664)
                && @rename($temporary, $path);
        } finally {
            if (is_file($temporary)) {
                @unlink($temporary);
            }
        }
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
