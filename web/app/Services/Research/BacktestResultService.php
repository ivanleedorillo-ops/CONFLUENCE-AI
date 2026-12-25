<?php

namespace App\Services\Research;

use App\Models\AuditEvent;
use App\Models\BacktestRun;
use App\Models\Experiment;
use DomainException;
use Illuminate\Support\Facades\DB;
use InvalidArgumentException;

class BacktestResultService
{
    public function __construct(
        private readonly SafePathValidator $pathValidator,
        private readonly AuditEventService $audit,
    ) {
    }

    /**
     * Begin a new backtest run for a currently running experiment.
     *
     * @param  array<string, mixed>  $costAssumptions
     */
    public function startRun(
        Experiment $experiment,
        string $engineVersion,
        array $costAssumptions = [],
        ?string $correlationId = null
    ): BacktestRun {
        $engineVersion = trim($engineVersion);
        if ($engineVersion === '' || strlen($engineVersion) > 64) {
            throw new InvalidArgumentException('Backtest engine_version must be between 1 and 64 characters.');
        }

        return DB::transaction(function () use ($experiment, $engineVersion, $costAssumptions, $correlationId): BacktestRun {
            $lockedExperiment = Experiment::query()->whereKey($experiment->id)->lockForUpdate()->firstOrFail();

            if ($lockedExperiment->status !== Experiment::STATUS_RUNNING) {
                throw new DomainException(
                    "Cannot start backtest run when experiment [{$lockedExperiment->uuid}] is in status [{$lockedExperiment->status}]."
                );
            }

            $activeRunExists = BacktestRun::query()
                ->where('experiment_id', $lockedExperiment->id)
                ->where('status', BacktestRun::STATUS_RUNNING)
                ->exists();

            if ($activeRunExists) {
                throw new DomainException(
                    "Experiment [{$lockedExperiment->uuid}] already has an active running backtest."
                );
            }

            $run = new BacktestRun();
            $run->experiment_id = $lockedExperiment->id;
            $run->status = BacktestRun::STATUS_RUNNING;
            $run->engine_version = $engineVersion;
            $run->cost_assumptions = $costAssumptions;
            $run->started_at = now();
            $run->save();

            $this->audit->record(
                eventType: AuditEventService::EVENT_BACKTEST_STARTED,
                context: [
                    'experiment_uuid' => $lockedExperiment->uuid,
                    'engine_version' => $engineVersion,
                    'cost_assumptions' => $costAssumptions,
                ],
                subjectType: BacktestRun::class,
                subjectIdentifier: $run->uuid,
                agent: $lockedExperiment->researchAgent,
                correlationId: $correlationId,
            );

            return $run;
        });
    }

    /**
     * Persist verified metrics and artifact references for a completed backtest run.
     * Missing/uncomputable metrics remain null and are never fabricated.
     *
     * @param  array<string, mixed>  $result
     */
    public function recordCompletion(
        BacktestRun $run,
        array $result,
        ?string $correlationId = null
    ): BacktestRun {
        $initialEquity = $this->requireNumericString($result, 'initial_equity', 4, min: 0.0001);
        $finalEquity = $this->requireNumericString($result, 'final_equity', 4, min: 0.0);
        $netProfit = $this->requireNumericString($result, 'net_profit', 4);

        // Verify arithmetic consistency: final_equity - initial_equity == net_profit within 0.01 tolerance.
        $expectedNet = (float) $finalEquity - (float) $initialEquity;
        if (abs($expectedNet - (float) $netProfit) > 0.01) {
            throw new InvalidArgumentException(
                "Backtest net_profit ({$netProfit}) is inconsistent with final_equity ({$finalEquity}) - initial_equity ({$initialEquity})."
            );
        }

        $tradeCount = filter_var($result['trade_count'] ?? null, FILTER_VALIDATE_INT);
        if ($tradeCount === false || $tradeCount < 0) {
            throw new InvalidArgumentException('Backtest trade_count must be a non-negative integer.');
        }

        $maxDrawdownPct = $this->optionalNumericString($result, 'max_drawdown_pct', 4, min: 0.0, max: 100.0);
        $winRatePct = $this->optionalNumericString($result, 'win_rate_pct', 4, min: 0.0, max: 100.0);
        $profitFactor = $this->optionalNumericString($result, 'profit_factor', 6, min: 0.0);

        $tradesPath = null;
        if (isset($result['trades_path']) && trim((string) $result['trades_path']) !== '') {
            $tradesPath = $this->pathValidator->assertSafePathWithinRoot((string) $result['trades_path']);
        }

        $reportPath = null;
        if (isset($result['report_path']) && trim((string) $result['report_path']) !== '') {
            $reportPath = $this->pathValidator->assertSafePathWithinRoot((string) $result['report_path']);
        }

        $costAssumptions = array_key_exists('cost_assumptions', $result) ? $result['cost_assumptions'] : $run->cost_assumptions;
        if ($costAssumptions !== null && ! is_array($costAssumptions)) {
            throw new InvalidArgumentException('Backtest cost_assumptions must be an array or null.');
        }

        $metrics = $result['metrics'] ?? null;
        if ($metrics !== null && ! is_array($metrics)) {
            throw new InvalidArgumentException('Backtest metrics must be an array or null.');
        }

        return DB::transaction(function () use (
            $run,
            $initialEquity,
            $finalEquity,
            $netProfit,
            $tradeCount,
            $maxDrawdownPct,
            $winRatePct,
            $profitFactor,
            $costAssumptions,
            $metrics,
            $tradesPath,
            $reportPath,
            $correlationId
        ): BacktestRun {
            $locked = BacktestRun::query()->whereKey($run->id)->lockForUpdate()->firstOrFail();

            if ($locked->status !== BacktestRun::STATUS_RUNNING) {
                throw new DomainException(
                    "Cannot complete backtest run [{$locked->uuid}] from status [{$locked->status}]."
                );
            }

            $locked->status = BacktestRun::STATUS_COMPLETED;
            $locked->initial_equity = $initialEquity;
            $locked->final_equity = $finalEquity;
            $locked->net_profit = $netProfit;
            $locked->trade_count = $tradeCount;
            $locked->max_drawdown_pct = $maxDrawdownPct;
            $locked->win_rate_pct = $winRatePct;
            $locked->profit_factor = $profitFactor;
            $locked->cost_assumptions = $costAssumptions;
            $locked->metrics = $metrics;
            $locked->trades_path = $tradesPath;
            $locked->report_path = $reportPath;
            $locked->error_message = null;
            $locked->finished_at = now();
            $locked->save();

            $this->audit->record(
                eventType: AuditEventService::EVENT_BACKTEST_COMPLETED,
                context: [
                    'experiment_uuid' => $locked->experiment?->uuid,
                    'trade_count' => $locked->trade_count,
                    'net_profit' => $locked->net_profit,
                    'max_drawdown_pct' => $locked->max_drawdown_pct,
                    'win_rate_pct' => $locked->win_rate_pct,
                    'profit_factor' => $locked->profit_factor,
                ],
                subjectType: BacktestRun::class,
                subjectIdentifier: $locked->uuid,
                agent: $locked->experiment?->researchAgent,
                correlationId: $correlationId,
            );

            return $locked;
        });
    }

    /**
     * Record a failed backtest run with clear error reporting.
     *
     * @param  array<string, mixed>  $context
     */
    public function recordFailure(
        BacktestRun $run,
        string $errorMessage,
        array $context = [],
        ?string $correlationId = null
    ): BacktestRun {
        $errorMessage = trim($errorMessage);
        if ($errorMessage === '') {
            throw new InvalidArgumentException('Backtest failure error_message is required.');
        }

        return DB::transaction(function () use ($run, $errorMessage, $context, $correlationId): BacktestRun {
            $locked = BacktestRun::query()->whereKey($run->id)->lockForUpdate()->firstOrFail();

            if (! in_array($locked->status, [BacktestRun::STATUS_PENDING, BacktestRun::STATUS_RUNNING], true)) {
                throw new DomainException(
                    "Cannot fail backtest run [{$locked->uuid}] from terminal status [{$locked->status}]."
                );
            }

            $locked->status = BacktestRun::STATUS_FAILED;
            $locked->error_message = $errorMessage;
            $locked->finished_at = now();
            $locked->save();

            $this->audit->record(
                eventType: AuditEventService::EVENT_BACKTEST_FAILED,
                context: array_merge([
                    'experiment_uuid' => $locked->experiment?->uuid,
                    'error_message' => $errorMessage,
                ], $context),
                severity: AuditEvent::SEVERITY_ERROR,
                subjectType: BacktestRun::class,
                subjectIdentifier: $locked->uuid,
                agent: $locked->experiment?->researchAgent,
                correlationId: $correlationId,
            );

            return $locked;
        });
    }

    /**
     * @param  array<string, mixed>  $payload
     */
    private function requireNumericString(
        array $payload,
        string $key,
        int $scale,
        ?float $min = null,
        ?float $max = null
    ): string {
        if (! array_key_exists($key, $payload) || $payload[$key] === null || ! is_numeric($payload[$key])) {
            throw new InvalidArgumentException("Backtest result field [{$key}] must be numeric.");
        }

        $floatValue = (float) $payload[$key];
        if (! is_finite($floatValue)) {
            throw new InvalidArgumentException("Backtest result field [{$key}] must be finite.");
        }

        if ($min !== null && $floatValue < $min) {
            throw new InvalidArgumentException("Backtest result field [{$key}] must be >= {$min}.");
        }

        if ($max !== null && $floatValue > $max) {
            throw new InvalidArgumentException("Backtest result field [{$key}] must be <= {$max}.");
        }

        return number_format($floatValue, $scale, '.', '');
    }

    /**
     * @param  array<string, mixed>  $payload
     */
    private function optionalNumericString(
        array $payload,
        string $key,
        int $scale,
        ?float $min = null,
        ?float $max = null
    ): ?string {
        if (! array_key_exists($key, $payload) || $payload[$key] === null) {
            return null;
        }

        return $this->requireNumericString($payload, $key, $scale, $min, $max);
    }
}
