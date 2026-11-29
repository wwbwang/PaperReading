// Deterministic spiral packing; frequency controls font size, not color.
export function layoutWordCloud(words, width, height, measure) {
  if (!words.length || width < 80) return [];
  const candidates = words.slice(0, width < 600 ? 30 : 60);
  const maximum = Math.sqrt(candidates[0].count);
  const minimum = Math.sqrt(candidates.at(-1).count);
  const baseSize = word => 15 + (width < 600 ? 21 : 43)
    * (maximum === minimum ? .5 : (Math.sqrt(word.count) - minimum) / (maximum - minimum));
  const area = candidates.reduce((sum, word) => sum
    + (Math.min(measure(word.label, baseSize(word)), width - 24) + 12) * (baseSize(word) * 1.35 + 6), 0);
  const densityScale = Math.min(1, Math.sqrt(width * height * .5 / area));
  const maxWidth = Math.min(width - 24, width < 600 ? 320 : 600);
  const stepLimit = 5000;
  // Words and packing passes share the same spiral for these plot dimensions.
  const spiralX = new Float64Array(stepLimit), spiralY = new Float64Array(stepLimit);
  let knownSteps = 0;
  let best = [];
  for (let pass = 0; pass < 5; pass++) {
    const placed = [];
    for (const word of candidates) {
      const fontSize = Math.max(12, baseSize(word) * densityScale * Math.pow(.9, pass));
      let label = word.label;
      while (label.length > 2 && measure(label, fontSize) > maxWidth) label = label.slice(0, -2).trimEnd() + "…";
      const boxWidth = measure(label, fontSize) + 12, boxHeight = fontSize * 1.35 + 6;
      for (let step = 0; step < stepLimit; step++) {
        if (step === knownSteps) {
          const angle = step * .3, radius = 3.8 * Math.sqrt(step);
          spiralX[step] = width / 2 + Math.cos(angle) * radius * (width / height);
          spiralY[step] = height / 2 + Math.sin(angle) * radius;
          knownSteps++;
        }
        const x = spiralX[step], y = spiralY[step];
        const left = x - boxWidth / 2, top = y - boxHeight / 2;
        const right = left + boxWidth, bottom = top + boxHeight;
        if (left < 4 || top < 4 || right > width - 4 || bottom > height - 4) continue;
        if (placed.some(({ box }) => left < box.x + box.width && right > box.x
          && top < box.y + box.height && bottom > box.y)) continue;
        const box = { x: left, y: top, width: boxWidth, height: boxHeight };
        let hash = 0;
        for (const char of word.key) hash = (hash * 31 + char.codePointAt(0)) >>> 0;
        placed.push({ ...word, label, fullLabel: word.label, fontSize, x, y, box, color: hash % 5 + 1 });
        break;
      }
    }
    if (placed.length > best.length) best = placed;
    if (placed.length === candidates.length) return placed;
  }
  return best;
}
