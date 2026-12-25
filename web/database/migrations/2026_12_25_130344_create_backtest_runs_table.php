<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('backtest_runs', function (Blueprint $table) {
$table->id();
$table->uuid('uuid')->unique();
$table->foreignId('experiment_id')->constrained('experiments')->restrictOnDelete();
$table->string('status', 32)->default('pending');
$table->string('engine_version', 64)->nullable();
$table->decimal('initial_equity', 20, 4)->nullable();
$table->decimal('final_equity', 20, 4)->nullable();
$table->decimal('net_profit', 20, 4)->nullable();
$table->decimal('max_drawdown_pct', 10, 4)->nullable();
$table->decimal('win_rate_pct', 10, 4)->nullable();
$table->decimal('profit_factor', 14, 6)->nullable();
$table->unsignedInteger('trade_count')->default(0);
$table->json('cost_assumptions')->nullable();
$table->json('metrics')->nullable();
$table->string('trades_path', 1024)->nullable();
$table->string('report_path', 1024)->nullable();
$table->text('error_message')->nullable();
$table->timestamp('started_at')->nullable();
$table->timestamp('finished_at')->nullable();
$table->timestamps();

$table->index(['experiment_id', 'status']);
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('backtest_runs');
    }
};