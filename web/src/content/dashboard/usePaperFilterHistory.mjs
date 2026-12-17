import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

const HISTORY_KEY = "paperreadingFilters";

export const DEFAULT_PAPER_FILTERS = {
  input: "", keywordInput: "", excludeInput: "", keywordScope: "all", authorInput: "", subtopics: false,
  topics: [], programInput: "", listInput: "", status: "all", recognitionLabel: null,
  scoreScale: "all", selectionScale: null, selection: "all", order: "desc", page: 0,
};

function readFilters(state) {
  const programInput = new URLSearchParams(window.location.search).get("programTopic")?.slice(0, 200) ?? "";
  const filters = { ...DEFAULT_PAPER_FILTERS, programInput, ...state?.[HISTORY_KEY] };
  // Migrate legacy presentation selections once, so clearing the badge also
  // clears the selection when the user returns with Back or Forward.
  if (["Oral", "Highlight", "Poster", "Spotlight", "Award Candidate"].includes(filters.status)) {
    filters.recognitionLabel ??= filters.status;
    filters.status = "all";
  }
  return filters;
}

export function usePaperFilterHistory(defaultTopicMode) {
  const [filters, setFilters] = useState(() => readFilters(window.history.state));
  const current = useRef(filters);
  const typing = useRef(null);
  const previousPreference = useRef();
  const finishTyping = useCallback(() => { typing.current = null; }, []);

  useLayoutEffect(() => {
    const reload = previousPreference.current === undefined
      && window.performance.getEntriesByType("navigation")[0]?.type === "reload";
    const preferenceChanged = previousPreference.current !== undefined
      && previousPreference.current !== defaultTopicMode;
    previousPreference.current = defaultTopicMode;
    const previous = current.current;
    if ((!reload && !preferenceChanged) || previous.topicMode == null || previous.topicMode === defaultTopicMode) return;

    // Update the active entry without altering filters saved in earlier entries.
    const next = { ...previous, topicMode: defaultTopicMode, page: 0 };
    window.history.replaceState({ ...window.history.state, [HISTORY_KEY]: next }, "");
    typing.current = null;
    current.current = next;
    setFilters(next);
  }, [defaultTopicMode]);

  useEffect(() => {
    function restore(event) {
      typing.current = null;
      current.current = readFilters(event.state);
      setFilters(current.current);
    }
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, []);

  function recordFilters(changes, field) {
    const previous = { ...current.current, topicMode: current.current.topicMode ?? defaultTopicMode };
    const sameQuery = field && changes[field].trim() === previous[field].trim();
    const next = { ...previous, page: sameQuery ? previous.page : 0, ...changes };
    if (Object.keys(next).every(key => next[key] === previous[key])) return;

    // Search requests trim the input. Keep the editable text without adding a duplicate result to history.
    const replace = sameQuery || (field && typing.current === field);
    const state = { ...window.history.state, [HISTORY_KEY]: next };
    if (replace) window.history.replaceState(state, "");
    else {
      // Pin the mode before creating a history entry so a later preference change cannot alter it.
      if (current.current.topicMode == null) {
        window.history.replaceState({ ...window.history.state, [HISTORY_KEY]: previous }, "");
      }
      window.history.pushState(state, "");
    }
    if (!sameQuery) typing.current = field ?? null;
    current.current = next;
    setFilters(next);
  }

  return [filters, recordFilters, finishTyping];
}
