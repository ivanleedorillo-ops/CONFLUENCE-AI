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
    | Research Storage Root (Portable Default with Existing E:\CONFLUENCE-DATA Compatibility)
    |--------------------------------------------------------------------------
    */
    'data_root' => ($envDataRoot = trim((string) env('CONFLUENCE_DATA_ROOT', ''))) !== ''
        ? $envDataRoot
        : ((PHP_OS_FAMILY === 'Windows' && is_dir('E:\\CONFLUENCE-DATA'))
            ? 'E:\\CONFLUENCE-DATA'
            : dirname(base_path()).DIRECTORY_SEPARATOR.'data'),

    /*
    |--------------------------------------------------------------------------
    | Python Research Engine Paths (Cross-Platform Portable Detection)
    |--------------------------------------------------------------------------
    */
    'repo_root' => dirname(base_path()),
    'python_bin' => ($envPythonBin = trim((string) env('CONFLUENCE_PYTHON_BIN', ''))) !== ''
        ? $envPythonBin
        : (PHP_OS_FAMILY === 'Windows'
            ? dirname(base_path()).DIRECTORY_SEPARATOR.'.venv'.DIRECTORY_SEPARATOR.'Scripts'.DIRECTORY_SEPARATOR.'python.exe'
            : dirname(base_path()).DIRECTORY_SEPARATOR.'.venv'.DIRECTORY_SEPARATOR.'bin'.DIRECTORY_SEPARATOR.'python'),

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
        'model' => env('NVIDIA_NIM_MODEL', 'qwen/qwen4-35b-a3b'),
        'api_key' => env('NVIDIA_NIM_API_KEY'),
        'timeout_seconds' => (int) env('NVIDIA_NIM_TIMEOUT_SECONDS', 30),
        'research_timeout_seconds' => (int) env('NVIDIA_NIM_RESEARCH_TIMEOUT_SECONDS', 120),
        'experiment_deadline_seconds' => (int) env('CONFLUENCE_EXPERIMENT_DEADLINE_SECONDS', 660),
        'max_completion_tokens' => (int) env('NVIDIA_NIM_MAX_COMPLETION_TOKENS', 2048),
        'reasoning_mode' => env('NVIDIA_NIM_REASONING_MODE', 'auto'),
        'max_retries' => (int) env('NVIDIA_NIM_MAX_RETRIES', 3),
        'daily_request_budget' => (int) env('NVIDIA_NIM_DAILY_REQUEST_BUDGET', 200),
        'daily_token_budget' => (int) env('NVIDIA_NIM_DAILY_TOKEN_BUDGET', 250000),
        'supported_models' => [
            'qwen/qwen4-35b-a3b',
            'nvidia/nemotron-3.5-lightning-30b-a3b',
            'nvidia/nemotron-3.5-super-vl-120b-a12b',
            'moonshotai/kimi-k3.1-pro',
            'minimaxai/minimax-m3.1-flash',
            'z-ai/glm-5.3-flash',
        ],
    ],
];
