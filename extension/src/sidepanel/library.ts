/**
 * Store reading history and source notes locally in Chrome.
 *
 * Manage saved answers, saved evidence, and history by owner and paper
 * version in chrome.storage.local. Provide save, delete, and Markdown export
 * actions.
 *
 * Keep the title, arXiv ID and version, section, source link, and save date.
 * Label verbatim quotes and model-generated explanations separately.
 */

export interface SavedNote {
  id: string;
  paperId: string;
  arxivId: string;
  version: string;
  title: string;
  canonicalUrl: string;
  text: string;
  type: 'answer' | 'quote';
  sectionPath?: string;
  evidenceId?: string;
  savedAt: string;
}

// Historical semagist_saved_notes is unscoped. Never read or assign it at login.
const memory = new Map<string, SavedNote[]>();
function key(owner: string) {
  if (!owner?.trim()) throw new Error('Missing note owner');
  return `semagist_saved_notes:${owner}`;
}

async function write(owner: string, notes: SavedNote[]) {
  if (typeof chrome !== 'undefined' && chrome.storage?.local) {
    await chrome.storage.local.set({ [key(owner)]: notes });
  } else memory.set(key(owner), notes);
}

export async function getNotes(
  owner: string,
  arxivId?: string,
): Promise<SavedNote[]> {
  const storageKey = key(owner);
  const notes: SavedNote[] =
    (typeof chrome !== 'undefined' && chrome.storage?.local
      ? (await chrome.storage.local.get(storageKey))[storageKey]
      : memory.get(storageKey)) ?? [];
  if (!Array.isArray(notes)) throw new Error('Invalid saved notes');
  return notes.filter((n) => !arxivId || n.arxivId === arxivId);
}

async function edit(
  owner: string,
  change: (notes: SavedNote[]) => SavedNote[],
) {
  const update = async () => write(owner, change(await getNotes(owner)));
  if (globalThis.navigator?.locks)
    await navigator.locks.request(key(owner), update);
  else await update();
}

export async function saveNote(
  owner: string,
  noteInput: Omit<SavedNote, 'id' | 'savedAt'>,
): Promise<SavedNote> {
  const note = {
    ...noteInput,
    id: 'note_' + crypto.randomUUID(),
    savedAt: new Date().toISOString(),
  };
  await edit(owner, (notes) => [...notes, note]);
  return note;
}

export async function deleteNote(owner: string, id: string): Promise<void> {
  await edit(owner, (notes) => notes.filter((n) => n.id !== id));
}

export function exportNotesToMarkdown(
  notes: SavedNote[],
  paperTitle: string,
  canonicalUrl: string,
): string {
  const lines: string[] = [];
  lines.push(`# Semagist Notes: ${paperTitle}`);
  lines.push(`Source: [${canonicalUrl}](${canonicalUrl})`);
  lines.push(`Exported on: ${new Date().toLocaleDateString()}`);
  lines.push('');

  const answers = notes.filter((n) => n.type === 'answer');
  if (answers.length > 0) {
    lines.push('## Saved Explanations & Answers');
    for (const ans of answers) {
      lines.push(
        `- **Answer** (Saved ${new Date(ans.savedAt).toLocaleString()}):`,
      );
      lines.push(`  > ${ans.text.replace(/\n/g, '\n  > ')}`);
      lines.push('');
    }
  }

  const quotes = notes.filter((n) => n.type === 'quote');
  if (quotes.length > 0) {
    lines.push('## Saved Evidence Quotes');
    for (const q of quotes) {
      const sec = q.sectionPath ? ` [${q.sectionPath}]` : '';
      lines.push(
        `- **Quote**${sec} (Saved ${new Date(q.savedAt).toLocaleString()}):`,
      );
      lines.push(`  > "${q.text.replace(/\n/g, '\n  > ')}"`);
      lines.push('');
    }
  }

  return lines.join('\n');
}
