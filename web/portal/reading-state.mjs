// Personal state is browser-local; the paper evidence stays in the repository.
export function readingState(authorIds, storage) {
  let saved = {}, available = true;
  try { saved = JSON.parse(storage.getItem("paperreading.authors.v1") || "{}"); }
  catch { available = false; }
  // Before the watchlist expanded, Chao Dong was the only default author.
  const savedFollows = Array.isArray(saved?.followed) ? new Set(saved.followed) : null;
  const previousAuthors = new Set(Array.isArray(saved?.knownAuthors)
    ? saved.knownAuthors : ["chao-dong-siat", ...(savedFollows || [])]);
  const followed = new Set(authorIds.filter(id => !savedFollows || savedFollows.has(id) || !previousAuthors.has(id)));
  const read = Array.isArray(saved?.read) ? saved.read : [];
  const savedOrder = Array.isArray(saved?.authorOrder) ? saved.authorOrder.filter(id => authorIds.includes(id)) : [];
  const order = [...new Set([...savedOrder, ...authorIds])];
  function save() {
    try { storage.setItem("paperreading.authors.v1", JSON.stringify({ knownAuthors: authorIds, followed: [...followed], read, authorOrder: order })); }
    catch { available = false; }
    return available;
  }
  return {
    follows: id => followed.has(id),
    get authorOrder() { return [...order]; },
    moveAuthor(id, position) {
      const index = order.indexOf(id);
      if (index < 0 || index === position || !Number.isInteger(position) || position < 0 || position >= order.length) return;
      order.splice(index, 1);
      order.splice(position, 0, id);
      return save();
    },
    follow(id) { if (!authorIds.includes(id)) return; followed.has(id) ? followed.delete(id) : followed.add(id); return save(); },
    get available() { return available; },
  };
}

export function portalPaperAliases() {
  const data = document.getElementById("paper-aliases");
  try {
    const aliases = data && JSON.parse(data.textContent);
    if (aliases && typeof aliases === "object" && !Array.isArray(aliases)) return aliases;
  } catch {
    // Keep reading controls available if the optional alias data is invalid.
  }
}

// Keep a search edit together in Back/Forward history, alongside discrete filter changes.
export function bindFilterHistory(key, input, { read, apply }) {
  let typing = false;
  function save(textEdit) {
    const filters = read();
    const previous = history.state?.[key];
    if (previous && Object.keys(filters).every(field => filters[field] === previous[field])) return;
    const state = { ...history.state, [key]: filters };
    if (typing && textEdit) history.replaceState(state, "");
    else history.pushState(state, "");
    typing = textEdit;
    apply(filters);
  }
  function restore() {
    typing = false;
    apply(history.state?.[key] ?? {});
  }
  input.addEventListener("input", () => save(true));
  input.addEventListener("blur", () => { typing = false; });
  input.addEventListener("keydown", event => { if (event.key === "Enter") typing = false; });
  window.addEventListener("popstate", restore);
  window.addEventListener("pageshow", event => { if (event.persisted) restore(); });
  restore();
  return () => save(false);
}

export function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

export function externalLink(label, url) {
  const link = element("a", label);
  link.href = /^https?:\/\//i.test(url) ? url : "#";
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

export function favoriteButton(reading, paper) {
  const button = element("button", undefined, "read-button");
  button.type = "button";
  button.dataset.readingAction = "favorite";
  function update() {
    const saved = reading.isFavorite(paper.key);
    button.textContent = saved ? "★ 已收藏" : "☆ 收藏";
    button.setAttribute("aria-pressed", saved);
    button.setAttribute("aria-label", `收藏 · ${paper.title}`);
  }
  button.addEventListener("click", () => { reading.toggleFavorite(paper.key, paper.title); update(); });
  update();
  return button;
}
