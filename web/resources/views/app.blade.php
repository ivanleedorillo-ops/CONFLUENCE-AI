<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="theme-color" content="#faf9f3">
    <title inertia>CONFLUENCE AI</title>
    <link rel="icon" href="/brand/favicon.svg" type="image/svg+xml" sizes="any">
    <link rel="preload" href="/fonts/newsreader-latin-500-normal.woff2" as="font" type="font/woff2" crossorigin>
    <link rel="preload" href="/fonts/newsreader-latin-500-italic.woff2" as="font" type="font/woff2" crossorigin>
    <link rel="preload" href="/fonts/dm-sans-latin-wght-normal.woff2" as="font" type="font/woff2" crossorigin>
    <script>
        try {
            var savedTheme = localStorage.getItem('confluence_theme');
            var resolved = (savedTheme === 'dark' || savedTheme === 'light') ? savedTheme : 'light';
            document.documentElement.dataset.theme = resolved;
            var metaTheme = document.querySelector('meta[name="theme-color"]');
            if (metaTheme) metaTheme.setAttribute('content', resolved === 'dark' ? '#141f1a' : '#faf9f3');
        } catch (e) {
            document.documentElement.dataset.theme = 'light';
        }
    </script>
    @viteReactRefresh
    @vite(['resources/css/app.css', 'resources/js/app.tsx'])
    @inertiaHead
</head>
<body>
    @inertia
</body>
</html>
