const AWARDS = [
  "Best Paper", "Best Paper Runner-Up", "Best Paper Honorable Mention", "Best Paper (Algorithms)", "Best Paper (Applications)",
  "Outstanding Paper", "Outstanding Position Paper", "Outstanding Position Paper Honorable Mention",
  "Best Student Paper", "Best Student Paper Honorable Mention", "Best Industry Paper", "Best Industry Paper Finalist", "Best Poster", "Best Presentation",
  "Best Work in Progress Paper", "Sustainability Research Award",
  "Best Open Source Software", "Best Interactive Art", "Honorable Mention – Interactive Art",
  "Best Demo", "Best Demo Runner-Up", "Best Demo Finalist", "Most Popular Demo", "Best Interactive Experience Demo",
  "Student Abstract Award", "Doctoral Consortium Best Poster",
  "Challenge Winner", "Challenge Third Place", "Efficiency Award", "Perceptual Quality Award", "Restoration Fidelity Award",
  "Distinguished Paper", "Editors' Choice", "Honorable Mention", "Student Honorable Mention", "Runner-Up", "Award Candidate", "Top 3%",
  "CVPR Compute Gold Star", "CVPR Compute Transparency Champion", "Efficient CVPR Badge",
];
const PRESENTATIONS = ["Oral", "Oral (SIGGRAPH Asia)", "Spotlight", "Highlight", "Poster", "Journal Presentation"];
const TRACKS = ["Creative AI Track", "Satellite Workshop", "Grand Challenge", "Show & Tell"];
const GROUPS = [...AWARDS, ...PRESENTATIONS, ...TRACKS];
// These groups require an explicit list of papers.
const auditedOnly = new Set(["Poster", "Journal Presentation", ...TRACKS]);
const labels = new Map(GROUPS.filter(label => !auditedOnly.has(label)).map(label => [label.toLowerCase(), label]));
const titleKey = title => title.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");

// Only the audited presentation controls filter by Oral, Highlight, etc.
// Keep raw statuses intact for paper metadata and program-only entries.
const accepted = new Set(["Published", "Accepted", "Poster", "Spotlight", "Highlight", "Oral", "Award Candidate"]);

export function decisionStatus(status, kind) {
  return kind !== "journal" && accepted.has(status) ? "Accepted" : status;
}

export function paperRecognition(rows, announcement, audit) {
  const groups = { ...announcement?.groups, ...audit?.groups };
  const matches = new Map();
  function add(label, id) {
    if (!matches.has(label)) matches.set(label, new Set());
    matches.get(label).add(id);
  }
  const byTitle = new Map();
  for (const row of rows) {
    const label = labels.get(row.status?.trim().toLowerCase());
    if (label && !audit?.authoritative?.includes(label)) add(label, row.id);
    if (announcement || audit?.groups) {
      const key = titleKey(row.title);
      // Only join an announcement to a unique title in this edition.
      byTitle.set(key, byTitle.has(key) ? null : row.id);
    }
  }
  if (audit?.groupIds || audit?.groupEvidence) {
    const localIds = new Set(rows.map(row => row.id));
    for (const [label, ids] of Object.entries(audit.groupIds ?? {})) {
      for (const id of ids) if (localIds.has(id)) add(label, id);
    }
    for (const [label, evidence] of Object.entries(audit.groupEvidence ?? {})) {
      for (const id of Object.keys(evidence)) if (localIds.has(id)) add(label, id);
    }
  }
  for (const [label, titles] of Object.entries(groups)) {
    for (const title of titles) {
      const id = byTitle.get(titleKey(title));
      if (id) add(label, id);
    }
  }
  return GROUPS.filter(label => matches.has(label)).map(label => ({
    label, ids: matches.get(label),
    source: audit?.groupSources?.[label] ?? (announcement?.groups?.[label] ? (announcement.groupSources?.[label] ?? announcement.source) : null),
    evidence: audit?.groupEvidence?.[label],
  }));
}
