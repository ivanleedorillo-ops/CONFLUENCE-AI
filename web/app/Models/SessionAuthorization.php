<?php

namespace App\Models;

use App\Models\Concerns\RejectsCredentialsInJson;
use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

class SessionAuthorization extends Model
{
    use HasUuids;
    use RejectsCredentialsInJson;

    protected $fillable = [
        'uuid',
        'grant_id',
        'trading_session_id',
        'account_fingerprint',
        'terminal_identity',
        'authorized_symbol',
        'strategy_version',
        'strategy_fingerprint',
        'risk_config_fingerprint',
        'equity_allocation_usd',
        'max_positions',
        'max_entries',
        'entries_used',
        'permitted_actions',
        'process_boot_id',
        'status',
        'issued_at',
        'expires_at',
        'revoked_at',
        'revocation_reason',
    ];

    protected function casts(): array
    {
        return [
            'equity_allocation_usd' => 'decimal:2',
            'permitted_actions' => 'array',
            'issued_at' => 'datetime',
            'expires_at' => 'datetime',
            'revoked_at' => 'datetime',
        ];
    }

    public function uniqueIds(): array
    {
        return ['uuid'];
    }

    protected function guardedJsonAttributes(): array
    {
        return ['permitted_actions'];
    }

    public function tradingSession(): BelongsTo
    {
        return $this->belongsTo(TradingSession::class);
    }
}
