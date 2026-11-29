import { useEffect, useRef, useState } from "react";
import { searchPaperResults } from "./paper-loader.mjs";

const RECENT_SEARCH_LIMIT = 6;

export function usePaperSearch(metadata, query, keywords = "", keywordScope = "all", authors = "", topics = [], topicMode = "all", exclude = "", subtopics = false) {
  const topicsKey = JSON.stringify([topics, topics.length ? topicMode : "all"]);
  const key = JSON.stringify([metadata.venue, metadata.year, metadata.revision, query.trim(), keywords.trim(), keywordScope, authors.trim(), topicsKey, exclude.trim(), subtopics]);
  const active = Boolean(query.trim() || keywords.trim() || authors.trim() || topics.length || exclude.trim());
  const previousTopicsKey = useRef(topicsKey);
  const [recent, setRecent] = useState(() => new Map());
  const [failure, setFailure] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const result = active ? recent.get(key) : null;
  const error = active && failure?.key === key ? failure.message : null;
  useEffect(() => {
    const topicsChanged = previousTopicsKey.current !== topicsKey;
    previousTopicsKey.current = topicsKey;
    if (!active || result) return;
    const controller = new AbortController();
    setFailure(null);
    const request = () => {
      searchPaperResults(metadata, query, controller.signal, keywords, keywordScope, authors, topics, topicMode, exclude, subtopics).then(value => {
        if (controller.signal.aborted) return;
        setRecent(previous => {
          const next = new Map(previous).set(key, value);
          if (next.size > RECENT_SEARCH_LIMIT) next.delete(next.keys().next().value);
          return next;
        });
      }).catch(error => {
        if (!controller.signal.aborted) setFailure({ key, message: error.message });
      });
    };
    // Only typing needs a debounce. Topic buttons should apply immediately.
    const timer = topicsChanged ? null : setTimeout(request, 200);
    if (topicsChanged) request();
    return () => { clearTimeout(timer); controller.abort(); };
  }, [metadata, key, topicsKey, active, attempt, result]);
  return {
    active,
    ids: result?.ids ?? null,
    matches: result?.matches ?? null,
    loading: active && !result && !error,
    error,
    retry: () => setAttempt(value => value + 1),
  };
}
