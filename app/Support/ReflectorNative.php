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

    /** Read-only status, never a substitute for privileged transition inventory. */
    public static function observation(?string $path = null): ?array
    {
        $path ??= '/run/alltune2-'.static::BACKEND.'/'.static::BACKEND.'-status.json';
        clearstatcache(true,$path);
        $meta=@lstat($path);
        if (!is_array($meta) || ($meta['mode'] & 0170000)!==0100000 || $meta['uid']!==0 ||
            ($meta['mode'] & 0022)!==0 || $meta['size']>8192) return null;
        $raw=@file_get_contents($path);
        $v=is_string($raw)?json_decode($raw,true):null;
        if (!is_array($v) || !in_array($v['phase']??null,['idle','starting','active','stopping','recovery'],true) ||
            !is_string($v['message']??null) || !is_string($v['target']??null) ||
            !is_int($v['pid']??null) || !is_bool($v['rx']??null) || !is_bool($v['tx']??null) ||
            (!is_float($v['updated']??null) && !is_int($v['updated']??null)) ||
            $v['updated']>microtime(true)+1 || microtime(true)-$v['updated']>4) return null;
        if ($v['phase']==='active') {
            if ($v['pid']<=0 || static::target($v['target'])!==$v['target']) return null;
            $root=dirname(__DIR__,2); $proc='/proc/'.$v['pid'];
            $argv=explode("\0",(string)@file_get_contents($proc.'/cmdline'));
            if (!in_array($argv[0]??'',[$root.'/'.static::BACKEND.'/bin/'.static::BACKEND.'-arm64',$root.'/'.static::BACKEND.'/bin/'.static::BACKEND.'-amd64'],true) ||
                ($argv[1]??'')!=='--config' || ($argv[2]??'')!==$root.'/run/'.static::BACKEND.'-effective.ini') return null;
            $record=@parse_ini_file($root.'/run/alltune2-'.static::BACKEND.'.state',false,INI_SCANNER_RAW);
            $stat=(string)@file_get_contents($proc.'/stat'); $end=strrpos($stat,')');
            $fields=$end===false?[]:preg_split('/\s+/',trim(substr($stat,$end+1)));
            if (!is_array($record) || ($record['format']??'')!=='alltune2-observation-v1' || ($record['active']??'')!=='true' ||
                ($record['pid']??'')!==(string)$v['pid'] || ($record['target']??'')!==$v['target'] ||
                ($record['start_ticks']??'')!==($fields[19]??null) || in_array($fields[0]??'',['','Z','X','x'],true)) return null;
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
