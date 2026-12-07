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

    /** The legacy gateway has one physical route, not one route per browser.
     * Missing is a pre-upgrade state; malformed is never treated as idle.
     */
    public static function readLegacyRoute(string $directory): ?array
    {
        $path = $directory . '/alltune2-legacy-route.json';
        clearstatcache(true, $path);
        if (is_link($path)) throw new \RuntimeException('Invalid legacy route record');
        if (!file_exists($path)) return null;
        if (!is_file($path) || filesize($path) > 2048) throw new \RuntimeException('Invalid legacy route record');
        $raw = @file_get_contents($path);
        $state = is_string($raw) ? json_decode($raw, true) : null;
        if (!self::validLegacyRoute($state)) throw new \RuntimeException('Invalid legacy route record');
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

    public static function legacyRoute(): ?array
    {
        if (!is_resource(self::$handle) || self::$directory === null) throw new \LogicException('Lifecycle authority required');
        return self::readLegacyRoute(self::$directory);
    }

    public static function writeLegacyRoute(string $phase, string $mode = '', string $target = '', float $graceUntil = 0): bool
    {
        if (!is_resource(self::$handle) || self::$directory === null) throw new \LogicException('Lifecycle authority required');
        $state = ['phase' => $phase, 'mode' => $mode, 'target' => $target, 'grace_until' => $graceUntil];
        if (!self::validLegacyRoute($state)) return false;
        // Refuse to overwrite a corrupt record. Require explicit maintenance.
        self::readLegacyRoute(self::$directory);
        $data = json_encode($state, JSON_UNESCAPED_SLASHES);
        if (!is_string($data)) return false;
        $data .= "\n";
        $temporary = @tempnam(self::$directory, '.legacy-route-');
        if ($temporary === false) return false;
        try {
            return dirname($temporary) === self::$directory &&
                @file_put_contents($temporary, $data) === strlen($data) &&
                @chmod($temporary, 0660) &&
                @rename($temporary, self::$directory . '/alltune2-legacy-route.json');
        } finally {
            if (is_file($temporary)) @unlink($temporary);
        }
    }

    /** Overlay shared route identity; keep browser preferences and unrelated direct links. */
    public static function overlayLegacyRoute(array $session, ?array $route): array
    {
        if ($route === null) return $session;
        $legacy = ['YSF', 'DSTAR', 'P25', 'NXDN'];
        $oldLast = in_array($session['last_mode'] ?? '', $legacy, true);
        $oldManaged = in_array($session['managed_dvswitch_mode'] ?? '', $legacy, true);
        $oldPending = isset($session['legacy_cleanup_pending']);
        unset($session['legacy_cleanup_pending']);
        if ($oldLast) unset($session['last_mode'], $session['last_target'], $session['pending_target'], $session['last_status']);
        if ($oldManaged) unset($session['managed_dvswitch_mode'], $session['managed_dvswitch_target']);
        if ($route['phase'] === 'idle') {
            if ($oldLast || $oldManaged || $oldPending) unset($session['dvswitch_autoloaded'], $session['dvswitch_active_mode']);
            return $session;
        }
        // A real native owner is independently observed by the API. These are
        // only stale display/target hints from another browser's past session.
        unset($session['managed_dvswitch_mode'], $session['managed_dvswitch_target'],
            $session['dmr_network'], $session['dmr_ready'], $session['dmr_active_network'],
            $session['dmr_active_target'], $session['pending_tg']);
        if (in_array($session['last_mode'] ?? '', ['BM', 'TGIF', 'IPSC3', 'M17'], true))
            unset($session['last_mode'], $session['last_target'], $session['pending_target']);
        $session['private_node_grace_until'] = max((float) ($session['private_node_grace_until'] ?? 0), (float) $route['grace_until']);
        if ($route['phase'] === 'pending') {
            $session['legacy_cleanup_pending'] = $route['mode'];
            $session['last_status'] = 'ERROR: LEGACY DIGITAL RECOVERY PENDING';
            unset($session['dvswitch_autoloaded'], $session['dvswitch_active_mode']);
        } else {
            $session['managed_dvswitch_mode'] = $route['mode'];
            $session['managed_dvswitch_target'] = $route['target'];
            $session['dvswitch_autoloaded'] = true;
            if (!in_array($session['last_mode'] ?? '', ['ASL', 'ECHO'], true)) {
                $session['last_mode'] = $route['mode'];
                $session['last_target'] = $route['target'];
                $session['pending_target'] = $route['target'];
                $label = $route['mode'] === 'DSTAR' ? 'D-STAR' : $route['mode'];
                $session['last_status'] = 'CONNECTED: ' . $label . ' TARGET ' . $route['target'];
            }
        }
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
