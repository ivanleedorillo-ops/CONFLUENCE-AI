<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        // Additive V1.8.2 columns distinguishing all 5 MT5 broker identifiers cleanly:
        // order_ticket, deal_ticket, position_ticket, position_identifier (POSITION_IDENTIFIER),
        // and deal_position_id (DEAL_POSITION_ID).
        Schema::table('position_ownerships', function (Blueprint $table) {
            $table->unsignedBigInteger('position_identifier')->nullable()->after('broker_position_ticket')->index();
            $table->unsignedBigInteger('deal_position_id')->nullable()->after('position_identifier')->index();
        });

        Schema::table('broker_execution_intents', function (Blueprint $table) {
            $table->unsignedBigInteger('order_ticket')->nullable()->after('broker_message')->index();
            $table->unsignedBigInteger('deal_ticket')->nullable()->after('order_ticket')->index();
            $table->unsignedBigInteger('position_ticket')->nullable()->after('deal_ticket')->index();
            $table->unsignedBigInteger('position_identifier')->nullable()->after('position_ticket')->index();
            $table->unsignedBigInteger('deal_position_id')->nullable()->after('position_identifier')->index();
        });

        Schema::table('broker_deals', function (Blueprint $table) {
            $table->unsignedBigInteger('position_identifier')->nullable()->after('broker_position_ticket')->index();
            $table->unsignedBigInteger('deal_position_id')->nullable()->after('position_identifier')->index();
        });
    }

    public function down(): void
    {
        Schema::table('broker_deals', function (Blueprint $table) {
            $table->dropColumn(['position_identifier', 'deal_position_id']);
        });

        Schema::table('broker_execution_intents', function (Blueprint $table) {
            $table->dropColumn([
                'order_ticket',
                'deal_ticket',
                'position_ticket',
                'position_identifier',
                'deal_position_id',
            ]);
        });

        Schema::table('position_ownerships', function (Blueprint $table) {
            $table->dropColumn(['position_identifier', 'deal_position_id']);
        });
    }
};
