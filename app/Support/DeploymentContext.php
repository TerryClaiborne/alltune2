<?php
declare(strict_types=1);
namespace App\Support;

/** Canonical application paths and session identity. */
final class DeploymentContext
{
    public static function hardwareRoot(): string { return dirname(__DIR__, 2); }
    public static function mount(): string { return '/alltune2'; }
    public static function sessionName(): string { return 'ALLTUNE2SESSID'; }
    public static function url(string $suffix): string { return self::mount().$suffix; }
}
