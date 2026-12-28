<?php

namespace App\Models;

use App\Models\Concerns\RejectsCredentialsInJson;
use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

class BrokerExecutionIntent extends Model
{
    use HasUuids;
    use RejectsCredentialsInJson;

    protected $fillable = [
        'uuid',
        'intent_id',
        'command_id',
        'idempotency_key',
        'trading_session_id',
        'session_authorization_id',
        'trade_signal_id',
        'action',
        'symbol',
        'requested_volume',
        'stop_loss',
        'take_profit',
        'planned_cash_risk',
        'status',
        'record_class',
        'preflight_only',
        'broker_retcode',
        'broker_message',
        'order_ticket',
        'deal_ticket',
        'position_ticket',
        'position_identifier',
        'deal_position_id',
        'metadata',
        'dispatched_at',
        'acknowledged_at',
    ];

    protected function casts(): array
    {
        return [
            'preflight_only' => 'boolean',
            'metadata' => 'array',
            'dispatched_at' => 'datetime',
            'acknowledged_at' => 'datetime',
        ];
    }

    public function uniqueIds(): array
    {
        return ['uuid'];
    }

    protected function guardedJsonAttributes(): array
    {
        return ['metadata'];
    }

    public function tradingSession(): BelongsTo
    {
        return $this->belongsTo(TradingSession::class);
    }
}
