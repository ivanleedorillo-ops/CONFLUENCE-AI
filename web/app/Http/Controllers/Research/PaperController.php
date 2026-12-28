<?php

namespace App\Http\Controllers\Research;

use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use PDO;

final class PaperController
{
    private function trainingStudy(string $root, string $id): ?array
    {
        if (!preg_match('/^[a-f0-9]{64}$/D', $id)) {
            return null;
        }
        $path = $root.'/experiments/training_plans/'.$id;
        if (!is_file($path.'.json') || hash_file('sha256', $path.'.json') !== $id) {
            return null;
        }
        $plan = json_decode(file_get_contents($path.'.json'), true, 32, JSON_THROW_ON_ERROR);
        if ($plan['scope'] !== 'training_only' || $plan['validation_runs'] || $plan['holdout_runs']) {
            return null;
        }
        $study = ['id' => $id, 'planned' => count($plan['grid']), 'limit' => $plan['max_evaluations'],
            'clock' => $plan['source']['source_clock'], 'rows' => [], 'status' => 'awaiting_approval'];
        if (!is_file($path.'/started')) {
            return $study;
        }
        if (!is_file($path.'/completion.json')) {
            $study['status'] = 'started';
            $study['completed'] = count(glob($path.'/evaluations/candidate-*.json') ?: []);
            $study['failed'] = count(glob($path.'/evaluations/failed-*.json') ?: []);
            return $study;
        }
        $proof = json_decode(file_get_contents($path.'/completion.json'), true, 32, JSON_THROW_ON_ERROR);
        $body = file_get_contents($path.'/outcome.json');
        if ($proof['plan'] !== $id || $proof['result'] !== hash('sha256', $body)) {
            return null;
        }
        $outcome = json_decode($body, true, 32, JSON_THROW_ON_ERROR);
        if ($outcome['plan'] !== $id || $outcome['scope'] !== 'training_only' ||
            $outcome['validation_evaluated'] || $outcome['holdout_evaluated'] || $outcome['promotion']) {
            return null;
        }
        return array_merge($study, ['status' => 'completed', 'memory' => 'provisional'],
            array_intersect_key($outcome, array_flip(['rows','counts','benchmark','stress_net','outcome','selected'])));
    }

    private function proposals(string $root, ?array $study): array
    {
        $rows = [];
        if (($study['status'] ?? '') !== 'completed') {
            return $rows;
        }
        foreach (glob($root.'/experiments/training_plans/proposals/v173/*.json') ?: [] as $file) {
            $body = file_get_contents($file);
            $id = hash('sha256', $body);
            if (basename($file) !== $id.'.json') {
                continue;
            }
            $plan = json_decode($body, true, 32, JSON_THROW_ON_ERROR);
            if ($plan['version'] !== '1.7.3' || $plan['lineage']['study'] !== $study['id']
                || $plan['scope'] !== 'training_only' || $plan['execution_enabled']
                || $plan['status'] !== 'awaiting_approval' || $plan['promotion'] || $plan['inference']
                || $plan['holdout_runs'] || $plan['validation_runs'] || $plan['evaluations'] !== count($plan['arms'])) {
                continue;
            }
            $rows[] = ['id' => $id, 'experiment' => $plan['experiment'], 'count' => $plan['evaluations'],
                'status' => $plan['status'], 'hypothesis' => $plan['hypothesis']];
        }
        usort($rows, fn ($a, $b) => $a['experiment'] <=> $b['experiment']);
        return $rows;
    }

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
        $root = config('confluence.data_root');
        $file = $root.'/forward/market.json';
        $result = ['market' => is_file($file) ? json_decode(file_get_contents($file), true, 32, JSON_THROW_ON_ERROR) : null,
            'sessions' => [], 'account' => null, 'curve' => [], 'trades' => []];
        $audits = glob($root.'/experiments/training_plans/audit-*.json') ?: [];
        if ($audits) {
            usort($audits, fn ($a, $b) => filemtime($b) <=> filemtime($a));
            $audit = json_decode(file_get_contents($audits[0]), true, 32, JSON_THROW_ON_ERROR);
            $result['treatment'] = array_map(fn ($task) => $task['count'], $audit['treatment']);
            $result['candidate'] = $audit['candidate_status'];
            $result['study'] = $this->trainingStudy($root, $audit['manifest'] ?? '');
        }
        $result['proposals'] = $this->proposals($root, $result['study'] ?? null);
        $result['worker'] = 'unavailable';
        $worker = $root.'/checkpoints/worker_state.json';
        if (is_file($worker)) {
            $result['worker'] = json_decode(file_get_contents($worker), true)['status'] ?? 'unavailable';
        }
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
                if (($result['account']['source'] ?? '') === 'mt5-observation') {
                    $last = $db->prepare("SELECT receipt FROM events WHERE session=?
                        AND json_type(receipt,'$.quote')='object' ORDER BY revision DESC LIMIT 1");
                    $last->execute([$id]);
                    $receipt = json_decode($last->fetchColumn() ?: 'null', true);
                    $result['last_sample'] = $receipt ? [
                        ...$receipt['quote'], 'received' => $receipt['received'],
                        'age_ms' => $receipt['received'] - $receipt['quote']['ms'],
                        'clock' => $receipt['context']['clock'] ?? null,
                    ] : null;
                }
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
