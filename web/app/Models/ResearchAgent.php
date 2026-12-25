<?php

namespace App\Models;

use App\Models\Concerns\RejectsCredentialsInJson;
use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\HasMany;

class ResearchAgent extends Model
{
    use HasUuids;
    use RejectsCredentialsInJson;

    public const STATUS_INACTIVE = 'inactive';
    public const STATUS_ACTIVE = 'active';
    public const STATUS_PAUSED = 'paused';
    public const STATUS_ERROR = 'error';

    public const ALLOWED_STATUSES = [
        self::STATUS_INACTIVE,
        self::STATUS_ACTIVE,
        self::STATUS_PAUSED,
        self::STATUS_ERROR,
    ];

    protected $table = 'research_agents';

    protected $primaryKey = 'id';

    public $incrementing = true;

    protected $keyType = 'int';

    protected $guarded = ['*'];

    protected $attributes = [
        'status' => self::STATUS_INACTIVE,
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
            'last_active_at' => 'datetime',
        ];
    }

    public function experiments(): HasMany
    {
        return $this->hasMany(Experiment::class, 'research_agent_id');
    }

    public function auditEvents(): HasMany
    {
        return $this->hasMany(AuditEvent::class, 'research_agent_id');
    }
}
