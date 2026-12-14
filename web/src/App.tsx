import {
  ArrowClockwise, BookOpenText, Cat, CaretRight, ClockCounterClockwise, Folder,
  GearSix, Globe, Moon, Question, SidebarSimple, Stack, Sun, X,
} from "@phosphor-icons/react";
import { useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { api } from "./api";
import type { Lens, Scope, ScopesResponse, Selection, Turn } from "./types";
import { MemoryGrid } from "./components/MemoryGrid";
import { MemoryDetail } from "./components/MemoryDetail";
import { SettingsPanel } from "./components/SettingsPanel";
import { HelpModal } from "./components/HelpModal";
import { WorklogView } from "./components/WorklogView";
import { useI18n } from "./i18n";

export default function App() {
  const { t, lang, setLang } = useI18n();
  const [scopes, setScopes] = useState<ScopesResponse | null>(null);
  const [scope, setScope] = useState<Scope>("global");
  const [lens, setLens] = useState<Lens>("memory");
  const [selection, setSelection] = useState<Selection | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [theme, setTheme] = useState<"dark" | "light">(() => {
    const stored = typeof localStorage !== "undefined" ? localStorage.getItem("cm-theme") : null;
    if (stored === "light" || stored === "dark") return stored;
    if (typeof window !== "undefined" && window.matchMedia?.("(prefers-color-scheme: light)").matches) {
      return "light";
    }
    return "dark";
  });

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem("cm-theme", theme);
    } catch {
      /* ignore */
    }
  }, [theme]);

  const [error, setError] = useState("");
  const [collapsed, setCollapsed] = useState(false);
  const [mobileNav, setMobileNav] = useState(false);
  const [revision, setRevision] = useState(0);
  const reloadScopes = () => setRevision((n) => n + 1);

  useEffect(() => {
    let cancelled = false;
    setError("");
    api.scopes().then((s) => {
      if (cancelled) return;
      const visible = s.scopes.filter((x) => !x.hidden);
      const current = visible.find((x) => x.id === s.current_id && x.turn_count > 0);
      setScope((id) => scopes && visible.some((x) => x.id === id) ? id : current?.id ?? "global");
      setScopes(s);
    }).catch((e) => { if (!cancelled) setError(String(e)); });
    return () => { cancelled = true; };
  }, [revision]);

  useEffect(() => {
    const close = (e: KeyboardEvent) => { if (e.key === "Escape") setMobileNav(false); };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, []);

  const visibleScopes = useMemo(() => scopes?.scopes.filter((s) => !s.hidden) ?? [], [scopes]);
  const activeScope = useMemo(
    () => scopes?.scopes.find((s) => s.id === scope) ?? null,
    [scopes, scope],
  );
  const project = activeScope?.kind === "project" ? activeScope.name : t("scope.all");
  const local = scopes?.embedding_backend === "local";
  const navigation = { memory: Stack, retrieval: ClockCounterClockwise, worklog: BookOpenText };

  useEffect(() => {
    document.title = lens === "worklog" ? t("view.worklog") + " · OpenLynx" : project + " · OpenLynx";
  }, [project, lens, lang]);

  const refresh = () => {
    reloadScopes();
    setRefreshKey((k) => k + 1);
  };

  return (
    <div className={`layout${collapsed ? " collapsed" : ""}${mobileNav ? " mobile-open" : ""}`}>
      {mobileNav && <button className="scrim" aria-label={t("close")} onClick={() => setMobileNav(false)} />}
      <aside className="sidebar">
        <div className="brand">
          <span><Cat weight="fill" size={23} /></span>OpenLynx
          <button className="icon-btn mobile-close" aria-label={t("close")} onClick={() => setMobileNav(false)}><X /></button>
        </div>
        <nav>
          {(Object.keys(navigation) as Lens[]).map((key) => {
            const Icon = navigation[key];
            return <button key={key} aria-current={lens === key ? "page" : undefined}
              title={t("view." + key + ".title")}
              onClick={() => { setLens(key); setMobileNav(false); }}>
              <Icon weight={lens === key ? "fill" : "regular"} />{t("view." + key)}
            </button>;
          })}
        </nav>
        <div className="project-label">{t("projects")}</div>
        <div className="stores">
          {visibleScopes.map((s) => {
            const Icon = s.kind === "global" ? Globe : Folder;
            const active = scope === s.id && lens !== "worklog";
            return <button key={s.id} aria-current={active || undefined} title={s.root ?? s.dir}
              onClick={() => { setScope(s.id); if (lens === "worklog") setLens("memory"); setMobileNav(false); }}>
              <Icon weight={active ? "fill" : "regular"} />
              <span>{s.kind === "global" ? t("scope.all") : s.name}</span><small>{s.turn_count.toLocaleString()}</small>
            </button>;
          })}
        </div>
        <footer>
          <button onClick={() => { setMobileNav(false); setHelpOpen(true); }}><Question />{t("action.help")}</button>
          <button onClick={() => { setMobileNav(false); setSettingsOpen(true); }}><GearSix />{t("action.settings")}</button>
        </footer>
      </aside>
      <section className="workspace">
        <header className="topbar">
          <button className="icon-btn" title={t("sidebar")} aria-label={t("sidebar")}
            onClick={() => matchMedia("(max-width: 800px)").matches ? setMobileNav(true) : setCollapsed(!collapsed)}>
            <SidebarSimple />
          </button>
          <span className="divider" />
          <span className="crumb">{t("view." + lens)}</span>
          {lens !== "worklog" && activeScope && <><CaretRight size={13} /><strong>{project}</strong></>}
          <div className="utilities">
            {scopes && <span className="backend">{local ? t("local") : scopes.embedding_backend}</span>}
            <button className="icon-btn" onClick={refresh} aria-label={t("refresh")} title={t("refresh")}><ArrowClockwise /></button>
            <button className="icon-btn lang" onClick={() => setLang(lang === "en" ? "zh" : "en")}
              title={t("lang.title")} aria-label={t("lang.title")}>{lang === "en" ? "中" : "EN"}</button>
            <button className="icon-btn" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
              title={theme === "dark" ? t("theme.toLight") : t("theme.toDark")} aria-label={t("theme.aria")}>
              {theme === "dark" ? <Sun /> : <Moon />}
            </button>
          </div>
        </header>
        {error && <div className="error">{error} <button className="link" onClick={reloadScopes}>{t("retry")}</button></div>}
        {lens === "worklog" ? <WorklogView key={refreshKey} /> : activeScope ? (
          <MemoryGrid key={scope + lens} scope={scope} lens={lens} project={project} local={local}
            refreshKey={refreshKey} onSelect={setSelection} onCountsChanged={reloadScopes} />
        ) : !error && <div className="empty">{t("loading")}</div>}
      </section>

      <SettingsPanel
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        onProjectsChanged={reloadScopes}
      />
      {helpOpen && <HelpModal onClose={() => setHelpOpen(false)} />}

      {selection && (
        <Drawer onClose={() => setSelection(null)}>
          <MemoryDetail
            selection={selection}
            summaryEnabled={Boolean(scopes?.summary_enabled)}
            scope={scope}
            onChanged={() => setRefreshKey((k) => k + 1)}
            onDeleted={() => {
              setSelection(null);
              setRefreshKey((k) => k + 1);
              // a delete changes the tab's memory count — refresh the badges too
              reloadScopes();
            }}
            onOpenMemory={(turn: Turn) => setSelection({ kind: "memory", turn })}
          />
        </Drawer>
      )}
    </div>
  );
}

function Drawer({ children, onClose }: { children: ReactNode; onClose: () => void }) {
  const { t } = useI18n();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
        <button autoFocus className="drawer-close" onClick={onClose} aria-label={t("close")}>
          <X />
        </button>
        {children}
      </aside>
    </div>
  );
}
