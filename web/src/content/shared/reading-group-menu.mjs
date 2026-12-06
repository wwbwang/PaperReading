import { PAPER_READING_PREFIX, READING_GROUPS_KEY } from "./paper-reading-state.mjs";

let dismissMenu;

export function openReadingGroupMenu(event, reading, paper, onChange) {
  if (event.type === "contextmenu") {
    const selection = document.getSelection();
    const selectedText = selection && !selection.isCollapsed && selection.containsNode(event.target, true);
    if (selectedText || event.target.closest("a[href], input, textarea, select, [contenteditable]:not([contenteditable='false'])")) return;
  }
  event.preventDefault();
  event.stopPropagation();
  dismissMenu?.();

  const trigger = event.currentTarget;
  const previousFocus = document.activeElement;
  const menu = document.createElement("div");
  menu.popover = "manual";
  const listeners = new AbortController();
  const attachment = new MutationObserver(() => {
    if (!trigger.isConnected) dismiss();
  });
  function dismiss() {
    attachment.disconnect();
    listeners.abort();
    menu.remove();
    dismissMenu = undefined;
  }
  menu.setAttribute("role", "group");
  menu.setAttribute("aria-label", "添加到待阅读分组");
  Object.assign(menu.style, {
    position: "fixed", inset: "auto", margin: "0", padding: "8px",
    maxHeight: "min(360px, calc(100vh - 16px))", overflow: "auto",
    width: "min(240px, calc(100vw - 16px))", boxSizing: "border-box",
    border: "1px solid GrayText", borderRadius: "10px",
    background: "Canvas", color: "CanvasText", boxShadow: "0 6px 24px #0003",
  });

  function option(text, action, checked) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = text;
    if (checked !== undefined) button.setAttribute("aria-pressed", String(checked));
    Object.assign(button.style, {
      display: "block", width: "100%", padding: "8px", textAlign: "left",
      overflowWrap: "anywhere", cursor: "pointer", font: "inherit",
    });
    button.addEventListener("click", () => {
      dismiss();
      action();
      (trigger instanceof HTMLButtonElement ? trigger : previousFocus)?.focus({ preventScroll: true });
      onChange();
    });
    menu.append(button);
  }

  const title = document.createElement("strong");
  title.textContent = "待阅读分组";
  title.style.display = "block";
  title.style.padding = "4px 8px 8px";
  menu.append(title);
  const memberships = new Set(reading.paperGroups(paper.key));
  for (const { id, name } of reading.groups()) {
    const checked = memberships.has(id);
    option(checked ? `✓ ${name}` : name, () => {
      if (checked) reading.removeFromGroup(paper.key, id);
      else reading.addToGroup(paper, id);
    }, checked);
  }
  option("＋ 新建分组并加入", () => {
    const name = window.prompt("分组名称");
    if (name === null) return;
    const group = reading.createGroup(name);
    if (group) reading.addToGroup(paper, group.id);
    else window.alert("请输入非空且未使用的分组名称。");
  });
  document.body.append(menu);
  try {
    menu.showPopover();
  } catch {
    menu.removeAttribute("popover");
    menu.style.zIndex = "1000";
  }
  attachment.observe(document.body, { childList: true, subtree: true });
  dismissMenu = dismiss;
  menu.addEventListener("focusout", event => {
    if (!menu.contains(event.relatedTarget)) dismiss();
  }, { signal: listeners.signal });
  document.addEventListener("pointerdown", event => {
    if (!menu.contains(event.target)) dismiss();
  }, { capture: true, signal: listeners.signal });
  window.addEventListener("storage", event => {
    if (event.key === null || event.key === READING_GROUPS_KEY || event.key.startsWith(PAPER_READING_PREFIX)) dismiss();
  }, { signal: listeners.signal });
  window.addEventListener("pagehide", dismiss, { signal: listeners.signal });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      event.preventDefault();
      dismiss();
      previousFocus?.focus({ preventScroll: true });
    }
  }, { signal: listeners.signal });
  const bounds = trigger.getBoundingClientRect();
  const x = event.clientX || bounds.left;
  const y = event.clientY || bounds.bottom;
  menu.style.left = `${Math.max(8, Math.min(x, document.documentElement.clientWidth - menu.offsetWidth - 8))}px`;
  menu.style.top = `${Math.max(8, Math.min(y, window.innerHeight - menu.offsetHeight - 8))}px`;
  menu.querySelector("button").focus({ preventScroll: true });
}
