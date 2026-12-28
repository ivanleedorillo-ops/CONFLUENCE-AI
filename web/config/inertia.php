<?php

return [
    'ssr' => [
        'enabled' => (bool) env('INERTIA_SSR_ENABLED', false),
        'url' => env('INERTIA_SSR_URL', 'http://127.0.0.1:13714'),
    ],

    /*
    |--------------------------------------------------------------------------
    | Pages (Case-Sensitive Linux/CI Compatibility)
    |--------------------------------------------------------------------------
    |
    | CONFLUENCE AI stores Inertia React pages in `resources/js/Pages`.
    | Explicit configuration ensures `assertInertia` resolves page components
    | identically on both Windows NTFS and case-sensitive Linux filesystems.
    |
    */
    'pages' => [
        'ensure_pages_exist' => false,
        'paths' => [
            resource_path('js/Pages'),
        ],
        'extensions' => [
            'js',
            'jsx',
            'ts',
            'tsx',
        ],
    ],

    'testing' => [
        'ensure_pages_exist' => true,
    ],
];
