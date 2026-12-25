import React from 'react';
import { createRoot } from 'react-dom/client';
import { createInertiaApp } from '@inertiajs/react';
import Dashboard from './Pages/Dashboard';

createInertiaApp({
    title: (title) => `${title} | CONFLUENCE AI`,
    resolve: () => Dashboard,
    setup({ el, App, props }) {
        createRoot(el).render(
            <React.StrictMode>
                <App {...props} />
            </React.StrictMode>
        );
    },
});
