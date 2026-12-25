<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('strategies', function (Blueprint $table) {
$table->id();
$table->uuid('uuid')->unique();
$table->string('name', 150);
$table->unsignedInteger('version')->default(1);
$table->text('description')->nullable();
$table->string('status', 32)->default('draft');
$table->string('implementation_ref', 512)->nullable();
$table->string('code_sha256', 64)->nullable();
$table->json('parameters')->nullable();
$table->timestamps();

$table->unique(['name', 'version']);
$table->index('status');
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('strategies');
    }
};