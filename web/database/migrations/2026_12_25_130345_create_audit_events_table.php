<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('audit_events', function (Blueprint $table) {
$table->id();
$table->uuid('uuid')->unique();
$table->foreignId('research_agent_id')->nullable()->constrained('research_agents')->nullOnDelete();
$table->string('event_type', 100);
$table->string('severity', 20)->default('info');
$table->string('actor_type', 50)->default('system');
$table->string('actor_identifier', 150)->nullable();
$table->string('subject_type', 100)->nullable();
$table->string('subject_identifier', 150)->nullable();
$table->string('correlation_id', 100)->nullable();
$table->json('context')->nullable();
$table->timestamp('occurred_at')->useCurrent();
$table->timestamps();

$table->index(['event_type', 'occurred_at']);
$table->index('correlation_id');
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('audit_events');
    }
};