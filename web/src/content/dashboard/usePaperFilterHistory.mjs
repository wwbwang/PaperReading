import { useCallback, useEffect, useRef, useState } from "react";

const HISTORY_KEY = "paperreadingFilters";

export const DEFAULT_PAPER_FILTERS = {
  input: "", keywordInput: "", excludeInput: "", keywordScope: "all", authorInput: "", subtopics: false,
  topics: [], listInput: "", status: "all", recognitionLabel: null,
  scoreScale: "all", selectionScale: null, selection: "all", order: "desc", page: 0,
};

function readFilters(state) {
  return { ...DEFAULT_PAPER_FILTERS, ...state?.[HISTORY_KEY] };
}

export function usePaperFilterHistory() {
  const [filters, setFilters] = useState(() => readFilters(window.history.state));
  const current = useRef(filters);
  const typing = useRef(null);
  const finishTyping = useCallback(() => { typing.current = null; }, []);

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
    const previous = current.current;
    const next = { ...previous, page: 0, ...changes };
    if (Object.keys(next).every(key => next[key] === previous[key])) return;

    const replace = field && typing.current === field;
    const state = { ...window.history.state, [HISTORY_KEY]: next };
    if (replace) window.history.replaceState(state, "");
    else window.history.pushState(state, "");
    typing.current = field ?? null;
    current.current = next;
    setFilters(next);
  }

  return [filters, recordFilters, finishTyping];
}
