/**
 * Crisp 24x24 vector icon set for Semagist Notion + GoodNotes block editor.
 * Shared cleanly across both web and Chrome extension bundles with zero extra deps.
 */
import React from 'react';

export interface NbIconProps extends React.SVGProps<SVGSVGElement> {
  size?: number;
  strokeWidth?: number;
}

const BaseSvg: React.FC<NbIconProps> = ({
  size = 15,
  strokeWidth = 1.85,
  children,
  ...rest
}) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
    {...rest}
  >
    {children}
  </svg>
);

export const NbIconText: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <path d="M5 6h14" />
    <path d="M12 6v13" />
    <path d="M9 19h6" />
  </BaseSvg>
);

export const NbIconH1: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <path d="M4 12h8" />
    <path d="M4 18V6" />
    <path d="M12 18V6" />
    <path d="m17 12 3-2v8" />
  </BaseSvg>
);

export const NbIconH2: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <path d="M4 12h8" />
    <path d="M4 18V6" />
    <path d="M12 18V6" />
    <path d="M21 18h-4c0-4 4-3 4-6 0-1.5-2-2.5-4-1" />
  </BaseSvg>
);

export const NbIconH3: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <path d="M4 12h8" />
    <path d="M4 18V6" />
    <path d="M12 18V6" />
    <path d="M17.5 10.5c1.7-1 3.5 0 3.5 1.5a2 2 0 0 1-2 2" />
    <path d="M17 17.5c2 1.5 4 .3 4-1.5a2 2 0 0 0-2-2" />
  </BaseSvg>
);

export const NbIconBulletList: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <line x1="9" y1="6" x2="20" y2="6" />
    <line x1="9" y1="12" x2="20" y2="12" />
    <line x1="9" y1="18" x2="20" y2="18" />
    <circle cx="4.5" cy="6" r="1.2" fill="currentColor" stroke="none" />
    <circle cx="4.5" cy="12" r="1.2" fill="currentColor" stroke="none" />
    <circle cx="4.5" cy="18" r="1.2" fill="currentColor" stroke="none" />
  </BaseSvg>
);

export const NbIconNumberedList: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <line x1="10" y1="6" x2="21" y2="6" />
    <line x1="10" y1="12" x2="21" y2="12" />
    <line x1="10" y1="18" x2="21" y2="18" />
    <path d="M4 6h1v4" />
    <path d="M4 10h2" />
    <path d="M6 18H4c0-1 2-2 2-3s-1-1.5-2-1" />
  </BaseSvg>
);

export const NbIconTodo: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <rect x="3.5" y="4.5" width="17" height="15" rx="3.5" />
    <path d="m8.5 12.2 2.4 2.4 4.8-5.1" />
  </BaseSvg>
);

export const NbIconQuote: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <path d="M3 21c3 0 7-1 7-8V5c0-1.25-.756-2.017-2-2H4c-1.25 0-2 .75-2 1.972V11c0 1.25.75 2 2 2 1 0 1 0 1 1v1c0 1-1 2-2 2s-1 .008-1 1.031V20c0 1 0 1 1 1z" />
    <path d="M15 21c3 0 7-1 7-8V5c0-1.25-.757-2.017-2-2h-4c-1.25 0-2 .75-2 1.972V11c0 1.25.75 2 2 2h.75c0 2.25.25 4-2.75 4v3c0 1 0 1 1 1z" />
  </BaseSvg>
);

export const NbIconCallout: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <path d="M9 18h6" />
    <path d="M10 21h4" />
    <path d="M12 3a6 6 0 0 0-4.2 10.2c.6.6 1.2 1.4 1.2 2.3v.5h6v-.5c0-.9.6-1.7 1.2-2.3A6 6 0 0 0 12 3z" />
  </BaseSvg>
);

export const NbIconCode: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <polyline points="16 18 22 12 16 6" />
    <polyline points="8 6 2 12 8 18" />
  </BaseSvg>
);

export const NbIconMath: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <path d="M18 5H7l6 7-6 7h11" />
  </BaseSvg>
);

export const NbIconImage: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <rect x="3" y="4" width="18" height="16" rx="2.5" />
    <circle cx="8.5" cy="9.5" r="1.5" />
    <path d="m21 15-4.5-4.5L7 20" />
  </BaseSvg>
);

export const NbIconSketch: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <path d="m12 19 7-7 3 3-7 7-3-3z" />
    <path d="m18 13-1.5-7.5L2 2l3.5 14.5L13 18l5-5z" />
    <path d="m2 2 7.586 7.586" />
    <circle cx="11" cy="11" r="1.6" />
  </BaseSvg>
);

export const NbIconDivider: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <line x1="4" y1="12" x2="20" y2="12" />
    <line x1="8" y1="7" x2="16" y2="7" strokeOpacity="0.45" />
    <line x1="8" y1="17" x2="16" y2="17" strokeOpacity="0.45" />
  </BaseSvg>
);

export const NbIconPalette: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <circle cx="13.5" cy="6.5" r="0.8" fill="currentColor" stroke="none" />
    <circle cx="17.5" cy="10.5" r="0.8" fill="currentColor" stroke="none" />
    <circle cx="8.5" cy="7.5" r="0.8" fill="currentColor" stroke="none" />
    <circle cx="6.5" cy="12.5" r="0.8" fill="currentColor" stroke="none" />
    <path d="M12 2C6.5 2 2 6.5 2 12s4.5 10 10 10c.93 0 1.65-.75 1.65-1.67 0-.43-.17-.83-.44-1.12-.29-.3-.44-.7-.44-1.13 0-.92.74-1.67 1.67-1.67H16a6 6 0 0 0 6-6c0-4.96-4.48-9-10-9z" />
  </BaseSvg>
);

export const NbIconArrowUp: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <path d="m18 15-6-6-6 6" />
  </BaseSvg>
);

export const NbIconTrash: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <path d="M3 6h18" />
    <path d="M8 6V4h8v2" />
    <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6" />
    <line x1="10" y1="11" x2="10" y2="17" />
    <line x1="14" y1="11" x2="14" y2="17" />
  </BaseSvg>
);

export const NbIconEraser: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <path d="m7 21-4.3-4.3c-1-1-1-2.5 0-3.4l9.6-9.6c1-1 2.5-1 3.4 0l5.6 5.6c1 1 1 2.5 0 3.4L13 21" />
    <path d="M22 21H7" />
    <path d="m5 11 9 9" />
  </BaseSvg>
);

export const NbIconUndo: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <path d="M9 14 4 9l5-5" />
    <path d="M4 9h10.5a5.5 5.5 0 0 1 5.5 5.5a5.5 5.5 0 0 1-5.5 5.5H11" />
  </BaseSvg>
);

export const NbIconGrid: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <rect x="3" y="3" width="18" height="18" rx="2" />
    <path d="M3 9h18" />
    <path d="M3 15h18" />
    <path d="M9 3v18" />
    <path d="M15 3v18" />
  </BaseSvg>
);

export const NbIconDots: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <circle cx="6.5" cy="6.5" r="1.1" fill="currentColor" stroke="none" />
    <circle cx="12" cy="6.5" r="1.1" fill="currentColor" stroke="none" />
    <circle cx="17.5" cy="6.5" r="1.1" fill="currentColor" stroke="none" />
    <circle cx="6.5" cy="12" r="1.1" fill="currentColor" stroke="none" />
    <circle cx="12" cy="12" r="1.1" fill="currentColor" stroke="none" />
    <circle cx="17.5" cy="12" r="1.1" fill="currentColor" stroke="none" />
    <circle cx="6.5" cy="17.5" r="1.1" fill="currentColor" stroke="none" />
    <circle cx="12" cy="17.5" r="1.1" fill="currentColor" stroke="none" />
    <circle cx="17.5" cy="17.5" r="1.1" fill="currentColor" stroke="none" />
  </BaseSvg>
);

export const NbIconPlain: React.FC<NbIconProps> = (p) => (
  <BaseSvg {...p}>
    <rect x="4" y="4" width="16" height="16" rx="2.5" />
  </BaseSvg>
);
