<?php

namespace App\Http\Controllers\Research;

use App\Http\Controllers\Controller;
use App\Jobs\RunBackgroundWorkerTickJob;
use App\Jobs\RunLabExperimentJob;
use App\Models\Experiment;
use App\Models\MarketDataset;
use App\Models\Strategy;
use App\Services\Research\ExperimentService;
use App\Services\Research\PythonEngineBridge;
use App\Services\Research\SafePathValidator;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\RedirectResponse;
use Illuminate\Http\Request;
use Symfony\Component\HttpFoundation\Response;
use Throwable;

class ResearchLabController extends Controller
{
    public function __construct(
        private readonly PythonEngineBridge $engineBridge,
        private readonly ExperimentService $experimentService,
        private readonly SafePathValidator $pathValidator,
    ) {
    }

    /**
     * Dedicated minimal harmless NVIDIA NIM connection test (never runs a research cycle).
     */
    public function testNvidiaConnection(Request $request): JsonResponse
    {
        $validated = $request->validate([
            'model' => ['nullable', 'string', 'max:128'],
            'approve_external' => ['sometimes', 'boolean'],
        ]);

        try {
            $result = $this->engineBridge->testNvidiaConnection(
                model: $validated['model'] ?? null,
                approveExternal: (bool) ($validated['approve_external'] ?? false),
            );

            return response()->json($result);
        } catch (Throwable $e) {
            return response()->json([
                'ok' => false,
                'status' => 'connection_failed',
                'message' => 'Connection check error: '.$e->getMessage(),
                'errors' => [$e->getMessage()],
            ], 500);
        }
    }

    /**
     * Launch a V1.2 multi-agent AI Experimentation Lab run (local deterministic or explicitly approved NVIDIA NIM).
     */
    public function startLabExperiment(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'name' => ['required', 'string', 'max:150'],
            'dataset_uuid' => ['required', 'uuid'],
            'strategy_uuid' => ['required', 'uuid'],
            'provider' => ['required', 'string', 'in:local_deterministic,nvidia_nim'],
            'model' => ['nullable', 'string', 'max:128'],
            'initial_equity' => ['sometimes', 'numeric', 'min:100', 'max:10000000'],
            'fixed_lots' => ['sometimes', 'numeric', 'min:0.01', 'max:10'],
            'random_seed' => ['sometimes', 'integer', 'min:0', 'max:2147483647'],
            'max_rounds' => ['sometimes', 'integer', 'min:1', 'max:3'],
            'max_api_requests' => ['sometimes', 'integer', 'min:1', 'max:20'],
            'token_budget' => ['sometimes', 'integer', 'min:500', 'max:100000'],
            'max_completion_tokens' => ['sometimes', 'integer', 'min:256', 'max:4096'],
            'reasoning_mode' => ['sometimes', 'string', 'in:auto,default,disable_thinking,reasoning_budget'],
            'pin_strategy' => ['sometimes', 'boolean'],
            'pin_params' => ['sometimes', 'boolean'],
            'evaluation_mode' => ['sometimes', 'string', 'in:regression_70_30,research_60_20_20,chronological_pre_exposure_60_20_20'],
            'end_utc' => ['nullable', 'string', 'max:64'],
            'unlock_final_holdout' => ['sometimes', 'boolean'],
            'approve_external' => ['sometimes', 'boolean'],
            'execution_mode' => ['sometimes', 'string', 'in:sync,async'],
        ]);

        $provider = $validated['provider'];
        $approveExternal = (bool) ($validated['approve_external'] ?? false);

        if ($provider === 'nvidia_nim') {
            if (! config('confluence.nvidia_nim.enabled') || empty(config('confluence.nvidia_nim.api_key'))) {
                return back()->with('flash', [
                    'type' => 'error',
                    'message' => 'NVIDIA NIM is disabled or NVIDIA_NIM_API_KEY is missing in .env. Switch to Local Deterministic mode or configure .env first.',
                ]);
            }
            if (! $approveExternal) {
                return back()->with('flash', [
                    'type' => 'warning',
                    'message' => 'External NVIDIA NIM requests require explicit authorization checkbox confirmation before starting.',
                ]);
            }
        }

        $dataset = MarketDataset::query()->where('uuid', $validated['dataset_uuid'])->firstOrFail();
        $strategy = Strategy::query()->where('uuid', $validated['strategy_uuid'])->firstOrFail();

        // Duplicate running guard for same name + dataset + strategy
        $duplicateActive = Experiment::query()
            ->where('market_dataset_id', $dataset->id)
            ->where('strategy_id', $strategy->id)
            ->where('name', $validated['name'])
            ->whereIn('status', [Experiment::STATUS_PENDING, Experiment::STATUS_RUNNING])
            ->exists();

        if ($duplicateActive) {
            return back()->with('flash', [
                'type' => 'warning',
                'message' => "An identical experiment [{$validated['name']}] is already pending or running.",
            ]);
        }

        try {
            $options = [
                'provider' => $provider,
                'model' => $validated['model'] ?? config('confluence.nvidia_nim.model'),
                'initial_equity' => (float) ($validated['initial_equity'] ?? 10000.0),
                'fixed_lots' => (float) ($validated['fixed_lots'] ?? 0.10),
                'max_rounds' => (int) ($validated['max_rounds'] ?? 1),
                'max_api_requests' => (int) ($validated['max_api_requests'] ?? 8),
                'token_budget' => (int) ($validated['token_budget'] ?? 16000),
                'max_completion_tokens' => isset($validated['max_completion_tokens']) ? (int) $validated['max_completion_tokens'] : null,
                'reasoning_mode' => $validated['reasoning_mode'] ?? null,
                'pin_strategy' => (bool) ($validated['pin_strategy'] ?? true),
                'pin_params' => (bool) ($validated['pin_params'] ?? false),
                'evaluation_mode' => $validated['evaluation_mode'] ?? 'regression_70_30',
                'end_utc' => isset($validated['end_utc']) && trim((string) $validated['end_utc']) !== '' ? trim((string) $validated['end_utc']) : null,
                'unlock_final_holdout' => (bool) ($validated['unlock_final_holdout'] ?? false),
                'approve_external' => $approveExternal,
            ];

            $experiment = $this->experimentService->create($strategy, $dataset, [
                'name' => $validated['name'],
                'random_seed' => (int) ($validated['random_seed'] ?? 42),
                'configuration' => [
                    'lab_mode' => true,
                    'ai_provider' => $options['provider'],
                    'ai_model' => $options['model'],
                    'initial_equity' => $options['initial_equity'],
                    'fixed_lots' => $options['fixed_lots'],
                    'max_rounds' => $options['max_rounds'],
                    'max_api_requests' => $options['max_api_requests'],
                    'token_budget' => $options['token_budget'],
                    'pin_strategy' => $options['pin_strategy'],
                    'pin_params' => $options['pin_params'],
                    'evaluation_mode' => $options['evaluation_mode'],
                    'end_utc' => $options['end_utc'],
                ],
            ]);

            if (($validated['execution_mode'] ?? 'sync') === 'async') {
                RunLabExperimentJob::dispatch($experiment->uuid, $options);

                return back()->with('flash', [
                    'type' => 'success',
                    'message' => "Lab experiment [{$experiment->name}] queued asynchronously (UUID {$experiment->uuid}).",
                ]);
            }

            $result = $this->engineBridge->executeLabExperiment($experiment, $options);
            $run = $result['run'];
            $payload = $result['payload'] ?? [];
            $degraded = (bool) ($payload['degraded'] ?? false);
            $degradedReason = $payload['degraded_reason'] ?? null;
            $evidenceContradictions = (int) ($payload['evidence_validation_summary']['total_contradictions'] ?? 0);

            if ($degraded || $evidenceContradictions > 0) {
                return back()->with('flash', [
                    'type' => 'warning',
                    'message' => "5-Agent Lab experiment completed with integrity/degraded warning ({$run->trade_count} trades, net {$run->net_profit} USD): ".($degradedReason ?? 'fallback or analytical contradiction detected.'),
                ]);
            }

            return back()->with('flash', [
                'type' => 'success',
                'message' => "5-Agent Lab experiment completed ({$run->trade_count} trades, net {$run->net_profit} USD, provider={$provider}).",
            ]);
        } catch (Throwable $e) {
            return back()->with('flash', [
                'type' => 'error',
                'message' => 'Experimentation Lab run failed: '.$e->getMessage(),
            ]);
        }
    }

    /**
     * Load the 5-agent execution timeline, evidence, disagreements, and API usage for a lab experiment.
     */
    public function showLabExperiment(Experiment $experiment): JsonResponse
    {
        $experiment->load(['strategy', 'marketDataset', 'backtestRuns']);
        $latestRun = $experiment->backtestRuns->sortByDesc('id')->first();

        $labReport = null;
        $reportCandidate = $experiment->results_path ?? ($latestRun?->metrics['ai_lab']['lab_report_path'] ?? null);
        if (is_string($reportCandidate) && str_ends_with($reportCandidate, '_lab_report.json')) {
            try {
                $safe = $this->pathValidator->assertExistingFileWithinRoot($reportCandidate);
                $decoded = json_decode((string) file_get_contents($safe), true);
                if (is_array($decoded)) {
                    $labReport = $decoded;
                }
            } catch (Throwable) {
                $labReport = null;
            }
        }

        $messages = is_array($labReport['messages'] ?? null) ? $labReport['messages'] : [];
        $fallbackMsgs = count(array_filter(
            $messages,
            fn ($m) => is_array($m) && (($m['used_fallback'] ?? false) === true || ($m['execution_outcome'] ?? '') === 'deterministic_fallback')
        ));
        $noUsableMsgs = count(array_filter(
            $messages,
            fn ($m) => is_array($m) && ($m['execution_outcome'] ?? '') === 'no_usable_output'
        ));
        $degraded = is_array($labReport) && array_key_exists('degraded', $labReport)
            ? (bool) $labReport['degraded']
            : ($fallbackMsgs > 0 || $noUsableMsgs > 0);
        $cycleStatus = is_array($labReport) && isset($labReport['cycle_status'])
            ? (string) $labReport['cycle_status']
            : ($noUsableMsgs > 0 ? 'failed' : ($degraded ? 'completed_degraded' : 'completed'));
        $degradedReason = is_array($labReport) && isset($labReport['degraded_reason'])
            ? $labReport['degraded_reason']
            : ($degraded ? "{$fallbackMsgs}/".count($messages).' agent step(s) fell back to local deterministic.' : null);

        $budgetViolation = is_array($labReport['api_usage'] ?? null)
            ? (bool) ($labReport['api_usage']['budget_violation_detected'] ?? false)
            : false;
        $hardBudgetMaintained = is_array($labReport['api_usage'] ?? null)
            ? (bool) ($labReport['api_usage']['hard_budget_maintained'] ?? (! $budgetViolation))
            : true;
        $evidenceValidationSummary = is_array($labReport['evidence_validation_summary'] ?? null)
            ? $labReport['evidence_validation_summary']
            : ($latestRun?->metrics['ai_lab']['evidence_validation_summary'] ?? null);
        $evidenceContradictionCount = is_array($evidenceValidationSummary)
            ? (int) ($evidenceValidationSummary['total_contradictions'] ?? 0)
            : 0;
        $holdoutExposure = is_array($labReport['holdout_exposure'] ?? null)
            ? $labReport['holdout_exposure']
            : ($latestRun?->metrics['ai_lab']['holdout_exposure'] ?? null);
        $memoryRetrievalAudit = is_array($labReport['memory_retrieval_audit'] ?? null)
            ? $labReport['memory_retrieval_audit']
            : ($latestRun?->metrics['ai_lab']['memory_retrieval_audit'] ?? null);
        $evaluationSeparation = is_array($labReport['evaluation_separation'] ?? null)
            ? $labReport['evaluation_separation']
            : ($latestRun?->metrics['ai_lab']['evaluation_separation'] ?? null);
        $integrityWarnings = is_array($labReport['research_integrity_warnings'] ?? null)
            ? $labReport['research_integrity_warnings']
            : ($latestRun?->metrics['ai_lab']['research_integrity_warnings'] ?? []);
        $parametersPinned = (bool) (
            $labReport['agent_execution_summary']['parameters_pinned']
            ?? $latestRun?->metrics['ai_lab']['parameters_pinned']
            ?? ($experiment->configuration['pin_params'] ?? false)
        );
        $evidenceDigestVersion = $labReport['evidence_digest_version']
            ?? ($latestRun?->metrics['ai_lab']['evidence_digest_version'] ?? null);
        $cycleBudgetPlan = is_array($labReport['cycle_budget_plan'] ?? null)
            ? $labReport['cycle_budget_plan']
            : ($latestRun?->metrics['ai_lab']['cycle_budget_plan'] ?? null);
        $researchCompleteness = $labReport['research_completeness']
            ?? ($latestRun?->metrics['ai_lab']['research_completeness'] ?? null);
        $memoryCompleteness = is_array($labReport['memory_completeness'] ?? null)
            ? $labReport['memory_completeness']
            : ($latestRun?->metrics['ai_lab']['memory_completeness'] ?? null);
        $isDegraded = $degraded || $budgetViolation || $evidenceContradictionCount > 0;

        return response()->json([
            'uuid' => $experiment->uuid,
            'name' => $experiment->name,
            'status' => $experiment->status,
            'cycle_status' => $labReport ? $cycleStatus : null,
            'degraded' => $labReport ? $isDegraded : false,
            'degraded_reason' => $labReport ? $degradedReason : null,
            'budget_violation_detected' => $budgetViolation,
            'hard_budget_maintained' => $hardBudgetMaintained,
            'parameters_pinned' => $parametersPinned,
            'evidence_digest_version' => $evidenceDigestVersion,
            'cycle_budget_plan' => $cycleBudgetPlan,
            'research_completeness' => $researchCompleteness,
            'memory_completeness' => $memoryCompleteness,
            'evidence_validation_summary' => $evidenceValidationSummary,
            'evidence_contradiction_count' => $evidenceContradictionCount,
            'holdout_exposure' => $holdoutExposure,
            'memory_retrieval_audit' => $memoryRetrievalAudit,
            'evaluation_separation' => $evaluationSeparation,
            'research_integrity_warnings' => $integrityWarnings,
            'random_seed' => $experiment->random_seed,
            'configuration' => $experiment->configuration,
            'started_at' => $experiment->started_at?->toIso8601String(),
            'finished_at' => $experiment->finished_at?->toIso8601String(),
            'strategy' => $experiment->strategy ? [
                'name' => $experiment->strategy->name,
                'version' => $experiment->strategy->version,
            ] : null,
            'dataset' => $experiment->marketDataset ? [
                'symbol' => $experiment->marketDataset->symbol,
                'timeframe' => $experiment->marketDataset->timeframe,
                'bar_count' => $experiment->marketDataset->bar_count,
            ] : null,
            'latest_run_uuid' => $latestRun?->uuid,
            'lab_report' => $labReport,
        ]);
    }

    /**
     * Download the structured JSON research report for an experiment.
     */
    public function exportLabReport(Experiment $experiment): Response
    {
        $data = $this->showLabExperiment($experiment)->getData(true);
        $filename = 'confluence_research_report_'.substr($experiment->uuid, 0, 8).'.json';

        return response(json_encode($data, JSON_PRETTY_PRINT | JSON_THROW_ON_ERROR), 200, [
            'Content-Type' => 'application/json',
            'Content-Disposition' => "attachment; filename=\"{$filename}\"",
        ]);
    }

    /**
     * Explicit user control for the bounded, disabled-by-default background research worker.
     */
    public function controlWorker(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'action' => ['required', 'string', 'in:enable,pause,resume,stop,shutdown,emergency_stop,clear_emergency_stop,tick,recover'],
            'execution_mode' => ['sometimes', 'string', 'in:sync,async'],
            'grant_id' => ['nullable', 'string', 'max:64'],
            'max_experiments' => ['sometimes', 'integer', 'min:1', 'max:50'],
            'max_requests' => ['sometimes', 'integer', 'min:1', 'max:20'],
            'daily_budget' => ['sometimes', 'integer', 'min:1', 'max:1000'],
            'daily_job_limit' => ['sometimes', 'integer', 'min:1', 'max:200'],
            'daily_token_limit' => ['sometimes', 'integer', 'min:1000', 'max:500000'],
            'token_budget' => ['sometimes', 'integer', 'min:500', 'max:100000'],
            'schedule_seconds' => ['sometimes', 'integer', 'min:0', 'max:86400'],
            'storage_quota_mb' => ['sometimes', 'integer', 'min:10', 'max:100000'],
            'max_consecutive_failures' => ['sometimes', 'integer', 'min:1', 'max:20'],
            'reason' => ['nullable', 'string', 'max:250'],
        ]);

        try {
            if ($validated['action'] === 'tick') {
                $grantId = isset($validated['grant_id']) && trim((string) $validated['grant_id']) !== ''
                    ? trim((string) $validated['grant_id'])
                    : null;
                if (($validated['execution_mode'] ?? 'sync') === 'async') {
                    RunBackgroundWorkerTickJob::dispatch($grantId);

                    return back()->with('flash', [
                        'type' => 'success',
                        'message' => 'Background worker tick queued asynchronously (tries=1, timeout=780s).',
                    ]);
                }

                $res = $this->engineBridge->workerTick($grantId);
                $msg = ($res['processed'] ?? false)
                    ? "Background worker processed job {$res['job_id']} ({$res['status']})."
                    : 'Worker tick skipped: '.($res['reason'] ?? 'idle');

                return back()->with('flash', ['type' => 'success', 'message' => $msg]);
            }

            if ($validated['action'] === 'recover') {
                $res = $this->engineBridge->workerRecover();
                $rec = $res['recovery'] ?? [];
                $count = (int) ($rec['total_recovered'] ?? 0);

                return back()->with('flash', [
                    'type' => 'success',
                    'message' => "Crash-recovery audit completed ({$count} interrupted/stale job(s) processed).",
                ]);
            }

            $this->engineBridge->workerControl($validated['action'], [
                'max_experiments' => $validated['max_experiments'] ?? null,
                'max_requests' => $validated['max_requests'] ?? null,
                'daily_budget' => $validated['daily_budget'] ?? null,
                'daily_job_limit' => $validated['daily_job_limit'] ?? null,
                'daily_token_limit' => $validated['daily_token_limit'] ?? null,
                'token_budget' => $validated['token_budget'] ?? null,
                'schedule_seconds' => $validated['schedule_seconds'] ?? null,
                'storage_quota_mb' => $validated['storage_quota_mb'] ?? null,
                'max_consecutive_failures' => $validated['max_consecutive_failures'] ?? null,
                'reason' => $validated['reason'] ?? null,
            ]);

            $flashType = $validated['action'] === 'emergency_stop' ? 'warning' : 'success';

            return back()->with('flash', [
                'type' => $flashType,
                'message' => "Background research worker updated: action={$validated['action']}.",
            ]);
        } catch (Throwable $e) {
            return back()->with('flash', [
                'type' => 'error',
                'message' => 'Worker control failed: '.$e->getMessage(),
            ]);
        }
    }

    /**
     * Cancel a queued or non-terminal background research job.
     */
    public function cancelWorkerJob(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'job_id' => ['required', 'string', 'max:64'],
        ]);

        try {
            $this->engineBridge->workerCancel($validated['job_id']);

            return back()->with('flash', [
                'type' => 'success',
                'message' => "Cancelled background job {$validated['job_id']}.",
            ]);
        } catch (Throwable $e) {
            return back()->with('flash', [
                'type' => 'error',
                'message' => 'Unable to cancel job: '.$e->getMessage(),
            ]);
        }
    }

    /**
     * Live read-only JSON status snapshot for the Background Research Control Center.
     */
    public function workerStatusApi(): JsonResponse
    {
        try {
            return response()->json($this->engineBridge->workerStatus());
        } catch (Throwable $e) {
            return response()->json(['ok' => false, 'error' => $e->getMessage()], 500);
        }
    }

    /**
     * Enqueue an approved historical research job into the bounded worker queue.
     */
    public function enqueueWorkerJob(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'dataset_uuid' => ['required', 'uuid'],
            'strategy_name' => ['nullable', 'string', 'in:buy_and_hold,ma_crossover,rsi_signal,breakout'],
            'provider' => ['required', 'string', 'in:local_deterministic,nvidia_nim'],
            'model' => ['nullable', 'string', 'max:128'],
            'random_seed' => ['sometimes', 'integer', 'min:0', 'max:2147483647'],
            'max_rounds' => ['sometimes', 'integer', 'min:1', 'max:3'],
            'evaluation_mode' => ['sometimes', 'string', 'in:regression_70_30,research_60_20_20,chronological_pre_exposure_60_20_20'],
            'end_utc' => ['nullable', 'string', 'max:64'],
            'reconsideration_reason' => ['nullable', 'string', 'max:300'],
        ]);

        if (($validated['evaluation_mode'] ?? 'research_60_20_20') === 'chronological_pre_exposure_60_20_20'
            && empty(trim((string) ($validated['end_utc'] ?? '')))) {
            return back()->with('flash', [
                'type' => 'error',
                'message' => 'Protocol chronological_pre_exposure_60_20_20 requires an explicit exclusive UTC cutoff (end_utc).',
            ]);
        }

        if ($validated['provider'] === 'nvidia_nim') {
            return back()->with('flash', [
                'type' => 'warning',
                'message' => 'External NVIDIA background jobs remain disabled by default and require separate explicit authorization.',
            ]);
        }

        $dataset = MarketDataset::query()->where('uuid', $validated['dataset_uuid'])->firstOrFail();

        try {
            $extraOptions = [];
            if (! empty(trim((string) ($validated['end_utc'] ?? '')))) {
                $extraOptions['end_utc'] = trim((string) $validated['end_utc']);
            }
            $res = $this->engineBridge->workerEnqueue(
                dataset: $dataset,
                strategyOverride: $validated['strategy_name'] ?? null,
                provider: $validated['provider'],
                model: $validated['model'] ?? null,
                seed: (int) ($validated['random_seed'] ?? 42),
                maxRounds: (int) ($validated['max_rounds'] ?? 1),
                evaluationMode: $validated['evaluation_mode'] ?? 'research_60_20_20',
                reconsiderationReason: $validated['reconsideration_reason'] ?? null,
                extraOptions: $extraOptions,
            );

            return back()->with('flash', [
                'type' => 'success',
                'message' => 'Enqueued background research job: '.($res['job']['job_id'] ?? 'queued'),
            ]);
        } catch (Throwable $e) {
            return back()->with('flash', [
                'type' => 'error',
                'message' => 'Unable to enqueue job: '.$e->getMessage(),
            ]);
        }
    }

    /**
     * V1.6 Adaptive Research overview JSON API (strictly read-only; never forwards NVIDIA API key).
     */
    public function adaptiveOverviewApi(): JsonResponse
    {
        try {
            return response()->json($this->engineBridge->adaptiveOverview());
        } catch (Throwable $e) {
            return response()->json([
                'ok' => false,
                'research_only' => true,
                'broker_orders_prohibited' => true,
                'error' => 'Adaptive research overview unavailable: '.$e->getMessage(),
            ], 503);
        }
    }
}
