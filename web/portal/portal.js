const cards = [...document.querySelectorAll("article.conference")];
const tabs = [...document.querySelectorAll(".category-tabs button")];
const search = document.querySelector("#venue-search");
const year = document.querySelector("#library-year");
const saved = history.state?.paperreadingLibrary;
let kind = tabs.some(tab => tab.dataset.kind === saved?.kind) ? saved.kind : "all";
if (typeof saved?.query === "string") search.value = saved.query;
if (Array.from(year.options).some(option => option.value === saved?.year)) year.value = saved.year;
const normalize = value => value.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
function filter() {
  for (const tab of tabs) tab.setAttribute("aria-pressed", String(tab.dataset.kind === kind));
  let count = 0;
  const terms = search.value.trim().split(/\s+/u).map(normalize).filter(Boolean);
  for (const card of cards) {
    const label = card.querySelector("h3").textContent;
    const aliases = { NeurIPS: "NIPS", TPAMI: "PAMI", "Pattern Recognition": "PR" };
    const text = normalize([label, card.querySelector(".venue-name").textContent, aliases[label] || ""].join(" "));
    card.hidden = (kind !== "all" && card.dataset.kind !== kind) || !terms.every(term => text.includes(term));
    if (!card.hidden) count++;
    for (const link of card.querySelectorAll(".year-card")) link.hidden = year.value !== "all" && link.dataset.year !== year.value;
  }
  document.querySelector("#venue-count").textContent = `${count} 个来源`;
  document.querySelector("#no-venues").hidden = count !== 0;
  document.querySelector("#reset-library").hidden = !search.value && kind === "all" && year.value === "all";
}
function update() {
  history.replaceState({ ...history.state, paperreadingLibrary: { query: search.value, year: year.value, kind } }, "");
  filter();
}
for (const button of tabs) button.addEventListener("click", () => {
  kind = button.dataset.kind;
  update();
});
search.addEventListener("input", update);
year.addEventListener("change", update);
document.querySelector("#reset-library").addEventListener("click", () => {
  search.value = "";
  year.value = "all";
  document.querySelector('.category-tabs button[data-kind="all"]').click();
  search.focus();
});
filter();
