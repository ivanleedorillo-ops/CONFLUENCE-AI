<?php

use App\Http\Controllers\Research\ChartDataController;
use App\Http\Controllers\Research\DashboardController;
use App\Http\Controllers\Research\Mt5LaboratoryController;
use App\Http\Controllers\Research\PaperController;
use App\Http\Controllers\Research\ResearchActionController;
use App\Http\Controllers\Research\ResearchLabController;
use Illuminate\Support\Facades\Route;

Route::get('/', [DashboardController::class, 'index'])->name('dashboard');

Route::prefix('research')->name('research.')->group(function () {
    Route::post('/datasets/sync', [ResearchActionController::class, 'syncDatasets'])->name('datasets.sync');
    Route::post('/datasets/discover', [ResearchActionController::class, 'discoverMt5Coverage'])->name('datasets.discover');
    Route::post('/datasets/acquire', [ResearchActionController::class, 'acquireHistoricalDatasets'])->name('datasets.acquire');
    Route::post('/datasets/acquisition/control', [ResearchActionController::class, 'controlAcquisition'])->name('datasets.acquisition.control');
    Route::post('/datasets/{marketDataset:uuid}/verify', [ResearchActionController::class, 'verifyDataset'])->name('datasets.verify');
    Route::post('/strategies', [ResearchActionController::class, 'storeStrategy'])->name('strategies.store');
    Route::post('/experiments', [ResearchActionController::class, 'storeAndRunExperiment'])->name('experiments.store');
    Route::post('/experiments/{experiment:uuid}/run', [ResearchActionController::class, 'runExperiment'])->name('experiments.run');
    Route::post('/experiments/{experiment:uuid}/cancel', [ResearchActionController::class, 'cancelExperiment'])->name('experiments.cancel');

    // V1.2–V1.4 NVIDIA NIM connection test, AI Experimentation Lab, and Bounded Background Worker
    Route::post('/nvidia/test-connection', [ResearchLabController::class, 'testNvidiaConnection'])->name('nvidia.test');
    Route::post('/lab/experiments', [ResearchLabController::class, 'startLabExperiment'])->name('lab.experiments.store');
    Route::post('/worker/control', [ResearchLabController::class, 'controlWorker'])->name('worker.control');
    Route::post('/worker/enqueue', [ResearchLabController::class, 'enqueueWorkerJob'])->name('worker.enqueue');
    Route::post('/worker/cancel', [ResearchLabController::class, 'cancelWorkerJob'])->name('worker.cancel');
});

Route::prefix('api/research')->name('api.research.')->group(function () {
    Route::get('/health', [DashboardController::class, 'health'])->name('health');
    Route::get('/datasets/library', [DashboardController::class, 'marketLibraryApi'])->name('datasets.library');
    Route::get('/datasets/{marketDataset:uuid}/quality', [ResearchActionController::class, 'showDatasetQualityReport'])->name('datasets.quality');
    Route::get('/worker/status', [ResearchLabController::class, 'workerStatusApi'])->name('worker.status');
    Route::get('/adaptive/overview', [ResearchLabController::class, 'adaptiveOverviewApi'])->name('adaptive.overview');
    Route::get('/backtests/{backtestRun:uuid}', [ResearchActionController::class, 'showBacktestRun'])->name('backtests.show');
    Route::get('/lab/experiments/{experiment:uuid}', [ResearchLabController::class, 'showLabExperiment'])->name('lab.experiments.show');
    Route::get('/lab/experiments/{experiment:uuid}/export', [ResearchLabController::class, 'exportLabReport'])->name('lab.experiments.export');
});

Route::get('/api/paper', [PaperController::class, 'status']);
Route::post('/research/paper/{id}/stop', [PaperController::class, 'stop'])->where('id', '[a-f0-9]{32}');

Route::get('/api/v18/status', [Mt5LaboratoryController::class, 'status'])->name('api.v18.status');
Route::post('/research/v18/session/control', [Mt5LaboratoryController::class, 'controlSession'])->name('research.v18.session.control');
Route::post('/research/v21/control', [Mt5LaboratoryController::class, 'controlV21'])->name('research.v21.control');
Route::get('/api/v21/research/sessions', [Mt5LaboratoryController::class, 'researchSessions'])->name('api.v21.research.sessions');
Route::get('/api/v21/research/sessions/{sessionId}', [Mt5LaboratoryController::class, 'researchSessionReport'])
    ->where('sessionId', '[a-zA-Z0-9_-]{4,64}')
    ->name('api.v21.research.sessions.show');

// V2.1.1 Strictly Read-Only Real-Time Gold Chart API (never submits broker orders)
Route::prefix('api/v21/chart')->name('api.v21.chart.')->group(function () {
    Route::get('/snapshot', [ChartDataController::class, 'snapshot'])->name('snapshot');
    Route::get('/updates', [ChartDataController::class, 'updates'])->name('updates');
    Route::get('/history', [ChartDataController::class, 'history'])->name('history');
});
