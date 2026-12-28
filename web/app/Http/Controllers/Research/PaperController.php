<?php

namespace App\Http\Controllers\Research;

use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use PDO;

final class PaperController
{
    private function database(): ?PDO
    {
        $path = config('confluence.data_root').'/forward/paper.sqlite';
        if (! is_file($path)) {
            return null;
        }
        return new PDO('sqlite:'.$path, null, null, [PDO::ATTR_TIMEOUT => 1]);
    }

    public function status(Request $request): JsonResponse
    {
        $file = config('confluence.data_root').'/forward/market.json';
        $result = ['market' => is_file($file) ? json_decode(file_get_contents($file), true, 32, JSON_THROW_ON_ERROR) : null,
            'sessions' => [], 'account' => null, 'curve' => [], 'trades' => []];
        $db = $this->database();
        if ($db) {
            $db->exec('PRAGMA query_only=ON');
            $db->beginTransaction();
            $result['sessions'] = $db->query("SELECT id, json_extract(state,'$.policy.version') AS version,
                json_extract(state,'$.source') AS source FROM sessions ORDER BY rowid DESC LIMIT 50")->fetchAll(PDO::FETCH_ASSOC);
            $id = $request->query('id') ?: ($result['sessions'][0]['id'] ?? null);
            if ($id) {
                $state = $db->prepare('SELECT state FROM sessions WHERE id=?');
                $state->execute([$id]);
                $raw = $state->fetchColumn();
                abort_unless($raw, 404);
                $result['account'] = json_decode($raw, true, 32, JSON_THROW_ON_ERROR);
                $trades = $db->prepare('SELECT body FROM trades WHERE session=? ORDER BY trade DESC LIMIT 100');
                $trades->execute([$id]);
                $result['trades'] = array_map(fn ($row) => json_decode($row, true, 32, JSON_THROW_ON_ERROR), $trades->fetchAll(PDO::FETCH_COLUMN));
                $curve = $db->prepare('SELECT equity,dd FROM events WHERE session=? ORDER BY revision DESC LIMIT 600');
                $curve->execute([$id]);
                $result['curve'] = array_reverse($curve->fetchAll(PDO::FETCH_ASSOC));
            }
            $db->commit();
        }
        return response()->json($result)->header('Cache-Control', 'no-store');
    }

    public function stop(string $id): JsonResponse
    {
        $db = $this->database();
        abort_unless($db, 409);
        $stmt = $db->prepare('INSERT OR IGNORE INTO stops SELECT id FROM sessions WHERE id=?');
        $stmt->execute([$id]);
        $check = $db->prepare('SELECT session FROM stops WHERE session=?');
        $check->execute([$id]);
        abort_unless($check->fetchColumn(), 404);
        return response()->json(['stop_requested' => true]);
    }
}
