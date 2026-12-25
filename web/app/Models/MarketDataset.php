<?php

namespace App\Models;

use App\Models\Concerns\RejectsCredentialsInJson;
use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\HasMany;

class MarketDataset extends Model
{
    use HasUuids;
    use RejectsCredentialsInJson;

    public const STATUS_REGISTERED = 'registered';
    public const STATUS_VALIDATED = 'validated';
    public const STATUS_INVALID = 'invalid';
    public const STATUS_ARCHIVED = 'archived';

    public const ALLOWED_STATUSES = [
        self::STATUS_REGISTERED,
        self::STATUS_VALIDATED,
        self::STATUS_INVALID,
        self::STATUS_ARCHIVED,
    ];

    public const ALLOWED_TIMEFRAMES = ['M1', 'M5', 'M15', 'M30', 'H1', 'H4', 'D1'];

    protected $table = 'market_datasets';

    protected $primaryKey = 'id';

    public $incrementing = true;

    protected $keyType = 'int';

    protected $guarded = ['*'];

    protected $attributes = [
        'source' => 'mt5',
        'status' => self::STATUS_REGISTERED,
        'bar_count' => 0,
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
        return ['metadata'];
    }

    protected function casts(): array
    {
        return [
            'metadata' => 'array',
            'period_start' => 'datetime',
            'period_end' => 'datetime',
            'bar_count' => 'integer',
        ];
    }

    public function experiments(): HasMany
    {
        return $this->hasMany(Experiment::class, 'market_dataset_id');
    }
}
