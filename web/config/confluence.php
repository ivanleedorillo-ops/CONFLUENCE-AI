<?php

return [
    /*
    |--------------------------------------------------------------------------
    | CONFLUENCE AI Research Mode Invariant
    |--------------------------------------------------------------------------
    |
    | V1 is strictly a local-first historical research and simulation platform.
    | Live order execution and broker trading are permanently disabled.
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
    | Optional NVIDIA NIM Configuration (Never store secrets in DB/JSON)
    |--------------------------------------------------------------------------
    */
    'nvidia_nim' => [
        'enabled' => (bool) env('NVIDIA_NIM_ENABLED', false),
        'base_url' => env('NVIDIA_NIM_BASE_URL', 'https://integrate.api.nvidia.com/v1'),
        'model' => env('NVIDIA_NIM_MODEL', 'meta/llama-3.1-70b-instruct'),
        'api_key' => env('NVIDIA_NIM_API_KEY'),
    ],
];
