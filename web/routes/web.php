<?php

use App\Http\Controllers\Research\DashboardController;
use App\Http\Controllers\Research\ResearchActionController;
use Illuminate\Support\Facades\Route;

Route::get('/', [DashboardController::class, 'index'])->name('dashboard');

Route::prefix('research')->name('research.')->group(function () {
    Route::post('/datasets/sync', [ResearchActionController::class, 'syncDatasets'])->name('datasets.sync');
    Route::post('/strategies', [ResearchActionController::class, 'storeStrategy'])->name('strategies.store');
    Route::post('/experiments', [ResearchActionController::class, 'storeAndRunExperiment'])->name('experiments.store');
    Route::post('/experiments/{experiment:uuid}/run', [ResearchActionController::class, 'runExperiment'])->name('experiments.run');
    Route::post('/experiments/{experiment:uuid}/cancel', [ResearchActionController::class, 'cancelExperiment'])->name('experiments.cancel');
});

Route::prefix('api/research')->name('api.research.')->group(function () {
    Route::get('/health', [DashboardController::class, 'health'])->name('health');
    Route::get('/backtests/{backtestRun:uuid}', [ResearchActionController::class, 'showBacktestRun'])->name('backtests.show');
});
