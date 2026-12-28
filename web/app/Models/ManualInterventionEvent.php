<?php

namespace App\Models;

use App\Models\Concerns\RejectsCredentialsInJson;
use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

class ManualInterventionEvent extends Model
{
    use HasUuids;
    use RejectsCredentialsInJson;

    protected $fillable = [
        'uuid',
        'event_id',
        'trading_session_id',
        'position_ownership_id',
        'broker_position_ticket',
        'symbol',
        'intervention_type',
        'moved_to_breakeven',
        'protective_stop_removed',
        'exposure_increased',
        'original_ai_intention',
        'actual_human_action',
        'resulting_broker_state',
        'ai_management_suspended',
        'new_entries_suspended',
        'consumed_signal_id',
        'operator_alert',
        'occurred_at',
    ];

    protected function casts(): array
    {
        return [
            'moved_to_breakeven' => 'boolean',
            'protective_stop_removed' => 'boolean',
            'exposure_increased' => 'boolean',
            'original_ai_intention' => 'array',
            'actual_human_action' => 'array',
            'resulting_broker_state' => 'array',
            'ai_management_suspended' => 'boolean',
            'new_entries_suspended' => 'boolean',
            'occurred_at' => 'datetime',
        ];
    }

    public function uniqueIds(): array
    {
        return ['uuid'];
    }

    protected function guardedJsonAttributes(): array
    {
        return ['original_ai_intention', 'actual_human_action', 'resulting_broker_state'];
    }

    public function tradingSession(): BelongsTo
    {
        return $this->belongsTo(TradingSession::class);
    }
}
