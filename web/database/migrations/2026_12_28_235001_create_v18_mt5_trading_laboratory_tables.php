<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        // 1. MT5 account snapshots (masked login only; never stores raw passwords)
        Schema::create('mt5_account_snapshots', function (Blueprint $table) {
            $table->id();
            $table->uuid('uuid')->unique();
            $table->string('masked_login', 32);
            $table->char('account_fingerprint', 64)->index();
            $table->string('broker_server', 128);
            $table->string('terminal_identity', 256);
            $table->string('trade_mode', 24)->index(); // DEMO, CONTEST, REAL, UNKNOWN
            $table->string('margin_mode', 32)->default('UNKNOWN');
            $table->char('currency', 3)->default('USD');
            $table->decimal('balance', 18, 2)->default(0);
            $table->decimal('equity', 18, 2)->default(0);
            $table->decimal('floating_pnl', 18, 2)->default(0);
            $table->decimal('credit', 18, 2)->default(0);
            $table->decimal('margin_used', 18, 2)->default(0);
            $table->decimal('free_margin', 18, 2)->default(0);
            $table->decimal('margin_level', 12, 2)->nullable();
            $table->unsignedInteger('leverage')->default(1);
            $table->boolean('trade_allowed')->default(false);
            $table->boolean('expert_trade_allowed')->default(false);
            $table->boolean('connected')->default(false);
            $table->string('source', 48)->default('mt5_bridge');
            $table->timestamp('snapshot_at')->index();
            $table->timestamps();
        });

        // 2. Trading sessions
        Schema::create('trading_sessions', function (Blueprint $table) {
            $table->id();
            $table->uuid('uuid')->unique();
            $table->string('session_key', 64)->unique();
            $table->string('operating_mode', 32)->default('HISTORICAL_RESEARCH')->index();
            $table->string('symbol', 32)->default('XAUUSD')->index();
            $table->string('status', 32)->default('idle')->index();
            $table->char('account_fingerprint', 64)->nullable()->index();
            $table->string('masked_login', 32)->nullable();
            $table->string('broker_server', 128)->nullable();
            $table->decimal('equity_allocation_usd', 18, 2)->default(10000.00);
            $table->decimal('risk_per_position_pct', 6, 3)->default(0.500);
            $table->unsignedTinyInteger('max_positions')->default(1);
            $table->unsignedInteger('max_entries')->default(1);
            $table->boolean('entries_paused')->default(true);
            $table->boolean('research_paused')->default(true);
            $table->boolean('emergency_stopped')->default(false);
            $table->json('configuration')->nullable();
            $table->timestamp('started_at')->nullable();
            $table->timestamp('ended_at')->nullable();
            $table->timestamps();
        });

        // 3. Session authorization records (account-bound, time-limited DemoSessionGrant)
        Schema::create('session_authorizations', function (Blueprint $table) {
            $table->id();
            $table->uuid('uuid')->unique();
            $table->string('grant_id', 64)->unique();
            $table->foreignId('trading_session_id')->constrained('trading_sessions')->restrictOnDelete();
            $table->char('account_fingerprint', 64)->index();
            $table->string('terminal_identity', 256);
            $table->string('authorized_symbol', 32);
            $table->string('strategy_version', 128);
            $table->char('strategy_fingerprint', 64);
            $table->char('risk_config_fingerprint', 64);
            $table->decimal('equity_allocation_usd', 18, 2);
            $table->unsignedTinyInteger('max_positions')->default(1);
            $table->unsignedInteger('max_entries')->default(1);
            $table->unsignedInteger('entries_used')->default(0);
            $table->json('permitted_actions');
            $table->string('process_boot_id', 64);
            $table->string('status', 24)->default('active')->index(); // active, revoked, expired, completed
            $table->timestamp('issued_at');
            $table->timestamp('expires_at')->index();
            $table->timestamp('revoked_at')->nullable();
            $table->string('revocation_reason', 255)->nullable();
            $table->timestamps();
        });

        // 4. Frozen strategy assignments (Engine A immutable strategy binding)
        Schema::create('frozen_strategy_assignments', function (Blueprint $table) {
            $table->id();
            $table->uuid('uuid')->unique();
            $table->foreignId('trading_session_id')->constrained('trading_sessions')->restrictOnDelete();
            $table->foreignId('strategy_id')->nullable()->constrained('strategies')->nullOnDelete();
            $table->string('strategy_version', 128);
            $table->char('strategy_fingerprint', 64)->index();
            $table->string('execution_semantics', 48);
            $table->string('lifecycle_stage', 32);
            $table->string('symbol', 32);
            $table->json('parameters')->nullable();
            $table->boolean('locked')->default(true);
            $table->string('assigned_by', 64)->default('operator');
            $table->timestamp('assigned_at');
            $table->timestamps();
        });

        // 5. Trade signals
        Schema::create('trade_signals', function (Blueprint $table) {
            $table->id();
            $table->uuid('uuid')->unique();
            $table->string('signal_id', 128)->unique();
            $table->foreignId('trading_session_id')->constrained('trading_sessions')->restrictOnDelete();
            $table->string('symbol', 32)->index();
            $table->string('timeframe', 16);
            $table->string('side', 8); // BUY, SELL
            $table->string('strategy_version', 128);
            $table->string('record_class', 32)->default('shadow_signal')->index();
            $table->decimal('planned_entry', 18, 6)->nullable();
            $table->decimal('planned_stop_loss', 18, 6)->nullable();
            $table->decimal('planned_take_profit', 18, 6)->nullable();
            $table->json('indicator_snapshot')->nullable();
            $table->boolean('consumed')->default(false);
            $table->string('consumed_reason', 128)->nullable();
            $table->timestamp('signal_bar_at')->nullable();
            $table->timestamp('generated_at')->index();
            $table->timestamps();
        });

        // 6. Broker execution intents (durable idempotency & command uniqueness)
        Schema::create('broker_execution_intents', function (Blueprint $table) {
            $table->id();
            $table->uuid('uuid')->unique();
            $table->string('intent_id', 64)->unique();
            $table->string('command_id', 64)->unique();
            $table->string('idempotency_key', 128)->unique();
            $table->foreignId('trading_session_id')->constrained('trading_sessions')->restrictOnDelete();
            $table->foreignId('session_authorization_id')->nullable()->constrained('session_authorizations')->nullOnDelete();
            $table->foreignId('trade_signal_id')->nullable()->constrained('trade_signals')->nullOnDelete();
            $table->string('action', 32);
            $table->string('symbol', 32)->index();
            $table->decimal('requested_volume', 12, 4)->default(0);
            $table->decimal('stop_loss', 18, 6)->default(0);
            $table->decimal('take_profit', 18, 6)->nullable();
            $table->decimal('planned_cash_risk', 18, 4)->default(0);
            $table->string('status', 40)->default('queued')->index();
            $table->string('record_class', 32)->default('native_demo_fill');
            $table->boolean('preflight_only')->default(false);
            $table->integer('broker_retcode')->nullable();
            $table->string('broker_message', 255)->nullable();
            $table->json('metadata')->nullable();
            $table->timestamp('dispatched_at')->nullable();
            $table->timestamp('acknowledged_at')->nullable();
            $table->timestamps();
        });

        // 7. Broker orders
        Schema::create('broker_orders', function (Blueprint $table) {
            $table->id();
            $table->uuid('uuid')->unique();
            $table->unsignedBigInteger('broker_order_ticket');
            $table->char('account_fingerprint', 64);
            $table->foreignId('broker_execution_intent_id')->nullable()->constrained('broker_execution_intents')->nullOnDelete();
            $table->string('symbol', 32);
            $table->string('order_type', 24);
            $table->string('side', 8);
            $table->decimal('volume', 12, 4);
            $table->decimal('price', 18, 6)->nullable();
            $table->decimal('stop_loss', 18, 6)->nullable();
            $table->decimal('take_profit', 18, 6)->nullable();
            $table->unsignedBigInteger('magic_number')->default(0);
            $table->string('status', 32)->default('placed');
            $table->timestamp('placed_at')->nullable();
            $table->timestamps();

            $table->unique(['account_fingerprint', 'broker_order_ticket'], 'uq_broker_orders_acct_ticket');
        });

        // 8. Broker deals
        Schema::create('broker_deals', function (Blueprint $table) {
            $table->id();
            $table->uuid('uuid')->unique();
            $table->unsignedBigInteger('broker_deal_ticket');
            $table->char('account_fingerprint', 64);
            $table->unsignedBigInteger('broker_order_ticket')->nullable();
            $table->unsignedBigInteger('broker_position_ticket')->nullable()->index();
            $table->string('symbol', 32);
            $table->string('side', 8);
            $table->decimal('volume', 12, 4);
            $table->decimal('price', 18, 6);
            $table->decimal('commission', 18, 4)->default(0);
            $table->decimal('swap', 18, 4)->default(0);
            $table->decimal('profit', 18, 4)->default(0);
            $table->string('deal_reason', 48)->default('UNKNOWN');
            $table->timestamp('executed_at')->index();
            $table->timestamps();

            $table->unique(['account_fingerprint', 'broker_deal_ticket'], 'uq_broker_deals_acct_ticket');
        });

        // 9. Position ownerships
        Schema::create('position_ownerships', function (Blueprint $table) {
            $table->id();
            $table->uuid('uuid')->unique();
            $table->foreignId('trading_session_id')->constrained('trading_sessions')->restrictOnDelete();
            $table->unsignedBigInteger('broker_position_ticket');
            $table->char('account_fingerprint', 64)->index();
            $table->unsignedBigInteger('order_ticket')->nullable();
            $table->unsignedBigInteger('deal_ticket')->nullable();
            $table->string('intent_id', 64);
            $table->string('signal_id', 128);
            $table->string('symbol', 32);
            $table->string('side', 8);
            $table->unsignedBigInteger('magic_number');
            $table->string('strategy_version', 128);
            $table->string('ownership', 32)->default('AI_OWNED')->index();
            $table->string('management_status', 32)->default('AI_MANAGED')->index();
            $table->decimal('original_volume', 12, 4);
            $table->decimal('original_entry_price', 18, 6);
            $table->decimal('original_stop_loss', 18, 6);
            $table->decimal('original_take_profit', 18, 6)->nullable();
            $table->decimal('current_volume', 12, 4);
            $table->decimal('current_stop_loss', 18, 6)->default(0);
            $table->decimal('current_take_profit', 18, 6)->default(0);
            $table->decimal('current_price', 18, 6)->default(0);
            $table->decimal('floating_pnl', 18, 2)->default(0);
            $table->decimal('planned_cash_risk', 18, 4)->default(0);
            $table->string('exit_outcome', 48)->nullable();
            $table->boolean('manual_intervention_detected')->default(false);
            $table->timestamp('opened_at');
            $table->timestamp('closed_at')->nullable();
            $table->timestamps();

            $table->unique(['trading_session_id', 'broker_position_ticket'], 'uq_pos_own_session_ticket');
        });

        // 10. Manual intervention events
        Schema::create('manual_intervention_events', function (Blueprint $table) {
            $table->id();
            $table->uuid('uuid')->unique();
            $table->string('event_id', 64)->unique();
            $table->foreignId('trading_session_id')->constrained('trading_sessions')->restrictOnDelete();
            $table->foreignId('position_ownership_id')->nullable()->constrained('position_ownerships')->nullOnDelete();
            $table->unsignedBigInteger('broker_position_ticket')->index();
            $table->string('symbol', 32);
            $table->string('intervention_type', 48)->index();
            $table->boolean('moved_to_breakeven')->default(false);
            $table->boolean('protective_stop_removed')->default(false);
            $table->boolean('exposure_increased')->default(false);
            $table->json('original_ai_intention');
            $table->json('actual_human_action');
            $table->json('resulting_broker_state');
            $table->boolean('ai_management_suspended')->default(true);
            $table->boolean('new_entries_suspended')->default(false);
            $table->string('consumed_signal_id', 128)->nullable();
            $table->text('operator_alert');
            $table->timestamp('occurred_at')->index();
            $table->timestamps();
        });

        // 11. Risk decisions
        Schema::create('risk_decisions', function (Blueprint $table) {
            $table->id();
            $table->uuid('uuid')->unique();
            $table->foreignId('trading_session_id')->constrained('trading_sessions')->restrictOnDelete();
            $table->foreignId('trade_signal_id')->nullable()->constrained('trade_signals')->nullOnDelete();
            $table->string('symbol', 32);
            $table->string('side', 8);
            $table->boolean('approved')->index();
            $table->string('decision_code', 64)->index();
            $table->text('reason');
            $table->decimal('approved_volume', 12, 4)->default(0);
            $table->decimal('planned_entry_price', 18, 6)->default(0);
            $table->decimal('stop_loss', 18, 6)->default(0);
            $table->decimal('take_profit', 18, 6)->nullable();
            $table->decimal('planned_cash_risk', 18, 4)->default(0);
            $table->decimal('authorized_risk_budget', 18, 4)->default(0);
            $table->decimal('effective_risk_capital', 18, 2)->default(0);
            $table->decimal('required_margin_estimate', 18, 2)->default(0);
            $table->decimal('free_margin_available', 18, 2)->default(0);
            $table->decimal('entry_breakeven_price', 18, 6)->nullable();
            $table->decimal('cost_adjusted_breakeven_price', 18, 6)->nullable();
            $table->json('metadata')->nullable();
            $table->timestamp('evaluated_at')->index();
            $table->timestamps();
        });

        // 12. Trade journal entries
        Schema::create('trade_journal_entries', function (Blueprint $table) {
            $table->id();
            $table->uuid('uuid')->unique();
            $table->string('journal_id', 64)->unique();
            $table->foreignId('trading_session_id')->constrained('trading_sessions')->restrictOnDelete();
            $table->string('intent_id', 64)->index();
            $table->string('symbol', 32)->index();
            $table->string('record_class', 32)->default('native_demo_fill')->index();
            $table->string('status', 24)->default('open')->index();
            $table->unsignedInteger('revision')->default(1);
            $table->json('before_entry');
            $table->json('during_position')->nullable();
            $table->json('after_exit')->nullable();
            $table->boolean('memory_eligible')->default(false);
            $table->json('memory_ineligibility_reasons')->nullable();
            $table->timestamp('opened_at')->nullable();
            $table->timestamp('closed_at')->nullable();
            $table->timestamps();
        });

        // 13. Post-trade reviews
        Schema::create('post_trade_reviews', function (Blueprint $table) {
            $table->id();
            $table->uuid('uuid')->unique();
            $table->foreignId('trade_journal_entry_id')->constrained('trade_journal_entries')->restrictOnDelete();
            $table->string('provider_mode', 32)->default('local_deterministic');
            $table->string('priority_lane', 32)->default('completed_trade_review');
            $table->unsignedInteger('external_requests_used')->default(0);
            $table->string('failure_category', 48)->nullable()->index();
            $table->string('failure_classification_basis', 32)->nullable();
            $table->string('memory_admission_decision', 32)->default('quarantine_ineligible');
            $table->json('agent_outputs');
            $table->json('anti_overreaction_gate')->nullable();
            $table->timestamp('reviewed_at')->index();
            $table->timestamps();
        });

        // 14. Performance snapshots (separated by record_class & manual intervention)
        Schema::create('performance_snapshots', function (Blueprint $table) {
            $table->id();
            $table->uuid('uuid')->unique();
            $table->foreignId('trading_session_id')->nullable()->constrained('trading_sessions')->nullOnDelete();
            $table->string('record_class', 32)->index();
            $table->boolean('manually_modified')->default(false)->index();
            $table->unsignedInteger('trade_count')->default(0);
            $table->decimal('realized_pnl', 18, 2)->nullable();
            $table->decimal('win_rate_pct', 6, 2)->nullable();
            $table->decimal('profit_factor', 10, 4)->nullable();
            $table->decimal('average_win', 18, 2)->nullable();
            $table->decimal('average_loss', 18, 2)->nullable();
            $table->decimal('expectancy', 18, 2)->nullable();
            $table->decimal('max_drawdown_pct', 8, 4)->nullable();
            $table->decimal('total_costs', 18, 2)->nullable();
            $table->unsignedInteger('manual_intervention_count')->default(0);
            $table->json('metrics')->nullable();
            $table->timestamp('captured_at')->index();
            $table->timestamps();
        });

        // 15. Runtime health events
        Schema::create('runtime_health_events', function (Blueprint $table) {
            $table->id();
            $table->uuid('uuid')->unique();
            $table->string('engine_name', 32)->index(); // engine_a, engine_b, supervisor
            $table->string('status_badge', 48);
            $table->string('operating_mode', 32);
            $table->string('status', 64);
            $table->decimal('disk_free_mb', 14, 1)->nullable();
            $table->unsignedInteger('active_grants_count')->default(0);
            $table->unsignedInteger('open_positions_count')->default(0);
            $table->boolean('clock_gate_passed')->default(false);
            $table->boolean('emergency_stopped')->default(false);
            $table->json('details')->nullable();
            $table->timestamp('recorded_at')->index();
            $table->timestamps();
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('runtime_health_events');
        Schema::dropIfExists('performance_snapshots');
        Schema::dropIfExists('post_trade_reviews');
        Schema::dropIfExists('trade_journal_entries');
        Schema::dropIfExists('risk_decisions');
        Schema::dropIfExists('manual_intervention_events');
        Schema::dropIfExists('position_ownerships');
        Schema::dropIfExists('broker_deals');
        Schema::dropIfExists('broker_orders');
        Schema::dropIfExists('broker_execution_intents');
        Schema::dropIfExists('trade_signals');
        Schema::dropIfExists('frozen_strategy_assignments');
        Schema::dropIfExists('session_authorizations');
        Schema::dropIfExists('trading_sessions');
        Schema::dropIfExists('mt5_account_snapshots');
    }
};
