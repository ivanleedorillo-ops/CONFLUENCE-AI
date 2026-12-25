import React from 'react';
import { createRoot } from 'react-dom/client';
import { createInertiaApp } from '@inertiajs/react';

type PageModule = { default: React.ComponentType<Record<string, unknown>> };

const pages = import.meta.glob<PageModule>('./Pages/**/*.tsx', { eager: true });

createInertiaApp({
    title: (title) => `${title} | CONFLUENCE AI`,
    resolve: (name) => {
        const match = pages[`./Pages/${name}.tsx`];
        if (!match) {
            throw new Error(`Inertia page not found: ./Pages/${name}.tsx`);
        }
        return match.default;
    },
    setup({ el, App, props }) {
        createRoot(el).render(
            <React.StrictMode>
                <App {...props} />
            </React.StrictMode>
        );
    },
});
