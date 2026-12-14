import {
  ArrowUpRight, Asterisk, CalendarBlank, CaretDown, CaretLeft, CaretRight, CheckSquare,
  ClockCounterClockwise, List, MagnifyingGlass, OpenAiLogo, Planet, Robot,
  SortDescending, Square, SquaresFour, Stack, Tag, X, ArrowElbowDownLeft,
} from "@phosphor-icons/react";
import { Activity } from "./Activity";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import type { Lens, Overview, RetrievalSummary, Scope, SearchMode, Selection, TagInfo, Turn } from "../types";
import { fmtTs, preview } from "../utils/format";
import { useI18n } from "../i18n";

const PAGE_SIZE = 30;

/** A YYYY-MM-DD string → epoch-second range covering that local calendar day. */
function dayRange(d: string): { since?: number; until?: number } {
  if (!d) return {};
  const start = new Date(`${d}T00:00:00`);
  if (Number.isNaN(start.getTime())) return {};
  const since = Math.floor(start.getTime() / 1000);
  start.setDate(start.getDate() + 1);
  return { since, until: start.getTime() / 1000 };
}

interface Props {
  scope: Scope;
  lens: Lens;
  project: string;
  local: boolean;
  refreshKey: number;
  onSelect: (sel: Selection) => void;
  /** Notify the parent that turn counts changed (e.g. after a bulk delete) so
   *  the scope tab badges can refresh. */
  onCountsChanged?: () => void;
}

type Source = "all" | "top";

function HostIcon({ host }: { host: string }) {
  if (host === "Codex") return <OpenAiLogo weight="bold" className="codex" />;
  if (host === "Antigravity") return <Planet weight="fill" className="agy" />;
  if (host === "Claude Code") return <Asterisk weight="bold" className="claude" />;
  return <Robot />;
}

export function MemoryGrid({ scope, lens, project, local, refreshKey, onSelect, onCountsChanged }: Props) {
  const { t, lang } = useI18n();
  const memory = lens === "memory";
  const [overview, setOverview] = useState<Overview>();
  const [overviewError, setOverviewError] = useState("");
  const [host, setHost] = useState("");
  const searchInput = useRef<HTMLInputElement>(null);
  const gallery = useRef<HTMLElement>(null);
  const [query, setQuery] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [mode, setMode] = useState<SearchMode>("keyword");
  const [activeTag, setActiveTag] = useState<string | null>(null);
  const [source, setSource] = useState<Source>("all");
  const [date, setDate] = useState("");
  const [tags, setTags] = useState<TagInfo[]>([]);
  const [page, setPage] = useState(1);
  const [view, setView] = useState<"grid" | "list">(() => {
    const s = typeof localStorage !== "undefined" ? localStorage.getItem("cm-view") : null;
    return s === "list" ? "list" : "grid";
  });

  useEffect(() => {
    try {
      localStorage.setItem("cm-view", view);
    } catch {
      /* ignore */
    }
  }, [view]);

  const [memItems, setMemItems] = useState<Turn[]>([]);
  const [retItems, setRetItems] = useState<RetrievalSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // batch select + delete (memory lens only)
  const [selectMode, setSelectMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [deleting, setDeleting] = useState(false);
  const [reloadTick, setReloadTick] = useState(0);

  useEffect(() => {
    const focus = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k" && !document.querySelector('[role="dialog"]')) {
        e.preventDefault();
        searchInput.current?.select();
      }
    };
    window.addEventListener("keydown", focus);
    return () => window.removeEventListener("keydown", focus);
  }, []);

  const toggleSelect = (id: string) =>
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const selectAllOnPage = () =>
    setSelectedIds((prev) => {
      const next = new Set(prev);
      memItems.forEach((m) => next.add(m.id));
      return next;
    });
  const exitSelect = () => {
    setSelectMode(false);
    setSelectedIds(new Set());
  };

  // Changing the search scope must never leave an invisible selection armed.
  useEffect(() => {
    setSelectedIds(new Set());
  }, [host, date, activeTag, mode, source, submitted]);

  const handleBulkDelete = async () => {
    const ids = [...selectedIds];
    if (ids.length === 0 || deleting) return;
    if (!window.confirm(t("select.confirm", { n: ids.length }))) return;
    setDeleting(true);
    setError(null);
    try {
      await api.bulkDeleteTurns(scope, ids);
      setSelectedIds(new Set());
      setSelectMode(false);
      setPage(1);
      setReloadTick((x) => x + 1);
      onCountsChanged?.(); // refresh the scope tab badges
    } catch (e) {
      setError(t("select.deleteFail", { e: String(e) }));
    } finally {
      setDeleting(false);
    }
  };

  useEffect(() => {
    if (!memory) return;
    let cancelled = false;
    setOverviewError("");
    api.tags(scope).then((rows) => { if (!cancelled) setTags(rows); }).catch(() => setTags([]));
    api.overview(scope).then((result) => { if (!cancelled) setOverview(result); })
      .catch((e) => { if (!cancelled) setOverviewError(String(e)); });
    return () => { cancelled = true; };
  }, [scope, memory, refreshKey, reloadTick]);

  useEffect(() => {
    gallery.current?.scrollTo(0, 0);
  }, [page]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    (async () => {
      try {
        if (memory) {
          const r = await api.turns({
            scope,
            host: host || undefined,
            referenced: source === "top",
            page,
            pageSize: PAGE_SIZE,
            q: submitted || undefined,
            tag: activeTag || undefined,
            mode,
            ...dayRange(date),
          });
          if (cancelled) return;
          setMemItems(r.items);
          setTotal(r.total);
          if (!r.items.length && page > 1) setPage(1);
        } else {
          const r = await api.retrievals({ scope, page, pageSize: PAGE_SIZE, q: submitted || undefined });
          if (cancelled) return;
          setRetItems(r.items);
          setTotal(r.total);
          if (!r.items.length && page > 1) setPage(1);
        }
      } catch (e) {
        if (cancelled) return;
        setError(String(e));
        setMemItems([]);
        setRetItems([]);
        setTotal(0);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [scope, lens, source, page, submitted, activeTag, mode, date, host, refreshKey, reloadTick]);

  const totalPages = useMemo(() => {
    if (lens === "memory" && mode === "semantic" && submitted) return 1;
    return Math.max(1, Math.ceil(total / PAGE_SIZE));
  }, [total, lens, mode, submitted]);

  const onSearch = (e: React.FormEvent) => {
    e.preventDefault();
    setPage(1);
    if (mode === "semantic") setSource("all");
    setSubmitted(query.trim());
  };

  const onClear = () => {
    setHost("");
    setSource("all");
    setQuery("");
    setSubmitted("");
    setActiveTag(null);
    setDate("");
    setPage(1);
  };

  const sortedTags = useMemo(() => [...tags].sort((a, b) => b.count - a.count), [tags]);
  const hasFilter = Boolean(submitted || activeTag || date || host || source === "top");
  const ranked = memory && mode === "semantic" && Boolean(submitted);
  const count = Object.values(overview?.hosts ?? {}).reduce((sum, n) => sum + n, 0);
  const format = new Intl.DateTimeFormat(lang === "zh" ? "zh-CN" : "en-GB", {
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  });
  const timestamp = (ts: number) => <time title={fmtTs(ts)}>{format.format(ts * 1000)}</time>;
  const searchKey = memory ? "search.memory" : "search.prompts";
  const chooseDay = (d: string) => { setPage(1); setDate(d); };
  const retry = () => setReloadTick((n) => n + 1);

  return (
    <main className="gallery" ref={gallery}>
      <div className="collection">
        <div className="overview">
          <div className="heading">
            <h1>{memory ? project : t("view.retrieval")}</h1>
            <div className="metrics">
              {memory ? overview && <>
                <Stack />{t("status.memories", { n: count.toLocaleString() })}
                <i />{t("sessions", { n: overview.sessions.toLocaleString() })}
              </> : local ? t("localHistory") : t("status.retrievals", { n: total })}
            </div>
          </div>
          {overview && <Activity days={overview.activity} selected={date} onSelect={chooseDay} />}
        </div>
        {memory && <div className="hosts">
          {["", "Codex", "Antigravity", "Claude Code"].map((key) => (
            <button key={key} aria-pressed={key === host} onClick={() => { setHost(key); setPage(1); }}>
              {key && <HostIcon host={key} />}{key || t("allHosts")}
              <small>{key ? overview?.hosts[key] ?? 0 : count}</small>
            </button>
          ))}
        </div>}
        <div className="tools">
          <form className="searchbox" onSubmit={onSearch}>
            <MagnifyingGlass />
            <input ref={searchInput} value={query} onChange={(e) => setQuery(e.target.value)}
              placeholder={t(searchKey)} aria-label={t(searchKey + ".aria")} />
            {query || submitted ? <>
              {query.trim() !== submitted && <button type="submit" aria-label={t("wl.search.go")}><ArrowElbowDownLeft /></button>}
              <button type="button" aria-label={t("clear")} onClick={() => { setSubmitted(""); setQuery(""); setPage(1); }}><X /></button>
            </> : <kbd>{navigator.platform.includes("Mac") ? "⌘ K" : "Ctrl K"}</kbd>}
            {memory && <label className="choice mode">
              {mode === "keyword" ? t("mode.keyword") : t(local ? "ranked" : "mode.semantic")}<CaretDown />
              <select aria-label={t("mode.aria")} value={mode} onChange={(e) => {
                setMode(e.target.value as SearchMode); setPage(1); setSource("all");
              }}>
                <option value="keyword">{t("mode.keyword")}</option>
                <option value="semantic">{t(local ? "ranked" : "mode.semantic")}</option>
              </select>
            </label>}
          </form>
          {memory && <>
            <label className="control choice" title={t("date.aria")} data-on={!!date}>
              <CalendarBlank /><span>{t("date")}</span>
              <input type="date" aria-label={t("date.aria")} value={date}
                onClick={(e) => e.currentTarget.showPicker?.()} onChange={(e) => chooseDay(e.target.value)} />
            </label>
            <label className="control choice" data-on={!!activeTag} title={tags.length ? t("tags") : t("noTags")}>
              <Tag /><span>{t("tags")}</span><CaretDown />
              <select aria-label={t("tags")} value={activeTag ?? ""} onChange={(e) => {
                setPage(1); setActiveTag(e.target.value || null);
              }}>
                <option value="">{t(tags.length ? "source.all" : "noTags")}</option>
                {sortedTags.map((tag) => <option key={tag.name} value={tag.name}>{tag.name} ({tag.count})</option>)}
              </select>
            </label>
            {!ranked && <label className="control choice" title={t("source.aria")} data-on={source === "top"}>
              <SortDescending /><span>{t(source === "top" ? "source.top" : "recent")}</span><CaretDown />
              <select aria-label={t("source.aria")} value={source} onChange={(e) => {
                setPage(1); setSource(e.target.value as Source);
              }}>
                <option value="all">{t("recent")}</option>
                <option value="top">{t("source.top")}</option>
              </select>
            </label>}
            <button className="control" aria-pressed={selectMode} title={t("select.enter")}
              aria-label={t(selectMode ? "select.done" : "select.enter")}
              onClick={() => selectMode ? exitSelect() : setSelectMode(true)}><CheckSquare /></button>
          </>}
          <div className="view-toggle" role="group" aria-label={t("view.layout")}>
            {(["grid", "list"] as const).map((v) => (
              <button key={v} aria-label={t("view." + v)} title={t("view." + v)}
                aria-pressed={view === v} onClick={() => setView(v)}>
                {v === "grid" ? <SquaresFour weight="fill" /> : <List weight="bold" />}
              </button>
            ))}
          </div>
        </div>
        {hasFilter && <div className="results-info">
          {t(memory ? "status.memories" : "status.retrievals", { n: total })}
          {date && <button onClick={() => chooseDay("")}>{date}<X /></button>}
          {activeTag && <button onClick={() => { setActiveTag(null); setPage(1); }}>#{activeTag}<X /></button>}
          {ranked && <span>{t("topMatches")}</span>}
          <button className="link" onClick={onClear}>{t("clear")}</button>
        </div>}
        {selectMode && <div className="batch" aria-busy={deleting}>
          {t("select.count", { n: selectedIds.size })}
          <button className="link" disabled={loading || deleting} onClick={selectAllOnPage}>{t("select.all")}</button>
          <button className="link" onClick={() => setSelectedIds(new Set())}>{t("select.clearSel")}</button>
          <button className="danger-btn" disabled={!selectedIds.size || deleting} onClick={handleBulkDelete}>
            {t(deleting ? "select.deleting" : "select.delete", { n: selectedIds.size })}
          </button>
          <button className="link" onClick={exitSelect}>{t("select.done")}</button>
        </div>}
        {(error || overviewError) && <div className="error">{error || overviewError} <button className="link" onClick={retry}>{t("retry")}</button></div>}
        {loading ? <div className="empty"><span className="spinner" />{t("loading")}</div>
          : !total && !error ? <div className="empty-panel">
            <MagnifyingGlass size={32} />
            <h2>{t(hasFilter ? "empty.noMatch" : memory ? "empty.noMemory" : "empty.noRetrieval")}</h2>
            {(hasFilter || memory || !local) && <p>{t(hasFilter ? "empty.body.filter" : memory ? "empty.body.memory" : "empty.body.retrieval")}</p>}
            {hasFilter && <button className="link" onClick={onClear}>{t("clear")}</button>}
          </div> : (
          <div className={"entries " + view}>
            {memory ? memItems.map((m) => {
              const checked = selectedIds.has(m.id);
              const title = preview(m.user_msg, 125) || m.user_msg.slice(0, 95);
              const excerpt = preview(m.summary || m.assistant_msg, 200);
              return (
                <button className="entry" key={m.id} aria-pressed={selectMode ? checked : undefined}
                  onClick={() => selectMode ? toggleSelect(m.id) : onSelect({ kind: "memory", turn: m })}>
                  <span className="byline">
                    {selectMode && (checked ? <CheckSquare weight="fill" /> : <Square />)}
                    <HostIcon host={m.host ?? ""} />{m.host}
                    {timestamp(m.ts)}
                  </span>
                  <span className="snippet">
                    <strong>{title}</strong>
                    <span>{excerpt || m.assistant_msg.slice(0, 160)}</span>
                  </span>
                  <span className="entry-foot">
                    {m.tags.slice(0, 2).map((tag) => <span className="chip" key={tag.name}>{tag.name}</span>)}
                    {m.tags.length > 2 && <small>+{m.tags.length - 2}</small>}
                    {!!m.retrieval_count && <span title={t("detail.retrievedTimes", { n: m.retrieval_count })}><ClockCounterClockwise /> {m.retrieval_count}</span>}
                    {m.score != null && <small>{m.score.toFixed(2)}</small>}
                    {!selectMode && <ArrowUpRight />}
                  </span>
                </button>
              );
            }) : retItems.map((it) => (
              <button key={it.id} className="entry retrieval" onClick={() => onSelect({ kind: "retrieval", item: it })}>
                <span className="byline"><ClockCounterClockwise />{it.scope_used}{timestamp(it.ts)}</span>
                <span className="snippet"><strong>{preview(it.prompt, 140)}</strong></span>
                <span className="entry-foot">{t("retrieval.hitsCard", { n: it.hit_count })}<ArrowUpRight /></span>
              </button>
            ))}
          </div>
        )}
        {totalPages > 1 && !loading && <div className="pagination">
          <button disabled={page <= 1} onClick={() => setPage(page - 1)}><CaretLeft />{t("page.prev")}</button>
          <span>{page} / {totalPages}</span>
          <button disabled={page >= totalPages} onClick={() => setPage(page + 1)}>{t("page.next")}<CaretRight /></button>
        </div>}
      </div>
    </main>
  );
}
