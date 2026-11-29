export function reviewRatingDiffers(original, snapshot) {
  if (original == null || snapshot == null) return false;
  const text = String(original).trim();
  if (!text) return false;
  const score = /^(-?\d+(?:\.\d+)?)\s*(?::|$)/.exec(text);
  return score ? Number(score[1]) !== Number(snapshot) : text !== String(snapshot).trim();
}

// An anonymous reviewer can publish multiple distinct official review notes.
// Never choose one by position, rating or timestamp, or infer a missing alias.
export function notesForReviewer(notes, alias, noteId) {
  if (noteId) return notes.filter(note => note.id === noteId);
  return alias ? notes.filter(note => note.reviewer === alias) : [];
}

export function matchReviewNotes(scores, notes) {
  const linkedIds = new Set(scores.map(review => review.note_id).filter(Boolean));
  const unlinked = notes.filter(note => !linkedIds.has(note.id));
  const aliasCounts = new Map();
  for (const { note_id, reviewer } of scores) {
    if (!note_id && reviewer) aliasCounts.set(reviewer, (aliasCounts.get(reviewer) ?? 0) + 1);
  }
  const byScore = scores.map(({ note_id, reviewer }) => {
    if (note_id) return notesForReviewer(notes, reviewer, note_id);
    return aliasCounts.get(reviewer) === 1 ? notesForReviewer(unlinked, reviewer) : [];
  });
  const matchedIds = new Set(byScore.flat().map(note => note.id));
  return { byScore, unmatched: notes.filter(note => !matchedIds.has(note.id)) };
}
