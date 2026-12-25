<?php

return [
    /*
    |--------------------------------------------------------------------------
    | CONFLUENCE AI Research Mode Invariant
    |--------------------------------------------------------------------------
    |
    | V1.1 + V1.2 is strictly a local-first historical research and simulation
    | platform. Real and demo broker order execution are permanently disabled.
    |
    */
    'research_only' => true,

    /*
    |--------------------------------------------------------------------------
    | Research Storage Root (E: Drive)
    |--------------------------------------------------------------------------
    */
    'data_root' => env('CONFLUENCE_DATA_ROOT', 'E:\\CONFLUENCE-DATA'),

    /*
    |--------------------------------------------------------------------------
    | Python Research Engine Paths
    |--------------------------------------------------------------------------
    */
    'repo_root' => dirname(base_path()),
    'python_bin' => env('CONFLUENCE_PYTHON_BIN', dirname(base_path()).DIRECTORY_SEPARATOR.'.venv'.DIRECTORY_SEPARATOR.'Scripts'.DIRECTORY_SEPARATOR.'python.exe'),

    /*
    |--------------------------------------------------------------------------
    | Allowed Research Parameters
    |--------------------------------------------------------------------------
    */
    'allowed_timeframes' => ['M15', 'H1', 'H4', 'D1'],
    'allowed_sources' => ['mt5', 'parquet', 'csv', 'local_archive'],

    /*
    |--------------------------------------------------------------------------
    | AI Provider & Optional NVIDIA NIM Configuration (Never expose API keys!)
    |--------------------------------------------------------------------------
    */
    'ai_provider' => env('CONFLUENCE_AI_PROVIDER', 'local'),
    'background_worker_enabled' => (bool) env('CONFLUENCE_BACKGROUND_WORKER_ENABLED', false),

    'nvidia_nim' => [
        'enabled' => (bool) env('NVIDIA_NIM_ENABLED', false),
        'base_url' => env('NVIDIA_NIM_BASE_URL', 'https://integrate.api.nvidia.com/v1'),
        'model' => env('NVIDIA_NIM_MODEL', 'meta/llama-3.1-70b-instruct'),
        'api_key' => env('NVIDIA_NIM_API_KEY'),
        'timeout_seconds' => (int) env('NVIDIA_NIM_TIMEOUT_SECONDS', 30),
        'max_retries' => (int) env('NVIDIA_NIM_MAX_RETRIES', 3),
        'daily_request_budget' => (int) env('NVIDIA_NIM_DAILY_REQUEST_BUDGET', 200),
        'daily_token_budget' => (int) env('NVIDIA_NIM_DAILY_TOKEN_BUDGET', 250000),
        'supported_models' => [
            'meta/llama-3.1-70b-instruct',
            'meta/llama-3.3-70b-instruct',
            'meta/llama-3.1-8b-instruct',
            'mistralai/mixtral-8x22b-instruct-v0.1',
            'nvidia/llama-3.1-nemotron-70b-instruct',
            'qwen/qwen2.5-72b-instruct',
        ],
    ],
];
