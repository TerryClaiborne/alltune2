<?php
declare(strict_types=1);

require_once dirname(__DIR__) . '/app/Support/AppSession.php';
\App\Support\AppSession::start();

require_once dirname(__DIR__) . '/app/Support/Config.php';
require_once dirname(__DIR__) . '/app/Support/AppAuth.php';
require_once dirname(__DIR__) . '/app/Support/ApiAuthGuard.php';

require_once dirname(__DIR__) . '/app/Support/FavoritesStore.php';

header('Content-Type: application/json; charset=UTF-8');
header('Cache-Control: no-store');

$config = new \App\Support\Config(dirname(__DIR__) . '/config.ini');

$dataDir = dirname(__DIR__) . '/data';
$favoritesPath = $dataDir . '/favorites.txt';

function respond_json(array $payload, int $status = 200): void
{
    http_response_code($status);
    echo json_encode($payload, JSON_UNESCAPED_SLASHES);
    exit;
}

$store = new \App\Support\FavoritesStore($favoritesPath);
if ($_SERVER['REQUEST_METHOD'] !== 'GET') {
    \App\Support\ApiAuthGuard::requireLoginIfEnabled($config);
}
try {
    if ($_SERVER['REQUEST_METHOD'] === 'GET') {
        $favorites = $store->read();
        respond_json(['ok' => true, 'favorites' => $favorites, 'favorites_count' => count($favorites)]);
    }
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
        respond_json(['ok' => false, 'message' => 'Unsupported request method.'], 405);
    }
    if (trim((string) ($_POST['action'] ?? 'save')) !== 'save') {
        respond_json(['ok' => false, 'message' => 'Unsupported favorites action.'], 400);
    }
    $result = $store->save(\App\Support\FavoritesStore::input($_POST, true),
        trim((string) ($_POST['edit_id'] ?? '')), (string) ($_POST['revision'] ?? ''), true);
    respond_json(['ok' => true, 'message' => $result['updated'] ? 'Favorite updated.' : 'Favorite saved.',
        'updated' => $result['updated'], 'favorite' => $result['favorite'],
        'favorites' => $result['favorites'], 'favorites_count' => count($result['favorites'])]);
} catch (\InvalidArgumentException | \RuntimeException $error) {
    $status = in_array($error->getCode(), [400, 409, 422], true) ? $error->getCode() : 500;
    respond_json(['ok' => false, 'message' => $error->getMessage()], $status);
}
