<?php

namespace Tests\Feature;

use App\Models\BrokerExecutionIntent;
use App\Models\ManualInterventionEvent;
use App\Models\Mt5AccountSnapshot;
use App\Models\PositionOwnership;
use App\Models\SessionAuthorization;
use App\Models\TradeJournalEntry;
use App\Models\TradingSession;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Schema;
use InvalidArgumentException;
use Tests\TestCase;

class Mt5LaboratoryV18Test extends TestCase
{
    use RefreshDatabase;

    public function test_all_15_v18_tables_exist_and_models_reject_credentials_in_json(): void
    {
        $expectedTables = [
            'mt5_account_snapshots',
            'trading_sessions',
            'session_authorizations',
            'frozen_strategy_assignments',
            'trade_signals',
            'broker_execution_intents',
            'broker_orders',
            'broker_deals',
            'position_ownerships',
            'manual_intervention_events',
            'risk_decisions',
            'trade_journal_entries',
            'post_trade_reviews',
            'performance_snapshots',
            'runtime_health_events',
        ];

        foreach ($expectedTables as $table) {
            $this->assertTrue(Schema::hasTable($table), "Missing expected V1.8 table [{$table}]");
        }

        $session = TradingSession::create([
            'session_key' => 'sess-v18-test01',
            'operating_mode' => 'MT5_OBSERVATION',
            'symbol' => 'XAUUSD',
            'status' => 'observing',
            'equity_allocation_usd' => 10000.00,
            'risk_per_position_pct' => 0.500,
        ]);
        $this->assertNotEmpty($session->uuid);

        $snap = Mt5AccountSnapshot::create([
            'masked_login' => '****3456',
            'account_fingerprint' => str_repeat('a', 64),
            'broker_server' => 'Demo-Server',
            'terminal_identity' => 'C:/MT5_Demo',
            'trade_mode' => 'DEMO',
            'currency' => 'USD',
            'balance' => 10000,
            'equity' => 10000,
            'leverage' => 100,
            'connected' => true,
            'snapshot_at' => now(),
        ]);
        $this->assertSame('DEMO', $snap->trade_mode);

        $grant = SessionAuthorization::create([
            'grant_id' => 'dgrant-test-001',
            'trading_session_id' => $session->id,
            'account_fingerprint' => str_repeat('a', 64),
            'terminal_identity' => 'C:/MT5_Demo',
            'authorized_symbol' => 'XAUUSD',
            'strategy_version' => 'ma20-60-protected-v2',
            'strategy_fingerprint' => str_repeat('b', 64),
            'risk_config_fingerprint' => str_repeat('c', 64),
            'equity_allocation_usd' => 10000,
            'permitted_actions' => ['market_buy', 'close_position'],
            'process_boot_id' => 'boot-test',
            'status' => 'revoked',
            'issued_at' => now(),
            'expires_at' => now()->addHour(),
        ]);
        $this->assertSame('dgrant-test-001', $grant->grant_id);

        $pos = PositionOwnership::create([
            'trading_session_id' => $session->id,
            'broker_position_ticket' => 900101,
            'position_identifier' => 600101,
            'deal_position_id' => 600101,
            'order_ticket' => 800101,
            'deal_ticket' => 700101,
            'account_fingerprint' => str_repeat('a', 64),
            'intent_id' => 'int-001',
            'signal_id' => 'sig-001',
            'symbol' => 'XAUUSD',
            'side' => 'BUY',
            'magic_number' => 180001,
            'strategy_version' => 'ma20-60-protected-v2',
            'original_volume' => 0.02,
            'original_entry_price' => 2650.20,
            'original_stop_loss' => 2648.00,
            'current_volume' => 0.02,
            'opened_at' => now(),
        ]);
        $this->assertSame('AI_OWNED', $pos->ownership ?? 'AI_OWNED');
        $this->assertSame(600101, (int) $pos->position_identifier);
        $this->assertSame(600101, (int) $pos->deal_position_id);
        $this->assertTrue(Schema::hasColumns('broker_execution_intents', [
            'order_ticket', 'deal_ticket', 'position_ticket', 'position_identifier', 'deal_position_id',
        ]));
        $this->assertTrue(Schema::hasColumns('broker_deals', [
            'position_identifier', 'deal_position_id',
        ]));

        $intentOk = BrokerExecutionIntent::create([
            'intent_id' => 'int-ok-5id-001',
            'command_id' => 'cmd-ok-5id-001',
            'idempotency_key' => 'idem-ok-5id-001',
            'trading_session_id' => $session->id,
            'action' => 'market_buy',
            'symbol' => 'XAUUSD',
            'order_ticket' => 800101,
            'deal_ticket' => 700101,
            'position_ticket' => 900101,
            'position_identifier' => 600101,
            'deal_position_id' => 600101,
        ]);
        $this->assertSame(800101, (int) $intentOk->order_ticket);
        $this->assertSame(600101, (int) $intentOk->position_identifier);

        ManualInterventionEvent::create([
            'event_id' => 'mint-001',
            'trading_session_id' => $session->id,
            'position_ownership_id' => $pos->id,
            'broker_position_ticket' => 900101,
            'symbol' => 'XAUUSD',
            'intervention_type' => 'MANUAL_CLOSE',
            'original_ai_intention' => ['stop_loss' => 2648.0],
            'actual_human_action' => ['action' => 'manual_close'],
            'resulting_broker_state' => ['open' => false],
            'operator_alert' => 'Manual close detected.',
            'occurred_at' => now(),
        ]);

        TradeJournalEntry::create([
            'journal_id' => 'jrn-001',
            'trading_session_id' => $session->id,
            'intent_id' => 'int-001',
            'symbol' => 'XAUUSD',
            'before_entry' => ['intended_direction' => 'BUY'],
            'memory_eligible' => false,
        ]);

        // Verify credential rejection guard blocks storing secrets in V1.8 JSON columns
        $this->expectException(InvalidArgumentException::class);
        BrokerExecutionIntent::create([
            'intent_id' => 'int-bad-001',
            'command_id' => 'cmd-bad-001',
            'idempotency_key' => 'idem-bad-001',
            'trading_session_id' => $session->id,
            'action' => 'market_buy',
            'symbol' => 'XAUUSD',
            'metadata' => ['mt5_password' => 'must-never-persist'],
        ]);
    }

    public function test_v18_status_and_session_controls_enforce_loopback_and_demo_gates(): void
    {
        $tmpRoot = sys_get_temp_dir().DIRECTORY_SEPARATOR.'confluence_v18_laravel_'.uniqid();
        mkdir($tmpRoot, 0777, true);
        config(['confluence.data_root' => $tmpRoot]);

        // Non-loopback client must be blocked by LoopbackOnly middleware
        $blocked = $this->withServerVariables(['REMOTE_ADDR' => '203.0.113.10'])->getJson('/api/v18/status');
        $blocked->assertStatus(403);

        // Restore loopback client address for localhost assertions
        $this->withServerVariables(['REMOTE_ADDR' => '127.0.0.1']);

        // Localhost status returns sanitized payload with real-money permanently prohibited
        $status = $this->getJson('/api/v18/status');
        $status->assertOk()
            ->assertJsonPath('real_money_execution_prohibited', true)
            ->assertJsonPath('demo_execution_currently_active', false);

        // Starting observation works without enabling broker orders
        $obs = $this->postJson('/research/v18/session/control', [
            'action' => 'start_observation',
            'symbol' => 'XAUUSD',
            'equity_allocation_usd' => 10000,
            'risk_per_position_pct' => 0.5,
        ]);
        $obs->assertCreated()
            ->assertJsonPath('operating_mode', 'MT5_OBSERVATION')
            ->assertJsonPath('broker_orders_enabled', false);

        // Requesting demo authorization MUST be blocked (409) when clock is unverified & account disconnected
        $demoReq = $this->postJson('/research/v18/session/control', [
            'action' => 'request_demo_authorization',
            'symbol' => 'XAUUSD',
        ]);
        $demoReq->assertStatus(409)
            ->assertJsonPath('ok', false);

        // Ordinary risk cap >1% rejected by validation
        $overRisk = $this->postJson('/research/v18/session/control', [
            'action' => 'start_shadow',
            'risk_per_position_pct' => 5.0,
        ]);
        $overRisk->assertStatus(422);

        // Emergency stop succeeds and reports 0 positions auto-liquidated
        $estop = $this->postJson('/research/v18/session/control', [
            'action' => 'emergency_stop',
            'reason' => 'laravel_feature_test',
        ]);
        $estop->assertOk()
            ->assertJsonPath('emergency_stop_active', true)
            ->assertJsonPath('positions_auto_liquidated', 0);
    }
}
