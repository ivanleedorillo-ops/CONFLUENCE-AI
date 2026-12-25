<?php

namespace App\Jobs;

use App\Models\Experiment;
use App\Services\Research\PythonEngineBridge;
use Illuminate\Contracts\Queue\ShouldQueue;
use Illuminate\Foundation\Queue\Queueable;

class RunLabExperimentJob implements ShouldQueue
{
    use Queueable;

    public int $tries = 1;

    /**
     * Strictly exceeds bounded Python experiment deadline (660s) + Laravel subprocess timeout (720s).
     */
    public int $timeout = 780;

    /**
     * @param  array<string, mixed>  $options
     */
    public function __construct(
        public readonly string $experimentUuid,
        public readonly array $options = [],
    ) {
    }

    public function handle(PythonEngineBridge $bridge): void
    {
        $experiment = Experiment::query()->where('uuid', $this->experimentUuid)->first();

        // Duplicate-job & cancellation guard: only process pending experiments.
        if (! $experiment || $experiment->status !== Experiment::STATUS_PENDING) {
            return;
        }

        $bridge->executeLabExperiment($experiment, $this->options);
    }
}
