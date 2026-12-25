<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('research_agents', function (Blueprint $table) {
$table->id();
$table->uuid('uuid')->unique();
$table->string('name', 100)->unique();
$table->string('role', 100);
$table->string('provider', 64)->nullable();
$table->string('model', 128)->nullable();
$table->string('status', 32)->default('inactive');
$table->json('configuration')->nullable();
$table->timestamp('last_active_at')->nullable();
$table->timestamps();

$table->index(['role', 'status']);
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('research_agents');
    }
};