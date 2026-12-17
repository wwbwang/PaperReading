import { browserStorage } from "/author-assets/paper-reading-state.mjs";

export const SAVED_TOPICS_KEY = "paperreading.saved-topics.v1";

export function readTopics() {
  try {
    const topics = JSON.parse(browserStorage()?.getItem(SAVED_TOPICS_KEY) ?? "[]");
    return Array.isArray(topics) ? topics.filter(topic => typeof topic?.id === "string"
      && typeof topic.name === "string" && typeof topic.q === "string"
      && typeof topic.venue === "string" && typeof topic.year === "string"
      && typeof topic.expand === "boolean") : [];
  } catch { return []; }
}

export function writeTopics(topics) {
  browserStorage().setItem(SAVED_TOPICS_KEY, JSON.stringify(topics));
}

export function topicParams(topic) {
  const params = new URLSearchParams({ q: topic.q });
  if (topic.venue) params.set("venue", topic.venue);
  if (topic.year) params.set("year", topic.year);
  for (const key of ["area", "method", "presentation", "award", "decision", "evidence", "sort"]) {
    if (typeof topic[key] === "string" && topic[key]) params.set(key, topic[key]);
  }
  if (topic.author === true) params.set("author", "1");
  else if (topic.expand) params.set("expand", "1");
  return params;
}
