<?php

namespace App\Http\Middleware;

use Illuminate\Http\Request;
use Inertia\Middleware;

class HandleInertiaRequests extends Middleware
{
    protected $rootView = 'app';

    public function share(Request $request): array
    {
        return [
            ...parent::share($request),
            'appName' => 'CONFLUENCE AI',
            'researchOnly' => (bool) config('confluence.research_only', true),
            'flash' => fn () => $request->session()->get('flash'),
        ];
    }
}
