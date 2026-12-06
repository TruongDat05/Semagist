import { useEffect, useMemo, useRef, useState } from 'react';

export interface RevealBlock {
  text: string;
}

export interface ProgressiveRevealState<T extends RevealBlock = RevealBlock> {
  visibleBlocks: T[];
  activeBlockIndex: number;
  isRevealing: boolean;
  isReasoningPause: boolean;
  progressKey: string;
}

/**
 * Split Markdown text into atomic reveal chunks while keeping citation IDs
 * (e.g. `[S3.E1]`, `[p12]`) and inline formatting tokens intact.
 */
export function tokenizeRevealChunks(text: string): string[] {
  if (!text) return [];
  const chunks: string[] = [];
  const tokenPattern = /(\n\n+|\[[^\]]+\]\s*|[^\s\[]+\s*|\s+)/g;
  let match: RegExpExecArray | null;
  while ((match = tokenPattern.exec(text)) !== null) {
    if (match[0]) chunks.push(match[0]);
  }
  return chunks;
}

function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  try {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  } catch {
    return false;
  }
}

/**
 * Progressively reveals verified Deep Research answer blocks paragraph-by-paragraph
 * on the frontend without altering backend reasoning or verification.
 */
export function useProgressiveDeepReveal<T extends RevealBlock>(
  runKey: string,
  blocks: T[],
  enabled: boolean,
): ProgressiveRevealState<T> {
  const startedRunsRef = useRef<Set<string>>(new Set());
  const completedRunsRef = useRef<Set<string>>(new Set());

  const blocksSignature = blocks.map((block) => block.text || '').join('\u0000');
  const tokenizedBlocks = useMemo(
    () => blocks.map((block) => tokenizeRevealChunks(block.text || '')),
    // Depend on serialized block text so parent array cloning during unrelated re-renders never resets pause timers.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [blocksSignature],
  );

  const totalChunks = useMemo(
    () => tokenizedBlocks.reduce((sum, items) => sum + items.length, 0),
    [tokenizedBlocks],
  );

  const shouldAnimate =
    enabled &&
    blocks.length > 0 &&
    totalChunks > 0 &&
    !completedRunsRef.current.has(runKey) &&
    !prefersReducedMotion();

  const [cursor, setCursor] = useState<{
    key: string;
    blockIndex: number;
    chunkIndex: number;
    pausing: boolean;
    done: boolean;
  }>(() => {
    if (shouldAnimate) {
      startedRunsRef.current.add(runKey);
      return {
        key: runKey,
        blockIndex: 0,
        chunkIndex: 1,
        pausing: false,
        done: false,
      };
    }
    return {
      key: runKey,
      blockIndex: blocks.length,
      chunkIndex: 0,
      pausing: false,
      done: true,
    };
  });

  useEffect(() => {
    if (!shouldAnimate) {
      if (!enabled && !startedRunsRef.current.has(runKey)) {
        // Run is still in flight before blocks arrive; do not mark it started or completed yet.
        setCursor((prev) =>
          prev.key === runKey && prev.done
            ? prev
            : { key: runKey, blockIndex: blocks.length, chunkIndex: 0, pausing: false, done: true },
        );
        return;
      }
      if (enabled && blocks.length > 0) {
        completedRunsRef.current.add(runKey);
      }
      setCursor((prev) =>
        prev.key === runKey && prev.done && prev.blockIndex === blocks.length
          ? prev
          : { key: runKey, blockIndex: blocks.length, chunkIndex: 0, pausing: false, done: true },
      );
      return;
    }

    if (!startedRunsRef.current.has(runKey)) {
      startedRunsRef.current.add(runKey);
      setCursor({
        key: runKey,
        blockIndex: 0,
        chunkIndex: 1,
        pausing: false,
        done: false,
      });
    }
  }, [runKey, shouldAnimate, enabled, blocks.length]);

  useEffect(() => {
    if (!shouldAnimate || cursor.done || cursor.key !== runKey) return;

    const currentChunks = tokenizedBlocks[cursor.blockIndex] || [];
    // Adaptive pacing: natural streaming speed (~24-28ms/step) while capping very long answers.
    const stepSize = totalChunks > 450 ? 4 : totalChunks > 220 ? 3 : totalChunks > 90 ? 2 : 1;
    const stepDelayMs = totalChunks > 350 ? 18 : 26;

    if (cursor.chunkIndex >= currentChunks.length) {
      const nextBlockIndex = cursor.blockIndex + 1;
      if (nextBlockIndex >= tokenizedBlocks.length) {
        completedRunsRef.current.add(runKey);
        setCursor({
          key: runKey,
          blockIndex: tokenizedBlocks.length,
          chunkIndex: 0,
          pausing: false,
          done: true,
        });
        return;
      }
      if (!cursor.pausing) {
        setCursor((prev) => ({ ...prev, pausing: true }));
        return;
      }
      const pauseTimer = window.setTimeout(() => {
        setCursor({
          key: runKey,
          blockIndex: nextBlockIndex,
          chunkIndex: 1,
          pausing: false,
          done: false,
        });
      }, 240);
      return () => window.clearTimeout(pauseTimer);
    }

    const nextChunkIndex = Math.min(currentChunks.length, cursor.chunkIndex + stepSize);
    const crossedParagraphBreak = currentChunks
      .slice(cursor.chunkIndex, nextChunkIndex)
      .some((chunk) => chunk.includes('\n\n'));

    if (crossedParagraphBreak && !cursor.pausing) {
      const firstBreakOffset = currentChunks
        .slice(cursor.chunkIndex, nextChunkIndex)
        .findIndex((chunk) => chunk.includes('\n\n'));
      const upToBreak = cursor.chunkIndex + firstBreakOffset + 1;
      const timer = window.setTimeout(() => {
        setCursor({
          key: runKey,
          blockIndex: cursor.blockIndex,
          chunkIndex: upToBreak,
          pausing: true,
          done: false,
        });
      }, stepDelayMs);
      return () => window.clearTimeout(timer);
    }

    const delay = cursor.pausing ? 220 : stepDelayMs;
    const timer = window.setTimeout(() => {
      setCursor({
        key: runKey,
        blockIndex: cursor.blockIndex,
        chunkIndex: nextChunkIndex,
        pausing: false,
        done: false,
      });
    }, delay);

    return () => window.clearTimeout(timer);
  }, [shouldAnimate, cursor, runKey, tokenizedBlocks, totalChunks]);

  // Also treat the very first render where shouldAnimate becomes true (before effect resets cursor) as revealing!
  const startingFresh = shouldAnimate && !startedRunsRef.current.has(runKey);
  const isRevealing = shouldAnimate && (startingFresh || !cursor.done);

  const visibleBlocks = useMemo(() => {
    if (!isRevealing) return blocks;
    const activeIdx = startingFresh ? 0 : Math.min(cursor.blockIndex, blocks.length - 1);
    const activeChunks = startingFresh ? 1 : Math.max(1, cursor.chunkIndex);
    const out: T[] = [];
    for (let i = 0; i <= activeIdx; i++) {
      const source = blocks[i];
      if (!source) continue;
      if (i < activeIdx) {
        out.push(source);
      } else {
        const partialText = (tokenizedBlocks[i] || []).slice(0, activeChunks).join('');
        out.push({
          ...source,
          text: partialText,
        });
      }
    }
    return out;
  }, [isRevealing, startingFresh, blocks, cursor.blockIndex, cursor.chunkIndex, tokenizedBlocks]);

  return {
    visibleBlocks,
    activeBlockIndex: isRevealing ? (startingFresh ? 0 : Math.min(cursor.blockIndex, Math.max(0, blocks.length - 1))) : -1,
    isRevealing,
    isReasoningPause: isRevealing && !startingFresh && cursor.pausing,
    progressKey: isRevealing ? `${runKey}:${cursor.blockIndex}:${cursor.chunkIndex}` : `${runKey}:done`,
  };
}
