type SourceType = 'paper' | 'external' | 'comparison' | 'calculation' | 'attachment';
export type VerificationState = 'not_run' | 'verified' | 'initial_only' | 'failed';
export type AnswerKind = 'finding' | 'proposal' | 'derivation';
interface Source {
  passage_id: string;
  parent_passage_id?: string;
  source_type?: SourceType;
}

export function evidenceFor<T extends Source>(evidence: T[], id: string): T | undefined {
  return evidence.find(item => item.passage_id === id || item.parent_passage_id === id);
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
