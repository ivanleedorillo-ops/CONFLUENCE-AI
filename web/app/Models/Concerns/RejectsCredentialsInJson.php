<?php

namespace App\Models\Concerns;

use InvalidArgumentException;

trait RejectsCredentialsInJson
{
    /**
     * Boot the credential-rejection guard on model saving.
     */
    protected static function bootRejectsCredentialsInJson(): void
    {
        static::saving(function ($model): void {
            foreach ($model->guardedJsonAttributes() as $attribute) {
                $value = $model->getAttribute($attribute);

                if (is_array($value)) {
                    self::assertNoCredentialsInArray($value, $attribute);
                }
            }
        });
    }

    /**
     * List JSON-cast attributes that must never contain credentials or secrets.
     *
     * @return list<string>
     */
    protected function guardedJsonAttributes(): array
    {
        return [];
    }

    /**
     * Recursively inspect an array for forbidden secret keys or credential values.
     *
     * @param  array<mixed>  $data
     */
    private static function assertNoCredentialsInArray(array $data, string $path): void
    {
        $allowedTokenMetricKeys = [
            'max_tokens',
            'prompt_tokens',
            'completion_tokens',
            'total_tokens',
            'token_count',
            'input_tokens',
            'output_tokens',
        ];

        $forbiddenKeyPatterns = [
            '/(^|_)password($|_)/i',
            '/(^|_)passwd($|_)/i',
            '/(^|_)secret($|_)/i',
            '/(^|_)api_?key($|_)/i',
            '/(^|_)private_?key($|_)/i',
            '/(^|_)access_?key($|_)/i',
            '/(^|_)access_?token($|_)/i',
            '/(^|_)refresh_?token($|_)/i',
            '/(^|_)auth_?token($|_)/i',
            '/(^|_)bearer_?token($|_)/i',
            '/^token$/i',
            '/(^|_)credential(s)?($|_)/i',
            '/^authorization$/i',
        ];

        $forbiddenValuePatterns = [
            '/^nvapi-[A-Za-z0-9_\-]{8,}/',
            '/^sk-[A-Za-z0-9_\-]{12,}/',
            '/^ghp_[A-Za-z0-9]{16,}/',
            '/^Bearer\s+\S+/i',
            '/-----BEGIN\s+[A-Z ]*PRIVATE KEY-----/',
            '/^[a-z][a-z0-9+\-.]*:\/\/[^\/\s:@]+:[^\/\s@]+@/i',
        ];

        foreach ($data as $key => $value) {
            $keyString = (string) $key;
            $currentPath = "{$path}.{$keyString}";

            if (is_string($key)) {
                $normalizedKey = strtolower($key);

                if (! in_array($normalizedKey, $allowedTokenMetricKeys, true)) {
                    foreach ($forbiddenKeyPatterns as $pattern) {
                        if (preg_match($pattern, $key) === 1) {
                            throw new InvalidArgumentException(
                                "Refusing to store potential credential key [{$currentPath}] in JSON column."
                            );
                        }
                    }
                }
            }

            if (is_array($value)) {
                self::assertNoCredentialsInArray($value, $currentPath);
            } elseif (is_string($value)) {
                foreach ($forbiddenValuePatterns as $pattern) {
                    if (preg_match($pattern, trim($value)) === 1) {
                        throw new InvalidArgumentException(
                            "Refusing to store potential secret value at [{$currentPath}] in JSON column."
                        );
                    }
                }
            }
        }
    }
}
