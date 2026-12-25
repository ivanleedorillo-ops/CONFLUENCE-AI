<?php

namespace App\Models;

use App\Models\Concerns\RejectsCredentialsInJson;
use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

class AuditEvent extends Model
{
    use HasUuids;
    use RejectsCredentialsInJson;

    public const SEVERITY_DEBUG = 'debug';
    public const SEVERITY_INFO = 'info';
    public const SEVERITY_WARNING = 'warning';
    public const SEVERITY_ERROR = 'error';
    public const SEVERITY_CRITICAL = 'critical';

    public const ALLOWED_SEVERITIES = [
        self::SEVERITY_DEBUG,
        self::SEVERITY_INFO,
        self::SEVERITY_WARNING,
        self::SEVERITY_ERROR,
        self::SEVERITY_CRITICAL,
    ];

    protected $table = 'audit_events';

    protected $primaryKey = 'id';

    public $incrementing = true;

    protected $keyType = 'int';

    protected $guarded = ['*'];

    protected $attributes = [
        'severity' => self::SEVERITY_INFO,
        'actor_type' => 'system',
    ];

    protected static function booted(): void
    {
        static::creating(function (self $event): void {
            if ($event->occurred_at === null) {
                $event->occurred_at = now();
            }
        });
    }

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
        return ['context'];
    }

    protected function casts(): array
    {
        return [
            'context' => 'array',
            'occurred_at' => 'datetime',
        ];
    }

    public function researchAgent(): BelongsTo
    {
        return $this->belongsTo(ResearchAgent::class, 'research_agent_id');
    }
}
