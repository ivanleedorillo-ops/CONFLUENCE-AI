<?php

namespace App\Models;

use App\Models\Concerns\RejectsCredentialsInJson;
use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

class TradeJournalEntry extends Model
{
    use HasUuids;
    use RejectsCredentialsInJson;

    protected $fillable = [
        'uuid',
        'journal_id',
        'trading_session_id',
        'intent_id',
        'symbol',
        'record_class',
        'status',
        'revision',
        'before_entry',
        'during_position',
        'after_exit',
        'memory_eligible',
        'memory_ineligibility_reasons',
        'opened_at',
        'closed_at',
    ];

    protected function casts(): array
    {
        return [
            'before_entry' => 'array',
            'during_position' => 'array',
            'after_exit' => 'array',
            'memory_eligible' => 'boolean',
            'memory_ineligibility_reasons' => 'array',
            'opened_at' => 'datetime',
            'closed_at' => 'datetime',
        ];
    }

    public function uniqueIds(): array
    {
        return ['uuid'];
    }

    protected function guardedJsonAttributes(): array
    {
        return ['before_entry', 'during_position', 'after_exit', 'memory_ineligibility_reasons'];
    }

    public function tradingSession(): BelongsTo
    {
        return $this->belongsTo(TradingSession::class);
    }
}
