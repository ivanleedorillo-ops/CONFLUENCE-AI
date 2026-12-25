<?php

namespace App\Services\Research;

use App\Models\ResearchAgent;
use DomainException;
use Illuminate\Support\Facades\DB;
use InvalidArgumentException;

class ResearchAgentRegistry
{
    public const ALLOWED_ROLES = [
        'market_analyst',
        'strategy_researcher',
        'risk_analyst',
        'backtest_reviewer',
        'research_coordinator',
    ];

    public function __construct(
        private readonly AuditEventService $audit,
    ) {
    }

    /**
     * Register a new research agent without storing credentials in JSON configuration.
     *
     * @param  array<string, mixed>  $input
     */
    public function register(array $input, ?string $correlationId = null): ResearchAgent
    {
        $name = trim((string) ($input['name'] ?? ''));
        if ($name === '' || strlen($name) > 100) {
            throw new InvalidArgumentException('Research agent name must be between 1 and 100 characters.');
        }

        if (ResearchAgent::query()->where('name', $name)->exists()) {
            throw new DomainException("Research agent [{$name}] is already registered.");
        }

        $role = strtolower(trim((string) ($input['role'] ?? '')));
        if (! in_array($role, self::ALLOWED_ROLES, true)) {
            throw new InvalidArgumentException(
                "Unsupported research agent role [{$role}]. Allowed: ".implode(', ', self::ALLOWED_ROLES)
            );
        }

        $status = (string) ($input['status'] ?? ResearchAgent::STATUS_INACTIVE);
        if (! in_array($status, ResearchAgent::ALLOWED_STATUSES, true)) {
            throw new InvalidArgumentException("Unsupported agent status [{$status}].");
        }

        $configuration = $input['configuration'] ?? null;
        if ($configuration !== null && ! is_array($configuration)) {
            throw new InvalidArgumentException('Agent configuration must be an array or null.');
        }

        return DB::transaction(function () use ($name, $role, $status, $input, $configuration, $correlationId): ResearchAgent {
            $agent = new ResearchAgent();
            $agent->name = $name;
            $agent->role = $role;
            $agent->provider = isset($input['provider']) ? trim((string) $input['provider']) ?: null : null;
            $agent->model = isset($input['model']) ? trim((string) $input['model']) ?: null : null;
            $agent->status = $status;
            $agent->configuration = $configuration;
            $agent->last_active_at = $status === ResearchAgent::STATUS_ACTIVE ? now() : null;
            $agent->save();

            $this->audit->record(
                eventType: AuditEventService::EVENT_AGENT_REGISTERED,
                context: [
                    'name' => $agent->name,
                    'role' => $agent->role,
                    'provider' => $agent->provider,
                    'model' => $agent->model,
                    'status' => $agent->status,
                ],
                subjectType: ResearchAgent::class,
                subjectIdentifier: $agent->uuid,
                agent: $agent,
                correlationId: $correlationId,
            );

            return $agent;
        });
    }

    public function transitionStatus(
        ResearchAgent $agent,
        string $newStatus,
        ?string $correlationId = null
    ): ResearchAgent {
        if (! in_array($newStatus, ResearchAgent::ALLOWED_STATUSES, true)) {
            throw new InvalidArgumentException("Unsupported agent status [{$newStatus}].");
        }

        $previousStatus = $agent->status;
        if ($previousStatus === $newStatus) {
            return $agent;
        }

        return DB::transaction(function () use ($agent, $previousStatus, $newStatus, $correlationId): ResearchAgent {
            $agent->status = $newStatus;
            if ($newStatus === ResearchAgent::STATUS_ACTIVE) {
                $agent->last_active_at = now();
            }
            $agent->save();

            $this->audit->record(
                eventType: AuditEventService::EVENT_AGENT_STATUS_CHANGED,
                context: [
                    'name' => $agent->name,
                    'from' => $previousStatus,
                    'to' => $newStatus,
                ],
                subjectType: ResearchAgent::class,
                subjectIdentifier: $agent->uuid,
                agent: $agent,
                correlationId: $correlationId,
            );

            return $agent;
        });
    }
}
