#!/usr/bin/env php
<?php
declare(strict_types=1);

// Single auth configuration writer. Public entrypoint is setup_alltune2.sh,
// which holds the maintenance lock. No plaintext in argv or persistent files.
if (PHP_SAPI !== 'cli') { http_response_code(403); exit(1); }
if ($argc === 1) {
    fwrite(STDERR, "Use sudo /var/www/html/alltune2/setup_alltune2.sh --set-admin-password (or --disable-auth).\n");
    exit(1);
}
function authFail(): never {
    fwrite(STDERR, "Authentication configuration update failed; review config.ini and permissions.\n");
    exit(1);
}
$action = $argv[1] ?? '';
if ($argc !== 2 || !in_array($action, ['defaults', 'set', 'disable'], true)
    || !function_exists('posix_geteuid') || posix_geteuid() !== 0) { authFail(); }
$path = dirname(__DIR__) . '/config.ini';
if (!is_file($path) || is_link($path)) { authFail(); }
$original = @file_get_contents($path);
if ($original === false || str_contains($original, "\0")) { authFail(); }
$before = @parse_ini_string($original, false, INI_SCANNER_RAW);
if ($before === false) { authFail(); }
$defaults = ['ALLTUNE2_AUTH_ENABLED' => '0', 'ALLTUNE2_ADMIN_USER' => '"admin"', 'ALLTUNE2_ADMIN_PASSWORD_HASH' => '""'];
$updates = [];
foreach ($defaults as $key => $value) {
    $pattern = '/^[ \t]*' . preg_quote($key, '/') . '[ \t]*=[^\r\n]*/m';
    $count = preg_match_all($pattern, $original);
    if ($count === false || $count > 1 || ($count === 0 && array_key_exists($key, $before))) { authFail(); }
    if ($count === 0) { $updates[$key] = $value; }
}
if ($action === 'set') {
    $password = stream_get_contents(STDIN, 73);
    if ($password === false || $password === '' || strlen($password) > 72 || str_contains($password, "\0")) { authFail(); }
    try { $hash = password_hash($password, PASSWORD_DEFAULT); } catch (Throwable $e) { authFail(); }
    unset($password);
    if (!is_string($hash) || $hash === '') { authFail(); }
    $updates['ALLTUNE2_ADMIN_PASSWORD_HASH'] = '"' . $hash . '"';
    $updates['ALLTUNE2_AUTH_ENABLED'] = '1';
} elseif ($action === 'disable') {
    // Do not reset a customized administrator name or existing hash.
    $updates['ALLTUNE2_AUTH_ENABLED'] = '0';
}
$text = $original;
$newline = str_contains($text, "\r\n") ? "\r\n" : "\n";
foreach ($updates as $key => $value) {
    $pattern = '/^[ \t]*' . preg_quote($key, '/') . '[ \t]*=[^\r\n]*/m';
    $text = preg_replace_callback($pattern, static fn() => $key . '=' . $value, $text, -1, $count);
    if ($text === null) { authFail(); }
    if ($count === 0) { $text .= ($text !== '' && !str_ends_with($text, "\n") ? $newline : '') . $key . '=' . $value . $newline; }
}
$after = @parse_ini_string($text, false, INI_SCANNER_RAW);
if ($after === false) { authFail(); }
$expected = $before;
foreach ($updates as $key => $value) { $expected[$key] = trim($value, '"'); }
ksort($expected); ksort($after);
if ($expected !== $after) { authFail(); }
if ($text === $original) { exit(0); }
// Atomic same-directory replacement, with final private mode before publication.
$dir = dirname($path);
$tmp = @tempnam($dir, '.auth-config-');
if ($tmp === false) { authFail(); }
try {
    if (dirname($tmp) !== $dir || !@chmod($tmp, 0600) || !@chown($tmp, 'root') || !@chgrp($tmp, 'www-data')) { throw new RuntimeException(); }
    $out = @fopen($tmp, 'wb');
    if ($out === false) { throw new RuntimeException(); }
    try {
        if (@fwrite($out, $text) !== strlen($text) || !@fflush($out) || !@fsync($out)) { throw new RuntimeException(); }
    } finally { fclose($out); }
    if (!@chmod($tmp, 0640) || is_link($path) || @file_get_contents($path) !== $original || !@rename($tmp, $path)) { throw new RuntimeException(); }
} catch (Throwable $e) {
    @unlink($tmp);
    authFail();
}
