/**
 * Cohesive, elegant SVG Icon System for Semagist.
 *
 * Designed with a consistent 24x24 viewBox, 2px stroke width, rounded caps/joins,
 * and accessible ARIA attributes with optional SVG title element.
 */

import React, { useId } from 'react';

export interface IconProps extends React.SVGProps<SVGSVGElement> {
  size?: number;
  strokeWidth?: number;
  className?: string;
  title?: string;
}

const renderTitleOrAria = (title?: string) => {
  if (title) {
    return {
      role: 'img',
      'aria-label': title,
    };
  }
  return {
    'aria-hidden': 'true' as const,
  };
};

const FOLD_TOP_PATH =
  'M 37.5 4.1 Q 39.6 2.8 41.3 3.7 L 52.6 10.1 Q 53.4 10.6 52.2 11.2 L 14.4 31.1 Q 13.6 31.6 14.2 32.0 L 25.0 39.0 Q 25.9 39.6 25.2 40.2 L 17.8 45.7 Q 17.1 46.2 16.2 45.6 L 10.2 41.5 C 3.5 33.5 3.0 25.9 12.5 19.4 Z';
const FOLD_BOT_PATH =
  'M 26.5 59.9 Q 24.4 61.2 22.7 60.3 L 11.4 53.9 Q 10.6 53.4 11.8 52.8 L 49.6 32.9 Q 50.4 32.4 49.8 32.0 L 39.0 25.0 Q 38.1 24.4 38.8 23.8 L 46.2 18.3 Q 46.9 17.8 47.8 18.4 L 53.8 22.5 C 60.5 30.5 61.0 38.1 51.5 44.6 Z';

export const IconLogo: React.FC<IconProps> = ({ size = 20, className = '', title, ...props }) => {
  const uid = useId();
  const topGradId = `${uid}-sg-top`;
  const botGradId = `${uid}-sg-bot`;
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 64 64"
      fill="none"
      className={className}
      {...renderTitleOrAria(title)}
      {...props}
    >
      {title && <title>{title}</title>}
      <defs>
        <linearGradient id={topGradId} gradientUnits="userSpaceOnUse" x1="53" y1="10" x2="8" y2="44">
          <stop offset="0%" style={{ stopColor: 'var(--brand-mark-top-0, #1D7BE0)' }} />
          <stop offset="55%" style={{ stopColor: 'var(--brand-mark-top-1, #2457CC)' }} />
          <stop offset="100%" style={{ stopColor: 'var(--brand-mark-top-2, #1F4FBF)' }} />
        </linearGradient>
        <linearGradient id={botGradId} gradientUnits="userSpaceOnUse" x1="56" y1="20" x2="12" y2="56">
          <stop offset="0%" style={{ stopColor: 'var(--brand-mark-bot-0, #156AC4)' }} />
          <stop offset="52%" style={{ stopColor: 'var(--brand-mark-bot-1, #0F82AF)' }} />
          <stop offset="100%" style={{ stopColor: 'var(--brand-mark-bot-2, #079A98)' }} />
        </linearGradient>
      </defs>
      <path fill={`url(#${topGradId})`} d={FOLD_TOP_PATH} />
      <path fill={`url(#${botGradId})`} d={FOLD_BOT_PATH} />
    </svg>
  );
};

export const IconHistory: React.FC<IconProps> = ({ size = 16, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" />
    <path d="M3 3v5h5" />
    <path d="M12 7v5l3 2" />
  </svg>
);

export const IconSettings: React.FC<IconProps> = ({ size = 16, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <circle cx="12" cy="12" r="3" />
    <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
  </svg>
);

export const IconSend: React.FC<IconProps> = ({ size = 16, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="m22 2-7 20-4-9-9-4Z" />
    <path d="M22 2 11 13" />
  </svg>
);

export const IconStop: React.FC<IconProps> = ({ size = 16, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="currentColor"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <rect x="6" y="6" width="12" height="12" rx="2.5" />
  </svg>
);

export const IconCopy: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <rect width="14" height="14" x="8" y="8" rx="2" ry="2" />
    <path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" />
  </svg>
);

export const IconCheck: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M20 6 9 17l-5-5" />
  </svg>
);

export const IconBookmark: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z" />
  </svg>
);

export const IconJump: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M7 17 17 7" />
    <path d="M7 7h10v10" />
  </svg>
);

export const IconBookOpen: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z" />
    <path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z" />
  </svg>
);

export const IconPen: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M12 20h9" />
    <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z" />
  </svg>
);

export const IconSun: React.FC<IconProps> = ({ size = 16, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <circle cx="12" cy="12" r="4" />
    <path d="M12 2v2" />
    <path d="M12 20v2" />
    <path d="m4.93 4.93 1.41 1.41" />
    <path d="m17.66 17.66 1.41 1.41" />
    <path d="M2 12h2" />
    <path d="M20 12h2" />
    <path d="m6.34 17.66-1.41 1.41" />
    <path d="m19.07 4.93-1.41 1.41" />
  </svg>
);

export const IconMoon: React.FC<IconProps> = ({ size = 16, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" />
  </svg>
);

export const IconPlus: React.FC<IconProps> = ({ size = 16, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M12 5v14" />
    <path d="M5 12h14" />
  </svg>
);

export const IconArrowDown: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M12 5v14" />
    <path d="m19 12-7 7-7-7" />
  </svg>
);

export const IconChevronDown: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="m6 9 6 6 6-6" />
  </svg>
);

export const IconSparkles: React.FC<IconProps> = ({ size = 16, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="m12 3-1.912 5.813a2 2 0 0 1-1.275 1.275L3 12l5.813 1.912a2 2 0 0 1 1.275 1.275L12 21l1.912-5.813a2 2 0 0 1 1.275-1.275L21 12l-5.813-1.912a2 2 0 0 1-1.275-1.275L12 3Z" />
    <path d="M5 3v4" />
    <path d="M19 17v4" />
    <path d="M3 5h4" />
    <path d="M17 19h4" />
  </svg>
);

export const IconRefresh: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8" />
    <path d="M21 3v5h-5" />
    <path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16" />
    <path d="M8 16H3v5" />
  </svg>
);

export const IconImage: React.FC<IconProps> = ({ size = 16, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <rect width="18" height="18" x="3" y="3" rx="2" ry="2" />
    <circle cx="9" cy="9" r="2" />
    <path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21" />
  </svg>
);

export const IconFile: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z" />
    <path d="M14 2v4a2 2 0 0 0 2 2h4" />
  </svg>
);

export const IconExternalLink: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
    <polyline points="15 3 21 3 21 9" />
    <line x1="10" y1="14" x2="21" y2="3" />
  </svg>
);

export const IconReset: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" />
    <path d="M3 3v5h5" />
  </svg>
);

export const IconChevronRight: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="m9 18 6-6-6-6" />
  </svg>
);

export const IconWallet: React.FC<IconProps> = ({ size = 15, strokeWidth = 1.9, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M19 7V4a1 1 0 0 0-1-1H5a2 2 0 0 0 0 4h15a1 1 0 0 1 1 1v4h-3a2 2 0 0 0 0 4h3a1 1 0 0 0 1-1v-2a1 1 0 0 0-1-1" />
    <path d="M3 5v14a2 2 0 0 0 2 2h15a1 1 0 0 0 1-1v-4" />
  </svg>
);

export const IconLogOut: React.FC<IconProps> = ({ size = 15, strokeWidth = 1.9, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
    <polyline points="16 17 21 12 16 7" />
    <line x1="21" y1="12" x2="9" y2="12" />
  </svg>
);

export const IconSliders: React.FC<IconProps> = ({ size = 15, strokeWidth = 1.9, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <line x1="4" y1="21" x2="4" y2="14" />
    <line x1="4" y1="10" x2="4" y2="3" />
    <line x1="12" y1="21" x2="12" y2="12" />
    <line x1="12" y1="8" x2="12" y2="3" />
    <line x1="20" y1="21" x2="20" y2="16" />
    <line x1="20" y1="12" x2="20" y2="3" />
    <line x1="1" y1="14" x2="7" y2="14" />
    <line x1="9" y1="8" x2="15" y2="8" />
    <line x1="17" y1="16" x2="23" y2="16" />
  </svg>
);

export const IconThumbUp: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M7 10v12" />
    <path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z" />
  </svg>
);

export const IconThumbDown: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M17 14V2" />
    <path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z" />
  </svg>
);

export const IconPaperclip: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48" />
  </svg>
);

export const IconEdit: React.FC<IconProps> = ({ size = 13, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M12 20h9" />
    <path d="M16.376 3.622a1 1 0 0 1 3.002 3.002L7.368 18.635a2 2 0 0 1-.855.506l-2.872.838a.5.5 0 0 1-.62-.62l.838-2.872a2 2 0 0 1 .506-.854z" />
  </svg>
);

export const IconClose: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M18 6 6 18" />
    <path d="m6 6 12 12" />
  </svg>
);

export const IconSearch: React.FC<IconProps> = ({ size = 14, strokeWidth = 2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <circle cx="11" cy="11" r="8" />
    <path d="m21 21-4.3-4.3" />
  </svg>
);

export const IconCompass: React.FC<IconProps> = ({ size = 15, strokeWidth = 1.9, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <circle cx="12" cy="12" r="10" />
    <polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76" />
  </svg>
);

export const IconFunction: React.FC<IconProps> = ({ size = 15, strokeWidth = 1.9, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <rect width="18" height="18" x="3" y="3" rx="2" />
    <path d="M9 17c2 0 2.8-1 2.8-2.8V10c0-2 1-3.3 3.2-3" />
    <path d="M9 11.2h5.7" />
  </svg>
);

export const IconAlertTriangle: React.FC<IconProps> = ({ size = 15, strokeWidth = 1.9, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z" />
    <path d="M12 9v4" />
    <path d="M12 17h.01" />
  </svg>
);

export const IconLightbulb: React.FC<IconProps> = ({ size = 15, strokeWidth = 1.9, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="M15 14c.2-1 .7-1.7 1.5-2.5 1-.9 1.5-2.2 1.5-3.5A6 6 0 0 0 6 8c0 1 .2 2.2 1.5 3.5.7.7 1.3 1.5 1.5 2.5" />
    <path d="M9 18h6" />
    <path d="M10 22h4" />
  </svg>
);

export const IconArrowUp: React.FC<IconProps> = ({ size = 16, strokeWidth = 2.2, className = '', title, ...props }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={strokeWidth}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    {...renderTitleOrAria(title)}
    {...props}
  >
    {title && <title>{title}</title>}
    <path d="m5 12 7-7 7 7" />
    <path d="M12 19V5" />
  </svg>
);
