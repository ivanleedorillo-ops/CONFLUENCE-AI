import React from 'react';

export interface IconProps {
    className?: string;
    size?: number;
}

const Base = ({
    size = 18,
    className = '',
    children,
}: IconProps & { children: React.ReactNode }) => (
    <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.75"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
        className={`shrink-0 ${className}`}
    >
        {children}
    </svg>
);

export const IconDashboard = (p: IconProps) => (
    <Base {...p}>
        <rect x="3" y="3" width="7" height="9" rx="1.5" />
        <rect x="14" y="3" width="7" height="5" rx="1.5" />
        <rect x="14" y="12" width="7" height="9" rx="1.5" />
        <rect x="3" y="16" width="7" height="5" rx="1.5" />
    </Base>
);

export const IconCandles = (p: IconProps) => (
    <Base {...p}>
        <path d="M7 4v3m0 8v5" />
        <rect x="5" y="7" width="4" height="8" rx="1" />
        <path d="M17 3v5m0 7v6" />
        <rect x="15" y="8" width="4" height="7" rx="1" />
    </Base>
);

export const IconLayers = (p: IconProps) => (
    <Base {...p}>
        <path d="M12 3 3 8l9 5 9-5-9-5Z" />
        <path d="m3 12 9 5 9-5" />
        <path d="m3 16 9 5 9-5" />
    </Base>
);

export const IconBook = (p: IconProps) => (
    <Base {...p}>
        <path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v17H6.5A2.5 2.5 0 0 0 4 22V5.5Z" />
        <path d="M8 7h8M8 11h6" />
    </Base>
);

export const IconUsers = (p: IconProps) => (
    <Base {...p}>
        <circle cx="9" cy="8" r="3.5" />
        <path d="M3 19.5a6 6 0 0 1 12 0" />
        <circle cx="17.5" cy="9.5" r="2.5" />
        <path d="M16.5 19.5a4.5 4.5 0 0 1 4.5-4.5" />
    </Base>
);

export const IconBrain = (p: IconProps) => (
    <Base {...p}>
        <path d="M12 5a3 3 0 0 0-5.4-1.8A3 3 0 0 0 4 8a3 3 0 0 0 1 5.6A3 3 0 0 0 8 19a3 3 0 0 0 4-1" />
        <path d="M12 5a3 3 0 0 1 5.4-1.8A3 3 0 0 1 20 8a3 3 0 0 1-1 5.6A3 3 0 0 1 16 19a3 3 0 0 1-4-1" />
        <path d="M12 5v14" />
    </Base>
);

export const IconFlask = (p: IconProps) => (
    <Base {...p}>
        <path d="M9 3h6M10 3v5.6L4.6 18.2A2 2 0 0 0 6.3 21h11.4a2 2 0 0 0 1.7-2.8L14 8.6V3" />
        <path d="M7.5 15h9" />
    </Base>
);

export const IconLineChart = (p: IconProps) => (
    <Base {...p}>
        <path d="M3 3v18h18" />
        <path d="m7 15 4-4 3 3 6-7" />
    </Base>
);

export const IconCompass = (p: IconProps) => (
    <Base {...p}>
        <circle cx="12" cy="12" r="9" />
        <polygon points="15.5 8.5 13.5 13.5 8.5 15.5 10.5 10.5 15.5 8.5" />
    </Base>
);

export const IconDatabase = (p: IconProps) => (
    <Base {...p}>
        <ellipse cx="12" cy="5" rx="8" ry="3" />
        <path d="M4 5v7c0 1.66 3.58 3 8 3s8-1.34 8-3V5" />
        <path d="M4 12v7c0 1.66 3.58 3 8 3s8-1.34 8-3v-7" />
    </Base>
);

export const IconShield = (p: IconProps) => (
    <Base {...p}>
        <path d="M12 3 4 6v6c0 5 3.4 8.5 8 10 4.6-1.5 8-5 8-10V6l-8-3Z" />
        <path d="M12 8v4m0 4h.01" />
    </Base>
);

export const IconActivity = (p: IconProps) => (
    <Base {...p}>
        <path d="M3 12h4l2.5-7 5 14 2.5-7H21" />
    </Base>
);

export const IconFileText = (p: IconProps) => (
    <Base {...p}>
        <path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9l-6-6Z" />
        <path d="M14 3v6h6M8 13h8M8 17h5" />
    </Base>
);

export const IconSettings = (p: IconProps) => (
    <Base {...p}>
        <circle cx="12" cy="12" r="3" />
        <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z" />
    </Base>
);

export const IconSearch = (p: IconProps) => (
    <Base {...p}>
        <circle cx="11" cy="11" r="7" />
        <path d="m20 20-3.5-3.5" />
    </Base>
);

export const IconSun = (p: IconProps) => (
    <Base {...p}>
        <circle cx="12" cy="12" r="4" />
        <path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2M4.93 19.07l1.41-1.41m11.32-11.32 1.41-1.41" />
    </Base>
);

export const IconMoon = (p: IconProps) => (
    <Base {...p}>
        <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z" />
    </Base>
);

export const IconBell = (p: IconProps) => (
    <Base {...p}>
        <path d="M18 8a6 6 0 1 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
        <path d="M13.73 21a2 2 0 0 1-3.46 0" />
    </Base>
);

export const IconMenu = (p: IconProps) => (
    <Base {...p}>
        <path d="M4 7h16M4 12h16M4 17h16" />
    </Base>
);

export const IconX = (p: IconProps) => (
    <Base {...p}>
        <path d="M18 6 6 18M6 6l12 12" />
    </Base>
);

export const IconChevronDown = (p: IconProps) => (
    <Base {...p}>
        <path d="m6 9 6 6 6-6" />
    </Base>
);

export const IconChevronRight = (p: IconProps) => (
    <Base {...p}>
        <path d="m9 18 6-6-6-6" />
    </Base>
);

export const IconPanelCollapse = (p: IconProps) => (
    <Base {...p}>
        <rect x="3" y="4" width="18" height="16" rx="2" />
        <path d="M9 4v16M15 9l-3 3 3 3" />
    </Base>
);

export const IconPanelExpand = (p: IconProps) => (
    <Base {...p}>
        <rect x="3" y="4" width="18" height="16" rx="2" />
        <path d="M9 4v16M13 9l3 3-3 3" />
    </Base>
);

export const IconCheck = (p: IconProps) => (
    <Base {...p}>
        <circle cx="12" cy="12" r="9" />
        <path d="m9 12 2 2 4-4" />
    </Base>
);

export const IconAlert = (p: IconProps) => (
    <Base {...p}>
        <path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0Z" />
        <path d="M12 9v4m0 4h.01" />
    </Base>
);

export const IconOctagonStop = (p: IconProps) => (
    <Base {...p}>
        <polygon points="7.86 2 16.14 2 22 7.86 22 16.14 16.14 22 7.86 22 2 16.14 2 7.86 7.86 2" />
        <path d="M12 8v4m0 4h.01" />
    </Base>
);

export const IconHelp = (p: IconProps) => (
    <Base {...p}>
        <circle cx="12" cy="12" r="9" />
        <path d="M9.5 9.5a2.5 2.5 0 0 1 4.8.8c0 1.7-2.3 2.2-2.3 3.7" />
        <path d="M12 17.5h.01" />
    </Base>
);

export const IconLock = (p: IconProps) => (
    <Base {...p}>
        <rect x="5" y="11" width="14" height="10" rx="2" />
        <path d="M8 11V7a4 4 0 0 1 8 0v4" />
    </Base>
);

export const IconClock = (p: IconProps) => (
    <Base {...p}>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 2" />
    </Base>
);

export const IconRefresh = (p: IconProps) => (
    <Base {...p}>
        <path d="M21 12a9 9 0 1 1-2.64-6.36L21 8" />
        <path d="M21 3v5h-5" />
    </Base>
);

export const IconCopy = (p: IconProps) => (
    <Base {...p}>
        <rect x="9" y="9" width="11" height="11" rx="2" />
        <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
    </Base>
);

export const IconDownload = (p: IconProps) => (
    <Base {...p}>
        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
        <path d="m7 10 5 5 5-5M12 15V3" />
    </Base>
);

export const IconMaximize = (p: IconProps) => (
    <Base {...p}>
        <path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7" />
    </Base>
);
