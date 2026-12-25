<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('experiments', function (Blueprint $table) {
$table->id();
$table->uuid('uuid')->unique();
$table->foreignId('strategy_id')->constrained('strategies')->restrictOnDelete();
$table->foreignId('market_dataset_id')->constrained('market_datasets')->restrictOnDelete();
$table->foreignId('research_agent_id')->nullable()->constrained('research_agents')->nullOnDelete();
$table->string('name', 150);
$table->string('status', 32)->default('pending');
$table->unsignedBigInteger('random_seed')->nullable();
$table->json('configuration')->nullable();
$table->string('results_path', 1024)->nullable();
$table->timestamp('started_at')->nullable();
$table->timestamp('finished_at')->nullable();
$table->timestamps();

$table->index(['status', 'created_at']);
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('experiments');
    }
};