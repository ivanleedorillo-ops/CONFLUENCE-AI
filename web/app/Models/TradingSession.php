<?php

namespace App\Models;

use App\Models\Concerns\RejectsCredentialsInJson;
use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\HasMany;

class TradingSession extends Model
{
    use HasUuids;
    use RejectsCredentialsInJson;

    protected $fillable = [
        'uuid',
        'session_key',
        'operating_mode',
        'symbol',
        'status',
        'account_fingerprint',
        'masked_login',
        'broker_server',
        'equity_allocation_usd',
        'risk_per_position_pct',
        'max_positions',
        'max_entries',
        'entries_paused',
        'research_paused',
        'emergency_stopped',
        'configuration',
        'started_at',
        'ended_at',
    ];

    protected function casts(): array
    {
        return [
            'equity_allocation_usd' => 'decimal:2',
            'risk_per_position_pct' => 'decimal:3',
            'entries_paused' => 'boolean',
            'research_paused' => 'boolean',
            'emergency_stopped' => 'boolean',
            'configuration' => 'array',
            'started_at' => 'datetime',
            'ended_at' => 'datetime',
        ];
    }

    public function uniqueIds(): array
    {
        return ['uuid'];
    }

    protected function guardedJsonAttributes(): array
    {
        return ['configuration'];
    }

    public function authorizations(): HasMany
    {
        return $this->hasMany(SessionAuthorization::class);
    }

    public function executionIntents(): HasMany
    {
        return $this->hasMany(BrokerExecutionIntent::class);
    }

    public function positionOwnerships(): HasMany
    {
        return $this->hasMany(PositionOwnership::class);
    }

    public function manualInterventions(): HasMany
    {
        return $this->hasMany(ManualInterventionEvent::class);
    }

    public function journalEntries(): HasMany
    {
        return $this->hasMany(TradeJournalEntry::class);
    }
}
