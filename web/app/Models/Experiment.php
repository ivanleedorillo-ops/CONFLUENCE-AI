<?php

namespace App\Models;

use App\Models\Concerns\RejectsCredentialsInJson;
use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;
use Illuminate\Database\Eloquent\Relations\HasMany;

class Experiment extends Model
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

    protected $table = 'experiments';

    protected $primaryKey = 'id';

    public $incrementing = true;

    protected $keyType = 'int';

    protected $guarded = ['*'];

    protected $attributes = [
        'status' => self::STATUS_PENDING,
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
        return ['configuration'];
    }

    protected function casts(): array
    {
        return [
            'configuration' => 'array',
            'random_seed' => 'integer',
            'started_at' => 'datetime',
            'finished_at' => 'datetime',
        ];
    }

    public function strategy(): BelongsTo
    {
        return $this->belongsTo(Strategy::class, 'strategy_id');
    }

    public function marketDataset(): BelongsTo
    {
        return $this->belongsTo(MarketDataset::class, 'market_dataset_id');
    }

    public function researchAgent(): BelongsTo
    {
        return $this->belongsTo(ResearchAgent::class, 'research_agent_id');
    }

    public function backtestRuns(): HasMany
    {
        return $this->hasMany(BacktestRun::class, 'experiment_id');
    }
}
