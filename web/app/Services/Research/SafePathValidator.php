<?php

namespace App\Services\Research;

use InvalidArgumentException;

class SafePathValidator
{
    public function dataRoot(): string
    {
        $root = (string) config('confluence.data_root', base_path('../data'));
        if (trim($root) === '') {
            throw new InvalidArgumentException('Research data_root configuration cannot be empty.');
        }

        return $this->normalizePath($root);
    }

    /**
     * Validate that a path contains no traversal/scheme tricks and resolves inside data_root.
     */
    public function assertSafePathWithinRoot(string $path): string
    {
        $trimmed = trim($path);
        if ($trimmed === '') {
            throw new InvalidArgumentException('Storage path cannot be empty.');
        }

        if (str_contains($trimmed, "\0")) {
            throw new InvalidArgumentException('Storage path contains forbidden null byte.');
        }

        if (preg_match('/^[a-zA-Z][a-zA-Z0-9+\-.]*:\/\//', $trimmed) === 1) {
            throw new InvalidArgumentException('URI schemes are not permitted in storage paths.');
        }

        if (str_starts_with($trimmed, '\\\\') || str_starts_with($trimmed, '//')) {
            throw new InvalidArgumentException('Network UNC paths are not permitted in storage paths.');
        }

        $segments = preg_split('/[\/\\\\]+/', $trimmed) ?: [];
        if (in_array('..', $segments, true)) {
            throw new InvalidArgumentException('Directory traversal segments (..) are not permitted.');
        }

        $rootNormalized = $this->dataRoot();
        $rootReal = realpath($rootNormalized);
        $effectiveRoot = $rootReal !== false ? $this->normalizePath($rootReal) : $rootNormalized;

        $candidate = $this->normalizePath($trimmed);
        $candidateReal = realpath($trimmed);
        if ($candidateReal !== false) {
            $candidate = $this->normalizePath($candidateReal);
        }

        if (! $this->isWithinRoot($candidate, $effectiveRoot)) {
            throw new InvalidArgumentException(
                "Storage path must reside strictly within configured research data root [{$effectiveRoot}]."
            );
        }

        return $candidate;
    }

    /**
     * Validate that a path exists as a readable regular file strictly inside data_root.
     */
    public function assertExistingFileWithinRoot(string $path): string
    {
        $normalized = $this->assertSafePathWithinRoot($path);

        $real = realpath($normalized);
        if ($real === false || ! is_file($real) || ! is_readable($real)) {
            throw new InvalidArgumentException("Research artifact file does not exist or is not readable: {$normalized}");
        }

        // Re-check resolved realpath against root to defeat symlinks escaping data_root.
        return $this->assertSafePathWithinRoot($real);
    }

    private function normalizePath(string $path): string
    {
        $sep = DIRECTORY_SEPARATOR;
        $replaced = str_replace(['/', '\\'], $sep, $path);
        $escapedSep = preg_quote($sep, '/');
        $collapsed = preg_replace('/'.$escapedSep.'+/', $sep, $replaced) ?? $replaced;

        if ($collapsed === $sep) {
            return $sep;
        }

        return rtrim($collapsed, $sep);
    }

    private function isWithinRoot(string $candidate, string $root): bool
    {
        $sep = DIRECTORY_SEPARATOR;
        $isWindows = PHP_OS_FAMILY === 'Windows' || preg_match('/^[A-Za-z]:\\\\/', $root) === 1;
        $candCompare = $isWindows ? strtolower($candidate) : $candidate;
        $rootCompare = $isWindows ? strtolower($root) : $root;

        if ($candCompare === $rootCompare) {
            return false;
        }

        return str_starts_with($candCompare, $rootCompare.$sep);
    }
}
