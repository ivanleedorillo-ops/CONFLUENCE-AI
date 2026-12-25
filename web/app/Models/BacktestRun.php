<?php

namespace App\Models;

use App\Models\Concerns\RejectsCredentialsInJson;
use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

class BacktestRun extends Model
{
    use HasUuids;
    use RejectsCredentialsInJson;

    public const STATUS_PENDING = 'pending';
    public const STATUS_RUNNING = 'running';
    public const STATUS_COMPLETED = 'completed';
    public const STATUS_FAILED = 'failed';
    public const STATUS_CANCELLED = 'cancelled';

    public const ALLOWED_STATUSES = [
        self::STATUS_PENDING,
        self::STATUS_RUNNING,
        self::STATUS_COMPLETED,
        self::STATUS_FAILED,
        self::STATUS_CANCELLED,
    ];

    protected $table = 'backtest_runs';

    protected $primaryKey = 'id';

    public $incrementing = true;

    protected $keyType = 'int';

    protected $guarded = ['*'];

    protected $attributes = [
        'status' => self::STATUS_PENDING,
        'trade_count' => 0,
    ];

    public function uniqueIds(): array
    {
        return ['uuid'];
    }

    public function getRouteKeyName(): string
    {
        return 'uuid';
    }

    protected function guardedJsonAttributes(): array
    {
        return ['cost_assumptions', 'metrics'];
    }

    protected function casts(): array
    {
        return [
            'cost_assumptions' => 'array',
            'metrics' => 'array',
            'trade_count' => 'integer',
            'initial_equity' => 'decimal:4',
            'final_equity' => 'decimal:4',
            'net_profit' => 'decimal:4',
            'max_drawdown_pct' => 'decimal:4',
            'win_rate_pct' => 'decimal:4',
            'profit_factor' => 'decimal:6',
            'started_at' => 'datetime',
            'finished_at' => 'datetime',
        ];
    }

    public function experiment(): BelongsTo
    {
        return $this->belongsTo(Experiment::class, 'experiment_id');
    }
}
