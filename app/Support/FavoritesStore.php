<?php
declare(strict_types=1);

namespace App\Support;

/** One pipe-delimited store; positional IDs are scoped to a file revision. */
final class FavoritesStore
{
    public const SERVERS = ['us', 'vk', 'freedmr_uk', 'uk', 'nz'];

    public function __construct(private readonly string $path) {}

    public static function mode(string $mode): string
    {
        return match (strtoupper(trim($mode))) {
            'ALLSTAR', 'ALLSTAR LINK', 'ALLSTARLINK', 'ASL' => 'ASL',
            'ECHO', 'ECHO LINK', 'ECHOLINK', 'EL', 'E/L' => 'ECHO',
            'D-STAR', 'D STAR', 'DSTAR' => 'DSTAR',
            'P-25', 'P 25', 'P25' => 'P25',
            'N-XDN', 'N XDN', 'NXDN' => 'NXDN',
            'BM', 'TGIF', 'YSF', 'M17', 'IPSC3' => strtoupper(trim($mode)),
            default => 'BM',
        };
    }

    private static function clean(string $value, ?int $limit): string
    {
        $value = trim(preg_replace('/\s+/', ' ', str_replace('|', ' ', $value)) ?? '');
        if ($limit === null) return $value;
        return function_exists('mb_substr') ? mb_substr($value, 0, $limit) : substr($value, 0, $limit);
    }

    public static function input(array $input, bool $defaultName = false): array
    {
        foreach (['target','name','description','mode','ipsc3_slot','ipsc3_server'] as $field) {
            if (isset($input[$field]) && !is_scalar($input[$field])) {
                throw new \InvalidArgumentException('Invalid favorite field.', 400);
            }
        }
        $mode = self::mode((string) ($input['mode'] ?? 'BM'));
        $slot = $mode === 'IPSC3' ? trim((string) ($input['ipsc3_slot'] ?? '1')) : '';
        $server = $mode === 'IPSC3' ? strtolower(trim((string) ($input['ipsc3_server'] ?? 'us'))) : '';
        if ($mode === 'IPSC3' && !in_array($server, self::SERVERS, true)) {
            throw new \InvalidArgumentException('Invalid IPSC3 server.', 422);
        }
        if ($mode === 'IPSC3' && !in_array($slot, ['1', '2'], true)) {
            throw new \InvalidArgumentException('IPSC3 timeslot must be 1 or 2.', 400);
        }
        $target = self::clean((string) ($input['target'] ?? ''), $defaultName ? 96 : null);
        if ($target === '') {
            throw new \InvalidArgumentException('Target is required.', 400);
        }
        $name = self::clean((string) ($input['name'] ?? ''), $defaultName ? 96 : null);
        return ['target' => $target, 'name' => $defaultName && $name === '' ? $target : $name,
            'description' => self::clean((string) ($input['description'] ?? ''), $defaultName ? 180 : null),
            'mode' => $mode, 'ipsc3_slot' => $slot, 'ipsc3_server' => $server];
    }

    private function snapshot(): array
    {
        // Atomic rename by writers means readers observe a complete old or new file.
        clearstatcache(true, $this->path);
        $content = is_file($this->path) ? @file_get_contents($this->path) : '';
        if ($content === false || (file_exists($this->path) && !is_file($this->path))) {
            throw new \RuntimeException('Unable to read favorites.txt.');
        }
        $revision = hash('sha256', $content);
        $lines = array_values(array_filter(explode("\n", $content), static fn(string $line): bool => rtrim($line, "\r") !== ''));
        $rows = [];
        foreach ($lines as $index => $line) {
            $parts = explode('|', rtrim($line, "\r"));
            $target = trim($parts[0] ?? '');
            if ($target === '') continue;
            $mode = self::mode($parts[3] ?? 'BM');
            $rows[] = ['id' => (string) $index, 'target' => $target,
                'name' => trim($parts[1] ?? ''), 'description' => trim($parts[2] ?? ''), 'mode' => $mode,
                'ipsc3_slot' => $mode === 'IPSC3' ? (in_array($parts[4] ?? '', ['1','2'], true) ? $parts[4] : '1') : '',
                'ipsc3_server' => $mode === 'IPSC3' ? (in_array($parts[5] ?? '', self::SERVERS, true) ? $parts[5] : 'us') : '',
                'revision' => $revision];
        }
        return ['revision' => $revision, 'favorites' => $rows];
    }

    public function read(): array { return $this->snapshot()['favorites']; }

    private function write(array $rows): void
    {
        $lines = [];
        foreach ($rows as $row) {
            $lines[] = implode('|', array_map(static fn(string $key): string => (string) $row[$key],
                ['target','name','description','mode','ipsc3_slot','ipsc3_server']));
        }
        $content = $lines ? implode(PHP_EOL, $lines) . PHP_EOL : '';
        $dir = dirname($this->path);
        $temp = @tempnam($dir, '.favorites-');
        if ($temp === false) throw new \RuntimeException('Unable to save favorites.txt.');
        try {
            $permissions = is_file($this->path) ? @fileperms($this->path) : 0664;
            if ($permissions === false) throw new \RuntimeException('Unable to read favorites.txt permissions.');
            $mode = $permissions & 0777;
            if (dirname($temp) !== $dir || @file_put_contents($temp, $content) !== strlen($content)
                || !@chmod($temp, $mode) || !@rename($temp, $this->path)) {
                throw new \RuntimeException('Unable to save favorites.txt.');
            }
        } finally {
            if (is_file($temp)) @unlink($temp);
        }
    }

    private function mutate(callable $change, ?string $revision): array
    {
        // Lock a stable separate inode, not the data file that is replaced.
        $lock = @fopen($this->path . '.lock', 'c');
        if ($lock === false) throw new \RuntimeException('Unable to lock favorites.txt.');
        try {
            if (!flock($lock, LOCK_EX)) throw new \RuntimeException('Unable to lock favorites.txt.');
            $snapshot = $this->snapshot();
            if ($revision !== null && !hash_equals($snapshot['revision'], $revision)) {
                throw new \RuntimeException('Favorites changed. Refresh and try again.', 409);
            }
            [$rows, $index, $updated] = $change($snapshot['favorites']);
            $this->write($rows);
            $rows = $this->read();
            return ['favorites' => $rows, 'favorite' => $index === null ? null : $rows[$index], 'updated' => $updated];
        } finally {
            flock($lock, LOCK_UN);
            fclose($lock);
        }
    }

    public function save(array $row, string $editId, string $revision, bool $upsert): array
    {
        return $this->mutate(static function (array $rows) use ($row, $editId, $upsert): array {
            foreach ($rows as $index => $existing) {
                if ($editId !== '' ? $existing['id'] === $editId : ($upsert
                    && $existing['target'] === $row['target'] && $existing['mode'] === $row['mode']
                    && $existing['ipsc3_slot'] === $row['ipsc3_slot'] && $existing['ipsc3_server'] === $row['ipsc3_server'])) {
                    $rows[$index] = $row;
                    return [$rows, $index, true];
                }
            }
            if ($editId !== '') throw new \RuntimeException('Selected favorite no longer exists. Refresh and try again.', 409);
            $rows[] = $row;
            return [$rows, count($rows)-1, false];
        }, $editId !== '' ? $revision : null);
    }

    public function remove(array $ids, string $revision): array
    {
        return $this->mutate(static function (array $rows) use ($ids): array {
            $remaining = array_values(array_filter($rows, static fn(array $row): bool => !in_array($row['id'], $ids, true)));
            if (count($remaining) === count($rows)) throw new \RuntimeException('Selected favorite no longer exists. Refresh and try again.', 409);
            return [$remaining, null, true];
        }, $revision);
    }
}
