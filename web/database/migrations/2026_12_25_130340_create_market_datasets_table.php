<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('market_datasets', function (Blueprint $table) {
$table->id();
$table->uuid('uuid')->unique();
$table->string('symbol', 32);
$table->string('timeframe', 16);
$table->string('source', 64)->default('mt5');
$table->string('source_server', 128)->nullable();
$table->string('status', 32)->default('registered');
$table->dateTime('period_start');
$table->dateTime('period_end');
$table->unsignedBigInteger('bar_count')->default(0);
$table->string('storage_path', 1024);
$table->string('sha256', 64)->nullable();
$table->json('metadata')->nullable();
$table->timestamps();

$table->index(['symbol', 'timeframe', 'period_start']);
$table->index('status');
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('market_datasets');
    }
};