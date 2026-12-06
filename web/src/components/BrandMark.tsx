import React from 'react';

export const BrandLogo: React.FC<{ size?: number; className?: string }> = ({
  size = 22,
  className = '',
}) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={1.8}
    strokeLinecap="round"
    strokeLinejoin="round"
    className={className}
    aria-hidden="true"
  >
    <path d="M18 9V7l-5-5H5a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-1M13 2v4a1 1 0 0 0 1 1h4M7 8h4M7 19h5" />
    <path fill="currentColor" stroke="none" fillRule="evenodd" d="M7 11h13l3 3-3 3H7a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1Zm1.3 2.2a.8.8 0 0 0 0 1.6h6.4a.8.8 0 0 0 0-1.6H8.3Zm8.92-1.26a.75.75 0 0 0 0 1.06l1 1-1 1a.75.75 0 0 0 1.06 1.06l1.53-1.53a.75.75 0 0 0 0-1.06l-1.53-1.53a.75.75 0 0 0-1.06 0Z" />
  </svg>
);

/**
 * Project-accurate Discover Hero visual:
 * Depicts Semagist reading official arXiv HTML5 with MathML/KaTeX equations,
 * passage-anchored citation verification, and synced margin notes.
 */
export const HeroNetworkGraphic: React.FC = () => (
  <div className="hero-visual-frame" aria-hidden="true">
    <div className="hero-sheen-layer" />
    <div className="hero-frame-chrome">
      <div className="hero-frame-dots">
        <span />
        <span />
        <span />
      </div>
      <span className="hero-frame-caption">arXiv · Official HTML Edition</span>
      <span className="hero-frame-badge">KaTeX · Citations</span>
    </div>

    <div id="hero-network-slot" className="hero-visual hero-editorial-stage">
      <svg
        className="hero-network-svg"
        viewBox="0 0 388 232"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
      >
        <defs>
          <linearGradient id="plHeroCardGrad" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="currentColor" stopOpacity="0.14" />
            <stop offset="100%" stopColor="currentColor" stopOpacity="0.02" />
          </linearGradient>
          <linearGradient id="plBridgeGrad" x1="0%" y1="0%" x2="100%" y2="0%">
            <stop offset="0%" stopColor="#d97706" stopOpacity="0.85" />
            <stop offset="55%" stopColor="currentColor" stopOpacity="0.95" />
            <stop offset="100%" stopColor="currentColor" stopOpacity="1" />
          </linearGradient>
        </defs>

        {/* Subtle structural backdrop grid inside stage */}
        <rect x="8" y="8" width="372" height="216" rx="14" className="pl-svg-stage-bg" />

        {/* Left Layer: Primary arXiv HTML5 Paper Sheet */}
        <g className="pl-svg-layer-paper">
          <rect x="18" y="20" width="194" height="190" rx="11" className="pl-svg-paper-card" />
          {/* Paper metadata strip */}
          <rect x="30" y="32" width="58" height="14" rx="4" className="pl-svg-chip-soft" />
          <text x="59" y="42" textAnchor="middle" className="pl-svg-mono-xs">arXiv HTML5</text>
          <text x="98" y="42" className="pl-svg-mono-muted">§3.2.1</text>

          {/* Paper title / section heading */}
          <text x="30" y="64" className="pl-svg-serif-title">Scaled Dot-Product</text>
          <line x1="30" y1="74" x2="188" y2="74" className="pl-svg-text-line" />
          <line x1="30" y1="84" x2="168" y2="84" className="pl-svg-text-line-muted" />

          {/* Highlighted passage band */}
          <rect x="27" y="94" width="176" height="28" rx="6" className="pl-svg-highlight-band" />
          <line x1="30" y1="96" x2="30" y2="120" className="pl-svg-highlight-bar" />
          <line x1="38" y1="104" x2="192" y2="104" className="pl-svg-text-line" />
          <line x1="38" y1="114" x2="156" y2="114" className="pl-svg-text-line" />

          {/* Native MathML / KaTeX Equation Box */}
          <rect x="28" y="131" width="174" height="36" rx="7" className="pl-svg-eq-box" />
          <text x="115" y="153" textAnchor="middle" className="pl-svg-eq-text">
            softmax(QKᵀ / √dₖ) V
          </text>
          <text x="193" y="153" textAnchor="end" className="pl-svg-mono-muted">(1)</text>

          {/* Bottom paragraph lines */}
          <line x1="30" y1="181" x2="184" y2="181" className="pl-svg-text-line-muted" />
          <line x1="30" y1="192" x2="146" y2="192" className="pl-svg-text-line-muted" />

          {/* Anchor node connecting to citation & notes */}
          <circle cx="202" cy="149" r="4.5" className="pl-svg-anchor-dot" />
          <circle cx="202" cy="108" r="4" className="pl-svg-note-dot" />
        </g>

        {/* Center Evidence Verification Arcs */}
        <g className="pl-svg-bridges">
          <path
            d="M 202 149 C 226 149, 224 72, 246 72"
            className="pl-svg-bridge-line"
            stroke="url(#plBridgeGrad)"
          />
          <path
            d="M 202 108 C 228 108, 224 166, 246 166"
            className="pl-svg-bridge-note"
          />
          <circle cx="224" cy="110" r="3" className="pl-svg-pulse-dot" />
        </g>

        {/* Right Top Layer: Grounded Citation Q&A Card */}
        <g className="pl-svg-layer-qa">
          <rect x="246" y="24" width="124" height="92" rx="10" className="pl-svg-side-card" />
          <rect x="256" y="34" width="66" height="15" rx="7.5" className="pl-svg-verified-pill" />
          <path d="M263 41.5 l2.2 2.2 l4.2 -4.4" className="pl-svg-check" />
          <text x="275" y="44.5" className="pl-svg-verified-text">Verified</text>

          <line x1="256" y1="60" x2="356" y2="60" className="pl-svg-text-line" />
          <line x1="256" y1="70" x2="348" y2="70" className="pl-svg-text-line-muted" />
          <line x1="256" y1="80" x2="332" y2="80" className="pl-svg-text-line-muted" />

          {/* Inline Citation Chips */}
          <rect x="256" y="91" width="38" height="15" rx="4" className="pl-svg-cite-chip" />
          <text x="275" y="101.5" textAnchor="middle" className="pl-svg-cite-text">[Eq. 1]</text>
          <rect x="300" y="91" width="38" height="15" rx="4" className="pl-svg-cite-chip" />
          <text x="319" y="101.5" textAnchor="middle" className="pl-svg-cite-text">[§3.2]</text>
        </g>

        {/* Right Bottom Layer: Anchored Margin Note Card */}
        <g className="pl-svg-layer-note">
          <rect x="246" y="128" width="124" height="80" rx="10" className="pl-svg-side-card" />
          <rect x="246" y="128" width="4" height="80" rx="2" className="pl-svg-note-accent-bar" />
          <text x="258" y="144" className="pl-svg-note-kicker">MARGIN NOTE · $LaTeX$</text>
          <line x1="258" y1="156" x2="354" y2="156" className="pl-svg-text-line" />
          <line x1="258" y1="166" x2="340" y2="166" className="pl-svg-text-line-muted" />
          <rect x="258" y="177" width="84" height="20" rx="5" className="pl-svg-chip-soft" />
          <text x="300" y="190" textAnchor="middle" className="pl-svg-mono-xs">1/√dₖ scaling</text>
        </g>
      </svg>

      <div className="hero-field-strip">
        <span className="hero-field-tag">cs.AI</span>
        <span className="hero-field-tag">cs.LG</span>
        <span className="hero-field-tag">cs.CL</span>
        <span className="hero-field-tag">stat.ML</span>
        <span className="hero-field-tag is-count">41 feeds</span>
      </div>
    </div>
  </div>
);
