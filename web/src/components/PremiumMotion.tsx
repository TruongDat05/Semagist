import React, {
  createContext,
  useCallback,
  useEffect,
  useRef,
  useState,
} from 'react';
import gsap from 'gsap';
import { ScrollTrigger } from 'gsap/ScrollTrigger';
import { SplitText } from 'gsap/SplitText';
import { useGSAP } from '@gsap/react';
import Lenis from 'lenis';
import { MotionConfig } from 'motion/react';
import { useI18n } from '../i18n';

if (typeof window !== 'undefined') {
  gsap.registerPlugin(ScrollTrigger, SplitText, useGSAP);
}

export function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState<boolean>(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  });

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    const update = () => setReduced(mq.matches);
    update();
    mq.addEventListener('change', update);
    return () => mq.removeEventListener('change', update);
  }, []);

  return reduced;
}

export function useFinePointer(): boolean {
  const [fine, setFine] = useState<boolean>(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
    return window.matchMedia('(hover: hover) and (pointer: fine)').matches;
  });

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(hover: hover) and (pointer: fine)');
    const update = () => setFine(mq.matches);
    update();
    mq.addEventListener('change', update);
    return () => mq.removeEventListener('change', update);
  }, []);

  return fine;
}

interface SmoothScrollContextValue {
  scrollToTarget: (target: string | HTMLElement | number, offset?: number) => void;
}

const SmoothScrollContext = createContext<SmoothScrollContextValue>({
  scrollToTarget: (target, offset = -76) => {
    if (typeof target === 'number') {
      window.scrollTo({ top: target, behavior: 'smooth' });
      return;
    }
    const el =
      typeof target === 'string' ? document.querySelector<HTMLElement>(target) : target;
    if (el) {
      const top = el.getBoundingClientRect().top + window.scrollY + offset;
      window.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
    }
  },
});

interface SmoothScrollProviderProps {
  children: React.ReactNode;
  paused?: boolean;
}

export const SmoothScrollProvider: React.FC<SmoothScrollProviderProps> = ({
  children,
  paused = false,
}) => {
  const { locale } = useI18n();
  const reducedMotion = usePrefersReducedMotion();
  const lenisRef = useRef<Lenis | null>(null);

  useEffect(() => {
    if (typeof window === 'undefined' || reducedMotion) return;
    const rafId = window.requestAnimationFrame(() => {
      ScrollTrigger.refresh();
    });
    return () => window.cancelAnimationFrame(rafId);
  }, [locale, reducedMotion]);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    if (reducedMotion || paused) {
      if (lenisRef.current) {
        lenisRef.current.destroy();
        lenisRef.current = null;
      }
      return;
    }

    const lenis = new Lenis({
      duration: 1.05,
      easing: (t) => Math.min(1, 1.001 - Math.pow(2, -10 * t)),
      smoothWheel: true,
      touchMultiplier: 1.0,
    });
    lenisRef.current = lenis;

    lenis.on('scroll', ScrollTrigger.update);

    const onTick = (time: number) => {
      lenis.raf(time * 1000);
    };
    gsap.ticker.add(onTick);
    gsap.ticker.lagSmoothing(0);

    let active = true;
    void document.fonts?.ready.then(() => {
      if (active) ScrollTrigger.refresh();
    });

    const onHashClick = (event: MouseEvent) => {
      const anchor = (event.target as HTMLElement | null)?.closest<HTMLAnchorElement>(
        'a[href^="#"]',
      );
      const href = anchor?.getAttribute('href');
      if (!href || href.length < 2) return;
      const targetEl = document.querySelector<HTMLElement>(href);
      if (!targetEl) return;
      event.preventDefault();
      lenis.scrollTo(targetEl, { offset: -76 });
      window.history.replaceState(null, '', href);
    };
    document.addEventListener('click', onHashClick);

    return () => {
      active = false;
      document.removeEventListener('click', onHashClick);
      gsap.ticker.remove(onTick);
      lenis.destroy();
      lenisRef.current = null;
    };
  }, [reducedMotion, paused]);

  const scrollToTarget = useCallback(
    (target: string | HTMLElement | number, offset = -76) => {
      if (lenisRef.current && !reducedMotion && !paused) {
        lenisRef.current.scrollTo(target, { offset });
        return;
      }
      if (typeof target === 'number') {
        window.scrollTo({ top: target, behavior: reducedMotion ? 'auto' : 'smooth' });
        return;
      }
      const el =
        typeof target === 'string' ? document.querySelector<HTMLElement>(target) : target;
      if (el) {
        const top = el.getBoundingClientRect().top + window.scrollY + offset;
        window.scrollTo({
          top: Math.max(0, top),
          behavior: reducedMotion ? 'auto' : 'smooth',
        });
      }
    },
    [reducedMotion, paused],
  );

  return (
    <MotionConfig reducedMotion="user">
      <SmoothScrollContext.Provider value={{ scrollToTarget }}>
        {children}
      </SmoothScrollContext.Provider>
    </MotionConfig>
  );
};

interface ScrollTextRevealProps {
  children: React.ReactNode;
  as?: 'h1' | 'h2' | 'h3' | 'p' | 'div' | 'span';
  className?: string;
  id?: string;
  mode?: 'lines' | 'words' | 'lines-words';
  delay?: number;
  immediate?: boolean;
}

function getRevealContentKey(node: React.ReactNode): string {
  if (node == null || typeof node === 'boolean') return '';
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) return node.map(getRevealContentKey).join('');
  if (React.isValidElement<{ children?: React.ReactNode }>(node)) {
    const tag = typeof node.type === 'string' ? node.type : 'c';
    return `<${tag}>${getRevealContentKey(node.props.children)}</${tag}>`;
  }
  return '';
}

const ScrollTextRevealInner: React.FC<ScrollTextRevealProps> = ({
  children,
  as: Tag = 'div',
  className = '',
  id,
  mode = 'lines-words',
  delay = 0,
  immediate = false,
}) => {
  const elRef = useRef<HTMLDivElement>(null);
  const reducedMotion = usePrefersReducedMotion();

  useGSAP(
    () => {
      const node = elRef.current;
      if (!node || reducedMotion) return;

      let reverted = false;
      let split: SplitText | undefined;

      const mountSplit = () => {
        if (reverted || !elRef.current) return;
        split = SplitText.create(node, {
          type: mode === 'words' ? 'words' : 'lines,words',
          tag: Tag === 'span' ? 'span' : 'div',
          mask: mode === 'words' ? undefined : 'lines',
          onSplit(self) {
            const targets =
              mode === 'lines' ? self.lines : self.words.length ? self.words : self.lines;
            if (!targets.length) return;
            const rect = node.getBoundingClientRect();
            const inInitialView = rect.top < window.innerHeight * 0.96;
            if (immediate || inInitialView) {
              return gsap.fromTo(
                targets,
                { y: 12, opacity: 0 },
                {
                  y: 0,
                  opacity: 1,
                  duration: 0.48,
                  delay: Math.min(delay, 0.14),
                  stagger: mode === 'lines' ? 0.06 : 0.024,
                  ease: 'power3.out',
                  clearProps: 'transform,opacity',
                },
              );
            }
            return gsap.fromTo(
              targets,
              { yPercent: 70, opacity: 0 },
              {
                yPercent: 0,
                opacity: 1,
                duration: 0.62,
                delay,
                stagger: mode === 'lines' ? 0.08 : 0.032,
                ease: 'power3.out',
                clearProps: 'transform,opacity',
                scrollTrigger: {
                  trigger: node,
                  start: 'top 95%',
                  once: true,
                  fastScrollEnd: true,
                },
              },
            );
          },
        });
      };

      let rafId = 0;
      if (document.fonts && document.fonts.status !== 'loaded') {
        void document.fonts.ready.then(() => {
          mountSplit();
          ScrollTrigger.refresh();
        });
      } else {
        mountSplit();
        rafId = window.requestAnimationFrame(() => {
          if (!reverted) ScrollTrigger.refresh();
        });
      }

      return () => {
        reverted = true;
        if (rafId) window.cancelAnimationFrame(rafId);
        split?.revert();
      };
    },
    { scope: elRef, dependencies: [reducedMotion, mode, delay, immediate], revertOnUpdate: true },
  );

  return (
    <Tag
      ref={elRef as React.RefObject<HTMLHeadingElement>}
      id={id}
      className={`pm-split-text ${className}`.trim()}
    >
      {children}
    </Tag>
  );
};

/**
 * GSAP SplitText + ScrollTrigger staggered fade, vertical lift, and blur-to-sharp text reveal.
 * Keyed by serialized children so locale/text updates remount a clean host node before SplitText mutates DOM.
 */
export const ScrollTextReveal: React.FC<ScrollTextRevealProps> = (props) => {
  const { locale } = useI18n();
  const contentKey = `${locale}:${getRevealContentKey(props.children)}`;
  return <ScrollTextRevealInner key={contentKey} {...props} />;
};

interface ScrollStaggerGridProps {
  children: React.ReactNode;
  className?: string;
  itemSelector?: string;
  stagger?: number;
}

/**
 * Staggered ScrollTrigger entrance (fade + slide + subtle blur settle) for compact feature rows.
 */
export const ScrollStaggerGrid: React.FC<ScrollStaggerGridProps> = ({
  children,
  className = '',
  itemSelector = '.pm-stagger-item',
  stagger = 0.08,
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const reducedMotion = usePrefersReducedMotion();

  useGSAP(
    () => {
      const container = containerRef.current;
      if (!container || reducedMotion) return;
      const items = gsap.utils.toArray<HTMLElement>(itemSelector, container);
      if (!items.length) return;

      gsap.fromTo(
        items,
        { y: 18, opacity: 0, filter: 'blur(4px)' },
        {
          y: 0,
          opacity: 1,
          filter: 'blur(0px)',
          duration: 0.52,
          stagger,
          ease: 'power3.out',
          clearProps: 'filter,transform',
          scrollTrigger: {
            trigger: container,
            start: 'top 93%',
            once: true,
            fastScrollEnd: true,
          },
        },
      );
    },
    { scope: containerRef, dependencies: [reducedMotion, itemSelector, stagger] },
  );

  return (
    <div ref={containerRef} className={className}>
      {children}
    </div>
  );
};

interface HeroSpotlightProps {
  children: React.ReactNode;
  className?: string;
  id?: string;
  'aria-labelledby'?: string;
}

export const HeroSpotlight: React.FC<HeroSpotlightProps> = ({
  children,
  className = '',
  id,
  'aria-labelledby': ariaLabelledBy,
}) => {
  const hostRef = useRef<HTMLElement>(null);
  const reducedMotion = usePrefersReducedMotion();
  const enabled = !reducedMotion;

  useEffect(() => {
    const node = hostRef.current;
    if (!node || !enabled) return;

    let rafId = 0;
    let targetX = 50;
    let targetY = 24;

    const commit = () => {
      rafId = 0;
      node.style.setProperty('--spot-x', `${targetX.toFixed(2)}%`);
      node.style.setProperty('--spot-y', `${targetY.toFixed(2)}%`);
    };

    const onPointerMove = (e: PointerEvent) => {
      if (e.pointerType !== 'mouse' && e.pointerType !== 'pen') return;
      const rect = node.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      targetX = Math.max(5, Math.min(95, ((e.clientX - rect.left) / rect.width) * 100));
      targetY = Math.max(5, Math.min(95, ((e.clientY - rect.top) / rect.height) * 100));
      if (!rafId) rafId = window.requestAnimationFrame(commit);
    };

    const onPointerLeave = () => {
      targetX = 50;
      targetY = 24;
      if (!rafId) rafId = window.requestAnimationFrame(commit);
    };

    node.addEventListener('pointermove', onPointerMove, { passive: true });
    node.addEventListener('pointerleave', onPointerLeave);
    return () => {
      if (rafId) window.cancelAnimationFrame(rafId);
      node.removeEventListener('pointermove', onPointerMove);
      node.removeEventListener('pointerleave', onPointerLeave);
    };
  }, [enabled]);

  return (
    <section
      ref={hostRef}
      id={id}
      aria-labelledby={ariaLabelledBy}
      className={`pm-spotlight-host ${enabled ? 'is-spotlight-active' : ''} ${className}`.trim()}
    >
      <div className="pm-spotlight-glow" aria-hidden="true" />
      {children}
    </section>
  );
};

interface MagneticButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  strength?: number;
}

export const MagneticButton: React.FC<MagneticButtonProps> = ({
  children,
  className = '',
  strength = 0.18,
  onPointerMove,
  onPointerLeave,
  ...rest
}) => {
  const btnRef = useRef<HTMLButtonElement>(null);
  const finePointer = useFinePointer();
  const reducedMotion = usePrefersReducedMotion();
  const enabled = finePointer && !reducedMotion && !rest.disabled;

  const handlePointerMove = (e: React.PointerEvent<HTMLButtonElement>) => {
    onPointerMove?.(e);
    if (!enabled || !btnRef.current) return;
    if (e.pointerType !== 'mouse' && e.pointerType !== 'pen') return;
    const rect = btnRef.current.getBoundingClientRect();
    const dx = Math.max(-7, Math.min(7, (e.clientX - (rect.left + rect.width / 2)) * strength));
    const dy = Math.max(-5, Math.min(5, (e.clientY - (rect.top + rect.height / 2)) * strength));
    btnRef.current.style.setProperty('--mag-x', `${dx.toFixed(2)}px`);
    btnRef.current.style.setProperty('--mag-y', `${dy.toFixed(2)}px`);
  };

  const handlePointerLeave = (e: React.PointerEvent<HTMLButtonElement>) => {
    onPointerLeave?.(e);
    if (!btnRef.current) return;
    btnRef.current.style.setProperty('--mag-x', '0px');
    btnRef.current.style.setProperty('--mag-y', '0px');
  };

  return (
    <button
      ref={btnRef}
      className={`pm-magnetic ${className}`.trim()}
      onPointerMove={handlePointerMove}
      onPointerLeave={handlePointerLeave}
      {...rest}
    >
      {children}
    </button>
  );
};

interface TiltCardProps {
  children: React.ReactNode;
  className?: string;
  maxTilt?: number;
  as?: 'article' | 'div';
}

export const TiltCard: React.FC<TiltCardProps> = ({
  children,
  className = '',
  maxTilt = 2.2,
  as: Tag = 'article',
}) => {
  const cardRef = useRef<HTMLDivElement>(null);
  const finePointer = useFinePointer();
  const reducedMotion = usePrefersReducedMotion();
  const enabled = finePointer && !reducedMotion;

  const handlePointerMove = (e: React.PointerEvent<HTMLElement>) => {
    if (!enabled || !cardRef.current) return;
    if (e.pointerType !== 'mouse' && e.pointerType !== 'pen') return;
    const rect = cardRef.current.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const px = (e.clientX - rect.left) / rect.width - 0.5;
    const py = (e.clientY - rect.top) / rect.height - 0.5;
    const rx = (-py * maxTilt * 2).toFixed(2);
    const ry = (px * maxTilt * 2).toFixed(2);
    cardRef.current.style.setProperty('--tilt-rx', `${rx}deg`);
    cardRef.current.style.setProperty('--tilt-ry', `${ry}deg`);
  };

  const handlePointerLeave = () => {
    if (!cardRef.current) return;
    cardRef.current.style.setProperty('--tilt-rx', '0deg');
    cardRef.current.style.setProperty('--tilt-ry', '0deg');
  };

  return (
    <Tag
      ref={cardRef as React.RefObject<HTMLDivElement>}
      className={`pm-tilt-card ${enabled ? 'is-tilt-enabled' : ''} ${className}`.trim()}
      onPointerMove={handlePointerMove}
      onPointerLeave={handlePointerLeave}
    >
      {children}
    </Tag>
  );
};

export interface HeadlinePhrase {
  emphasis: string;
  context: string;
}

interface RotatingHeadlineProps {
  phrases: readonly HeadlinePhrase[];
  intervalMs?: number;
  paused?: boolean;
}

const RotatingHeadlineInner: React.FC<RotatingHeadlineProps> = ({
  phrases,
  intervalMs = 4800,
  paused = false,
}) => {
  const reducedMotion = usePrefersReducedMotion();
  const hostRef = useRef<HTMLSpanElement>(null);
  const pausedRef = useRef(paused);
  const syncPlayback = useRef<() => void>(() => {});
  pausedRef.current = paused;

  useEffect(() => {
    syncPlayback.current();
  }, [paused]);

  useGSAP((context) => {
    const host = hostRef.current;
    if (!host || reducedMotion || phrases.length < 2) return;
    let disposed = false;
    let visible = host.getBoundingClientRect().top < window.innerHeight;
    let timeline: gsap.core.Timeline | undefined;
    const splits: SplitText[] = [];
    const updatePlayback = () => {
      if (!timeline) return;
      if (pausedRef.current && host.dataset.phase !== 'reading') {
        const index = Number(host.dataset.activePhrase || 0);
        timeline.pause(`reading-${index}`);
        host.dataset.activePhrase = String(index);
        host.dataset.phase = 'reading';
      }
      timeline.paused(pausedRef.current || document.hidden || !visible);
    };
    syncPlayback.current = updatePlayback;
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      updatePlayback();
    });
    observer.observe(host);
    document.addEventListener('visibilitychange', updatePlayback);

    const build = () => {
      if (disposed) return;
      context.add(() => {
        const layers = gsap.utils.toArray<HTMLElement>('.pm-rotating-phrase', host);
        for (const layer of layers) {
          splits.push(SplitText.create(layer, {
            type: 'words,chars',
            tag: 'span',
            aria: 'none',
            wordsClass: 'pm-headline-word',
            charsClass: 'pm-headline-char',
          }));
        }
        const holdSecs = Math.max(2.8, intervalMs / 1000);
        gsap.set(layers, { autoAlpha: 0 });
        if (layers[0]) {
          gsap.set(layers[0], { autoAlpha: 1 });
          gsap.set(splits[0].words, { y: 0, opacity: 1 });
          gsap.set(splits[0].chars, { opacity: 1 });
        }
        host.dataset.activePhrase = '0';
        host.dataset.phase = 'reading';

        timeline = gsap.timeline({ repeat: -1, paused: true });
        layers.forEach((layer, index) => {
          const { words, chars } = splits[index];
          const start = timeline!.duration();
          timeline!
            .call(() => { host.dataset.activePhrase = String(index); host.dataset.phase = 'entering'; }, [], start)
            .set(layer, { autoAlpha: 1 }, start)
            .set(words, { y: 10, opacity: 1 }, start)
            .set(chars, { opacity: 0 }, start)
            .to(words, { y: 0, duration: 0.48, stagger: 0.04, ease: 'power3.out' }, start)
            .to(chars, { opacity: 1, duration: 0.06, stagger: 0.022, ease: 'none' }, start + 0.04)
            .addLabel(`reading-${index}`)
            .call(() => { host.dataset.phase = 'reading'; })
            .to({}, { duration: holdSecs })
            .call(() => { host.dataset.phase = 'exiting'; })
            .to(words, { y: -10, opacity: 0, duration: 0.36, stagger: 0.022, ease: 'power2.in' })
            .set(layer, { autoAlpha: 0 });
        });
        // Start cleanly settled on phrase 0 so initial load never blinks or re-types from scratch
        timeline.seek('reading-0', false);
        updatePlayback();
      });
    };
    void document.fonts.ready.then(build);
    return () => {
      disposed = true;
      syncPlayback.current = () => {};
      observer.disconnect();
      document.removeEventListener('visibilitychange', updatePlayback);
      timeline?.kill();
      splits.forEach((split) => split.revert());
      delete host.dataset.phase;
      delete host.dataset.activePhrase;
    };
  }, { scope: hostRef, dependencies: [reducedMotion, intervalMs], revertOnUpdate: true });

  return (
    <span ref={hostRef} className="pm-rotating-wrap" aria-hidden="true">
      {phrases.map((phrase, index) => (
        <em key={phrase.emphasis} className={`pm-rotating-phrase kw-blue${index === 0 ? ' is-initial' : ''}`}>
          {phrase.emphasis}
        </em>
      ))}
    </span>
  );
};

/**
 * Animated rotating hero headline phrases; remounts cleanly when phrase text changes (e.g. locale switch).
 */
export const RotatingHeadline: React.FC<RotatingHeadlineProps> = ({
  phrases,
  intervalMs = 4800,
  paused = false,
}) => {
  const { locale } = useI18n();
  const phrasesKey = `${locale}:${phrases.map((phrase) => phrase.emphasis).join('\0')}`;
  return (
    <RotatingHeadlineInner
      key={phrasesKey}
      phrases={phrases}
      intervalMs={intervalMs}
      paused={paused}
    />
  );
};
