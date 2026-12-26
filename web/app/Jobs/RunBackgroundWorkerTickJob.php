<?php

namespace App\Jobs;

use App\Services\Research\PythonEngineBridge;
use Illuminate\Contracts\Queue\ShouldQueue;
use Illuminate\Foundation\Queue\Queueable;

class RunBackgroundWorkerTickJob implements ShouldQueue
{
    use Queueable;

    /**
     * Zero automatic retries: interrupted external inference must never be blindly re-dispatched.
     */
    public int $tries = 1;

    /**
     * Strict timeout hierarchy:
     *   120s NVIDIA request < 660s job deadline < 720s Python subprocess < 780s Laravel job < 900s queue retry_after.
     */
    public int $timeout = 780;

    public function __construct(
        public readonly ?string $authorizedGrantId = null,
    ) {
    }

    public function handle(PythonEngineBridge $bridge): void
    {
        $bridge->workerTick($this->authorizedGrantId);
    }
}
