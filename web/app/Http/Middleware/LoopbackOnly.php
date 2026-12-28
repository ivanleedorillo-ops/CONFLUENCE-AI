<?php

namespace App\Http\Middleware;

use Closure;
use Illuminate\Http\Request;

final class LoopbackOnly
{
    public function handle(Request $request, Closure $next)
    {
        abort_unless(in_array($request->server('REMOTE_ADDR'), ['127.0.0.1', '::1'], true)
            && in_array($request->getHost(), ['localhost', '127.0.0.1', '[::1]'], true), 403);

        return $next($request);
    }
}
