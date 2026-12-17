<?php
declare(strict_types=1);
namespace App\Support;

/** Shared native reflector request and observation contract. */
abstract class ReflectorNative
{
    protected const BACKEND = "";
    abstract public static function target(string $raw): ?string;

    public static function run(string $action, ?string $target = null): array
    {
        if (!in_array($action, ['inventory','preflight','connect','stop'], true) ||
            (in_array($action, ['preflight','connect'], true) ? ($target === null || static::target($target) !== $target) : $target !== null)) {
            throw new \LogicException('Invalid '.strtoupper(static::BACKEND).' native request');
        }
        $argv = ['/usr/bin/sudo','-n','/usr/bin/python3', '-I', dirname(__DIR__,2).'/bin/alltune2-reflector-request.py',static::BACKEND,$action];
        if ($target !== null) $argv[] = $target;
        return LifecycleAuthority::runWithDescriptor($argv);
    }

    public static function validInventory(array $value): bool
    {
        return ($value['ok'] ?? null) === true && is_bool($value['active'] ?? null) &&
            is_bool($value[static::BACKEND.'_running'] ?? null) && is_bool($value['recovery_pending'] ?? null) &&
            (!$value['active'] || ($value[static::BACKEND.'_running'] && !$value['recovery_pending'] &&
                is_string($value['target'] ?? null) && static::target($value['target']) === $value['target']));
    }

    /** Verify one fresh, privileged, read-only observation for all four modes.
     * The caller must hold the existing exclusive lifecycle lock. No controller
     * heartbeat or daemon is involved. An unavailable snapshot is not idle.
     */
    public static function liveSnapshot(): ?array
    {
        $argv=['/usr/bin/sudo','-n','/usr/bin/python3','-I',
            dirname(__DIR__,2).'/bin/alltune2-reflector-request.py','all','snapshot'];
        $result=LifecycleAuthority::runWithDescriptor($argv);
        return self::validLiveSnapshot($result) ? $result['statuses'] : null;
    }

    public static function validLiveSnapshot(mixed $result): bool
    {
        if (!is_array($result) || ($result['ok'] ?? null)!==true ||
            !isset($result['statuses']) || !is_array($result['statuses']) ||
            count($result['statuses'])!==4) return false;
        $boot=@file_get_contents('/proc/sys/kernel/random/boot_id');
        if (!is_string($boot) || trim($boot)==='' ||
            ($result['boot'] ?? null)!==trim($boot)) return false;
        $classes=['p25'=>P25Native::class,'nxdn'=>NxdnNative::class,
            'ysf'=>YsfNative::class,'dstar'=>DstarNative::class];
        foreach ($classes as $key=>$class) {
            $v=$result['statuses'][$key] ?? null;
            if (!is_array($v) || !in_array(count($v),[9,10],true) ||
                !in_array($v['phase'] ?? null,['idle','active','recovery'],true) ||
                !is_string($v['message'] ?? null) || strlen($v['message'])>500 ||
                !is_string($v['target'] ?? null) || !is_string($v['mode'] ?? null) ||
                !is_int($v['pid'] ?? null) || !is_string($v['start_ticks'] ?? null) ||
                !is_bool($v['rx'] ?? null) || !is_bool($v['tx'] ?? null) ||
                (isset($v['activity_verified']) && !is_bool($v['activity_verified'])) ||
                (($v['rx'] || $v['tx']) && ($v['activity_verified'] ?? false)!==true) ||
                (!is_float($v['updated'] ?? null) && !is_int($v['updated'] ?? null)) ||
                abs(microtime(true)-(float)$v['updated'])>5.0 ||
                strlen($v['mode'])>64 || preg_match('/[\x00-\x1f\x7f]/',$v['mode'])!==0 ||
                preg_match('/[\x00-\x1f\x7f]/',$v['message'])!==0) return false;
            if ($v['phase']==='active') {
                if ($v['pid']<1 || preg_match('/\A[0-9]+\z/',$v['start_ticks'])!==1 ||
                    $v['mode']==='' || $class::target($v['target'])!==$v['target']) return false;
            } elseif ($v['pid']!==0 || $v['start_ticks']!=='' ||
                      $v['target']!=='' || $v['mode']!=='' || $v['rx'] || $v['tx']) return false;
        }
        return true;
    }

    /**
     * Status is a display hint, not transition authority. The request-scoped
     * implementation writes one durable observation at a transition, whereas
     * legacy controllers publish a frequent /run heartbeat. Do not require a
     * heartbeat for the new format; verify boot and process identity instead.
     * This does NOT establish current private audio-route ownership.
     */
    public static function observation(?string $path = null): ?array
    {
        $root = dirname(__DIR__, 2);
        $requestScoped = false;
        if ($path === null) {
            $requestPath = $root.'/run/'.static::BACKEND.'-status.json';
            $requestScoped = is_file($requestPath);
            $path = $requestScoped ? $requestPath : '/run/alltune2-'.static::BACKEND.'/'.static::BACKEND.'-status.json';
        }
        clearstatcache(true, $path);
        $meta = @lstat($path);
        if (!is_array($meta) || ($meta['mode'] & 0170000) !== 0100000 || $meta['uid'] !== 0 ||
            ($meta['mode'] & 0022) !== 0 || $meta['size'] > 8192 || $meta['size'] === 0 ||
            ($meta['nlink'] ?? 0) !== 1) return null;
        $raw = @file_get_contents($path);
        $v = is_string($raw) ? json_decode($raw, true) : null;
        if (!is_array($v) || !in_array($v['phase'] ?? null, ['idle','starting','active','stopping','recovery'], true) ||
            !is_string($v['message'] ?? null) || !is_string($v['target'] ?? null) ||
            !is_int($v['pid'] ?? null) || !is_bool($v['rx'] ?? null) || !is_bool($v['tx'] ?? null) ||
            (!is_float($v['updated'] ?? null) && !is_int($v['updated'] ?? null)) ||
            $v['updated'] > microtime(true) + 1) return null;
        if ($requestScoped) {
            $boot = @file_get_contents('/proc/sys/kernel/random/boot_id');
            if (!is_string($boot) || trim($boot) === '' || ($v['boot'] ?? null) !== trim($boot) ||
                !is_string($v['start_ticks'] ?? null)) return null;
            // No persisted RX/TX keyed state is allowed without a monitoring
            // producer: it would remain true indefinitely after an unkey.
            if ($v['rx'] || $v['tx']) return null;
            if ($v['phase'] !== 'active') {
                // A saved idle/transition cannot prove process absence; never
                // let it become a verified cleanup authorization.
                return null;
            }
        } elseif (microtime(true) - $v['updated'] > 4) return null;
        if ($v['phase'] === 'active') {
            if ($v['pid'] <= 0 || static::target($v['target']) !== $v['target']) return null;
            $proc = '/proc/'.$v['pid'];
            $argv = explode("\0", (string) @file_get_contents($proc.'/cmdline'));
            $expected = [$root.'/'.static::BACKEND.'/bin/'.static::BACKEND.'-arm64',
                         $root.'/'.static::BACKEND.'/bin/'.static::BACKEND.'-amd64'];
            if (!in_array($argv[0] ?? '', $expected, true) ||
                ($argv[1] ?? '') !== '--config' || ($argv[2] ?? '') !== $root.'/run/'.static::BACKEND.'-effective.ini' ||
                !in_array(@readlink($proc.'/exe'), array_map('realpath', $expected), true)) return null;
            $record = @parse_ini_file($root.'/run/alltune2-'.static::BACKEND.'.state', false, INI_SCANNER_RAW);
            $stat = (string) @file_get_contents($proc.'/stat'); $end = strrpos($stat, ')');
            $fields = $end === false ? [] : preg_split('/\s+/', trim(substr($stat, $end+1)));
            if (!is_array($record) || ($record['format'] ?? '') !== 'alltune2-observation-v1' ||
                ($record['active'] ?? '') !== 'true' || ($record['pid'] ?? '') !== (string) $v['pid'] ||
                ($record['target'] ?? '') !== $v['target'] ||
                ($record['start_ticks'] ?? '') !== ($fields[19] ?? null) ||
                in_array($fields[0] ?? '', ['', 'Z', 'X', 'x'], true) ||
                ($requestScoped && $v['start_ticks'] !== ($fields[19] ?? null))) return null;
        }
        return $v;
    }

    public static function failure(array $value): string
    {
        $message = $value['message'] ?? null;
        if (!is_string($message) || trim($message) === '') return strtoupper(static::BACKEND).' controller response unverified';
        return substr(preg_replace('/[\x00-\x1f\x7f]/', ' ', $message) ?? '',0,500);
    }
}

final class P25Native extends ReflectorNative
{
    protected const BACKEND = 'p25d';
    public static function target(string $raw): ?string
    {
        if (preg_match('/\A[0-9]{1,8}\z/', $raw) !== 1 || (int)$raw < 1 || (int)$raw > 16777215) return null;
        return (string)(int)$raw;
    }
}

final class NxdnNative extends ReflectorNative
{
    protected const BACKEND = 'nxdnd';
    public static function target(string $raw): ?string
    {
        if (preg_match('/\A[0-9]{1,8}\z/', $raw) !== 1 || (int)$raw < 1 || (int)$raw > 65535) return null;
        return (string)(int)$raw;
    }
}

final class YsfNative extends ReflectorNative
{
    protected const BACKEND = 'ysfd';
    public static function target(string $raw): ?string
    {
        if (preg_match('~\A[A-Za-z0-9][A-Za-z0-9_. /:-]{0,259}\z~D', $raw) !== 1 || trim($raw)!==$raw) return null;
        return $raw;
    }
}

final class DstarNative extends ReflectorNative
{
    protected const BACKEND = 'dstard';
    public static function target(string $raw): ?string
    {
        $raw = strtoupper(trim($raw));
        if (preg_match('~\A(?:REF|XRF|DCS|XLX)[0-9A-Z]{3} ?[A-Z]L?(?::(?:DPLUS|DEXTRA|DCS))?\z~D', $raw) !== 1 || trim($raw)!==$raw) return null;
        return $raw;
    }
}
