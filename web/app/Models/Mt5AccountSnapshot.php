<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;

class Mt5AccountSnapshot extends Model
{
    use HasUuids;

    protected $fillable = [
        'uuid',
        'masked_login',
        'account_fingerprint',
        'broker_server',
        'terminal_identity',
        'trade_mode',
        'margin_mode',
        'currency',
        'balance',
        'equity',
        'floating_pnl',
        'credit',
        'margin_used',
        'free_margin',
        'margin_level',
        'leverage',
        'trade_allowed',
        'expert_trade_allowed',
        'connected',
        'source',
        'snapshot_at',
    ];

    protected function casts(): array
    {
        return [
            'trade_allowed' => 'boolean',
            'expert_trade_allowed' => 'boolean',
            'connected' => 'boolean',
            'snapshot_at' => 'datetime',
        ];
    }

    public function uniqueIds(): array
    {
        return ['uuid'];
    }
}
