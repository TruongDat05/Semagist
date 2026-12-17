type SourceType = 'paper' | 'external' | 'comparison' | 'calculation' | 'attachment';
export type VerificationState = 'not_run' | 'verified' | 'initial_only' | 'failed';
export type AnswerKind = 'finding' | 'proposal' | 'derivation';
interface Source {
  passage_id: string;
  parent_passage_id?: string;
  source_type?: SourceType;
  section_id?: string | null;
  section_heading?: string;
  section_path?: string;
  locator?: { paragraph_index?: number | null; element_id?: string | null };
}

export function evidenceFor<T extends Source>(evidence: T[], id: string): T | undefined {
  return evidence.find(item => item.passage_id === id || item.parent_passage_id === id);
}

const SOURCE_GROUP_RANK: Record<SourceType, number> = {
  paper: 0,
  attachment: 1,
  comparison: 2,
  external: 3,
  calculation: 4,
};

function parseStructuralPaperKey(item: Source | undefined, fallbackIdx: number): number[] {
  if (!item) return [9, 9, fallbackIdx];
  const inferredType: SourceType = item.source_type ?? (/^ext_/.test(item.passage_id) ? 'external' : 'paper');
  const group = SOURCE_GROUP_RANK[inferredType] ?? 5;
  if (group !== 0) return [group, 0, fallbackIdx];

  const pIdx = item.locator?.paragraph_index;
  if (typeof pIdx === 'number' && Number.isFinite(pIdx)) {
    return [0, 0, pIdx, fallbackIdx];
  }

  const rawId = (item.locator?.element_id || item.passage_id || '').trim();
  const secId = (item.section_id || '').trim();
  const heading = (item.section_heading || item.section_path || '').trim();
  const idLower = rawId.toLowerCase();
  const headLower = heading.toLowerCase();

  if (idLower.includes('abstract') || /^abstract\b/.test(headLower) || /^pl-p\d+/.test(idLower)) {
    const pNum = Number(rawId.match(/p(\d+)/i)?.[1] ?? 0);
    return [0, 1, 0, pNum, fallbackIdx];
  }

  // Unnumbered backmatter (e.g. pl-Sx1, pl-Sx2: Acknowledgments, References, Limitations)
  const sxMatch = rawId.match(/(?:^|-)Sx(\d+)/i) || secId.match(/(?:^|-)Sx(\d+)/i);
  if (sxMatch) {
    const pNum = Number(rawId.match(/\.p(\d+)/i)?.[1] ?? 0);
    return [0, 1, 3, Number(sxMatch[1]), pNum, fallbackIdx];
  }

  // Appendices (e.g. pl-A1.SS2.p1, Appendix A)
  const appMatch = rawId.match(/(?:^|-)A(\d+)/i) || secId.match(/(?:^|-)A(\d+)/i);
  if (appMatch || /^appendix\b/i.test(heading)) {
    const appNum = appMatch
      ? Number(appMatch[1])
      : ((heading.match(/appendix\s+([A-Z])/i)?.[1]?.toUpperCase().charCodeAt(0) ?? 65) - 64);
    const ssNum = Number(rawId.match(/\.SS(\d+)/i)?.[1] ?? 0);
    const pNum = Number(rawId.match(/\.(?:p|T|F|E)(\d+)/i)?.[1] ?? 0);
    return [0, 1, 2, appNum, ssNum, pNum, fallbackIdx];
  }

  // Main numbered sections (e.g. pl-S1.p6.1, pl-S3.SS2.SSS1.p1, pl-S5.T1, or heading "3.2 Method")
  const secMatch = rawId.match(/(?:^|-)S(\d+)/i) || secId.match(/(?:^|-)S(\d+)/i);
  const headNumMatch = heading.match(/^(\d+)(?:\.(\d+))?(?:\.(\d+))?\b/);
  if (secMatch || headNumMatch) {
    const s1 = Number(secMatch ? secMatch[1] : headNumMatch![1]);
    const ssMatch = rawId.match(/\.SS(\d+)/i) || secId.match(/\.SS(\d+)/i);
    const sssMatch = rawId.match(/\.SSS(\d+)/i) || secId.match(/\.SSS(\d+)/i);
    const s2 = Number(ssMatch ? ssMatch[1] : (headNumMatch?.[2] ?? 0));
    const s3 = Number(sssMatch ? sssMatch[1] : (headNumMatch?.[3] ?? 0));
    const px = Number(rawId.match(/\.Px(\d+)/i)?.[1] ?? 0);
    const itemMatch = rawId.match(/\.(p|I|E|F|T)(\d+)/i);
    const itemNum = Number(itemMatch?.[2] ?? 0);
    const subItem = Number(rawId.match(/\.i(\d+)/i)?.[1] ?? 0);
    return [0, 1, 1, s1, s2, s3, px, itemNum, subItem, fallbackIdx];
  }

  // Simple numeric passage IDs (e.g. p1, p2, p12 in tests)
  const simpleP = rawId.match(/^p(\d+)$/i);
  if (simpleP) {
    return [0, 1, 1, 0, Number(simpleP[1]), fallbackIdx];
  }

  return [0, 1, 4, fallbackIdx];
}

function compareKeyTuples(a: number[], b: number[]): number {
  const len = Math.max(a.length, b.length);
  for (let i = 0; i < len; i += 1) {
    const av = a[i] ?? 0;
    const bv = b[i] ?? 0;
    if (av !== bv) return av - bv;
  }
  return 0;
}

/**
 * Sort cited passage IDs into logical reading order:
 * current paper top-to-bottom (Abstract -> Section 1 -> ... -> Conclusion -> Appendix),
 * followed by attachments, comparison papers, external literature, and calculations.
 */
export function sortCitationIdsByPaperOrder<T extends Source>(ids: string[], evidence: T[]): string[] {
  const unique = [...new Set(ids)];
  const keyed = unique.map((id, index) => ({
    id,
    key: parseStructuralPaperKey(evidenceFor(evidence, id), index),
  }));
  keyed.sort((a, b) => compareKeyTuples(a.key, b.key));
  return keyed.map((entry) => entry.id);
}

const SOURCE_LABELS: Record<SourceType, string> = {
  paper: 'Current paper',
  external: 'External research',
  comparison: 'Comparison paper',
  calculation: 'Illustrative calculation', attachment: 'Image observations (machine-interpreted)',
};

export function answerProvenance(
  block: {kind?: AnswerKind; evidence_ids: string[]},
  evidence: Source[],
): string {
  if (block.kind === 'proposal') return 'Research hypothesis';
  if (block.kind === 'derivation') return 'Mathematical derivation';
  const types = block.evidence_ids.flatMap(id => {
    const item = evidenceFor(evidence, id);
    if (!item) return [];
    if (item.source_type !== 'attachment' && /^(chat_|img_|mem_|profile_)/.test(id)) return [];
    return [item.source_type ?? (/^ext_/.test(id) ? 'external' : 'paper')];
  });
  return [...new Set(types)].map(type => SOURCE_LABELS[type]).join(' + ') || 'Analysis';
}
