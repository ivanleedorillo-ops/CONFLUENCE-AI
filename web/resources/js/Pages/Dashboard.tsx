import React from 'react';
import { Head } from '@inertiajs/react';

const modules = [
    {
        title: 'Market Intelligence',
        description: 'Historical XAUUSD and EURUSD data',
        status: 'Awaiting integration',
    },
    {
        title: 'AI Research Agents',
        description: 'NVIDIA-powered market analysis',
        status: 'Not connected',
    },
    {
        title: 'Backtesting Engine',
        description: 'Deterministic simulated trade experiments',
        status: 'Not connected',
    },
    {
        title: 'Research Memory',
        description: 'Strategies, evidence, and experiment history',
        status: 'Not connected',
    },
];

export default function Dashboard() {
    return (
        <>
            <Head title="Control Center" />
            <div className="min-h-screen bg-slate-950 text-slate-100">
                <header className="border-b border-slate-800 px-6 py-5">
                    <div className="mx-auto flex max-w-6xl items-center justify-between">
                        <div>
                            <div className="text-xl font-bold tracking-wide">
                                CONFLUENCE <span className="text-cyan-400">AI</span>
                            </div>
                            <div className="text-xs text-slate-400">
                                Imagine. Plan. Build.
                            </div>
                        </div>
                        <span className="rounded-full border border-cyan-800 bg-cyan-950 px-3 py-1 text-xs text-cyan-300">
                            LOCAL RESEARCH MODE
                        </span>
                    </div>
                </header>

                <main className="mx-auto max-w-6xl px-6 py-12">
                    <p className="mb-3 text-sm font-semibold uppercase tracking-widest text-cyan-400">
                        Autonomous Market Intelligence
                    </p>

                    <h1 className="text-4xl font-bold">
                        Control Center
                    </h1>

                    <p className="mt-4 max-w-2xl text-slate-400">
                        Your workspace for historical market research,
                        multi-agent analysis, strategy testing, and
                        evidence-based experimentation.
                    </p>

                    <div className="mt-10 grid gap-4 sm:grid-cols-3">
                        {[
                            ['Trading mode', 'Simulation only'],
                            ['Live orders', 'Disabled'],
                            ['System phase', 'Foundation'],
                        ].map(([label, value]) => (
                            <div key={label} className="rounded-xl border border-slate-800 bg-slate-900 p-5">
                                <p className="text-sm text-slate-400">{label}</p>
                                <p className="mt-2 text-xl font-semibold">{value}</p>
                            </div>
                        ))}
                    </div>

                    <h2 className="mt-12 mb-5 text-2xl font-semibold">
                        Research Modules
                    </h2>

                    <div className="grid gap-5 md:grid-cols-2">
                        {modules.map((module) => (
                            <section key={module.title} className="rounded-xl border border-slate-800 bg-slate-900 p-6">
                                <h3 className="text-lg font-semibold">
                                    {module.title}
                                </h3>
                                <p className="mt-2 text-sm text-slate-400">
                                    {module.description}
                                </p>
                                <p className="mt-6 text-xs font-medium text-amber-300">
                                    {module.status}
                                </p>
                            </section>
                        ))}
                    </div>

                    <footer className="mt-12 border-t border-slate-800 pt-6 text-sm text-slate-500">
                        CONFLUENCE AI — Foundation Preview.
                        No real market results or trading signals are displayed.
                    </footer>
                </main>
            </div>
        </>
    );
}
