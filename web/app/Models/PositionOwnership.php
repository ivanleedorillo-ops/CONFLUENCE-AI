<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

class PositionOwnership extends Model
{
    use HasUuids;

    protected $fillable = [
        'uuid',
        'trading_session_id',
        'broker_position_ticket',
        'position_identifier',
        'deal_position_id',
        'account_fingerprint',
        'order_ticket',
        'deal_ticket',
        'intent_id',
        'signal_id',
        'symbol',
        'side',
        'magic_number',
        'strategy_version',
        'ownership',
        'management_status',
        'original_volume',
        'original_entry_price',
        'original_stop_loss',
        'original_take_profit',
        'current_volume',
        'current_stop_loss',
        'current_take_profit',
        'current_price',
        'floating_pnl',
        'planned_cash_risk',
        'exit_outcome',
        'manual_intervention_detected',
        'opened_at',
        'closed_at',
    ];

    protected function casts(): array
    {
        return [
            'manual_intervention_detected' => 'boolean',
            'opened_at' => 'datetime',
            'closed_at' => 'datetime',
        ];
    }

    public function uniqueIds(): array
    {
        return ['uuid'];
    }

    public function tradingSession(): BelongsTo
    {
        return $this->belongsTo(TradingSession::class);
    }
}
