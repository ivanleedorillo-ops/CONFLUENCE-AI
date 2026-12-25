<?php

namespace App\Services\Research;

use App\Models\AuditEvent;
use App\Models\ResearchAgent;
use Illuminate\Database\Eloquent\Collection;
use InvalidArgumentException;

class AuditEventService
{
    public const EVENT_DATASET_IMPORTED = 'dataset.imported';
    public const EVENT_DATASET_VALIDATED = 'dataset.validated';
    public const EVENT_DATASET_VALIDATION_FAILED = 'dataset.validation_failed';

    public const EVENT_AGENT_REGISTERED = 'agent.registered';
    public const EVENT_AGENT_STATUS_CHANGED = 'agent.status_changed';

    public const EVENT_STRATEGY_REGISTERED = 'strategy.registered';
    public const EVENT_STRATEGY_VERSION_CREATED = 'strategy.version_created';
    public const EVENT_STRATEGY_STATUS_CHANGED = 'strategy.status_changed';

    public const EVENT_EXPERIMENT_CREATED = 'experiment.created';
    public const EVENT_EXPERIMENT_STARTED = 'experiment.started';
    public const EVENT_EXPERIMENT_COMPLETED = 'experiment.completed';
    public const EVENT_EXPERIMENT_FAILED = 'experiment.failed';
    public const EVENT_EXPERIMENT_CANCELLED = 'experiment.cancelled';

    public const EVENT_BACKTEST_STARTED = 'backtest.started';
    public const EVENT_BACKTEST_COMPLETED = 'backtest.completed';
    public const EVENT_BACKTEST_FAILED = 'backtest.failed';
    public const EVENT_BACKTEST_CANCELLED = 'backtest.cancelled';

    public const EVENT_AI_HYPOTHESIS_GENERATED = 'ai.hypothesis_generated';
    public const EVENT_AI_REVIEW_COMPLETED = 'ai.review_completed';

    /**
     * Record a structured audit event. Secrets/credentials in context are strictly rejected.
     *
     * @param  array<string, mixed>|null  $context
     */
    public function record(
        string $eventType,
        ?array $context = null,
        string $severity = AuditEvent::SEVERITY_INFO,
        string $actorType = 'system',
        ?string $actorIdentifier = null,
        ?string $subjectType = null,
        ?string $subjectIdentifier = null,
        ?ResearchAgent $agent = null,
        ?string $correlationId = null,
    ): AuditEvent {
        $eventType = trim($eventType);
        if ($eventType === '' || strlen($eventType) > 100) {
            throw new InvalidArgumentException('Audit event type must be between 1 and 100 characters.');
        }

        if (! in_array($severity, AuditEvent::ALLOWED_SEVERITIES, true)) {
            throw new InvalidArgumentException("Unsupported audit severity [{$severity}].");
        }

        $actorType = trim($actorType);
        if ($actorType === '' || strlen($actorType) > 50) {
            throw new InvalidArgumentException('Audit actor_type must be between 1 and 50 characters.');
        }

        $event = new AuditEvent();
        $event->research_agent_id = $agent?->id;
        $event->event_type = $eventType;
        $event->severity = $severity;
        $event->actor_type = $actorType;
        $event->actor_identifier = $actorIdentifier;
        $event->subject_type = $subjectType;
        $event->subject_identifier = $subjectIdentifier;
        $event->correlation_id = $correlationId;
        $event->context = $context;
        $event->occurred_at = now();
        $event->save();

        return $event;
    }

    /**
     * @return Collection<int, AuditEvent>
     */
    public function recent(int $limit = 50): Collection
    {
        $bounded = max(1, min($limit, 500));

        return AuditEvent::query()
            ->with('researchAgent')
            ->orderByDesc('occurred_at')
            ->orderByDesc('id')
            ->limit($bounded)
            ->get();
    }
}
