<?php

namespace App\Models;

use App\Models\Concerns\RejectsCredentialsInJson;
use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\HasMany;

class Strategy extends Model
{
    use HasUuids;
    use RejectsCredentialsInJson;

    public const STATUS_DRAFT = 'draft';
    public const STATUS_ACTIVE = 'active';
    public const STATUS_ARCHIVED = 'archived';
    public const STATUS_DEPRECATED = 'deprecated';

    public const ALLOWED_STATUSES = [
        self::STATUS_DRAFT,
        self::STATUS_ACTIVE,
        self::STATUS_ARCHIVED,
        self::STATUS_DEPRECATED,
    ];

    protected $table = 'strategies';

    protected $primaryKey = 'id';

    public $incrementing = true;

    protected $keyType = 'int';

    protected $guarded = ['*'];

    protected $attributes = [
        'version' => 1,
        'status' => self::STATUS_DRAFT,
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
        return ['parameters'];
    }

    protected function casts(): array
    {
        return [
            'parameters' => 'array',
            'version' => 'integer',
        ];
    }

    public function experiments(): HasMany
    {
        return $this->hasMany(Experiment::class, 'strategy_id');
    }
}
