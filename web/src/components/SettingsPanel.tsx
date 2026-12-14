import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { AppSettings, ScopeInfo } from "../types";
import { useI18n } from "../i18n";

const OPENAI_MODELS = [
  // GPT-5.x series (Responses API)
  { value: "gpt-5.4-nano",  label: "GPT-5.4 nano  ★ fast · low cost" },
  { value: "gpt-5.4-mini",  label: "GPT-5.4 mini" },
  { value: "gpt-5.4",       label: "GPT-5.4  · premium" },
  // GPT-4.1 series
  { value: "gpt-4.1-nano",  label: "GPT-4.1 nano  · low cost" },
  { value: "gpt-4.1-mini",  label: "GPT-4.1 mini" },
  { value: "gpt-4.1",       label: "GPT-4.1" },
  // GPT-4o series
  { value: "gpt-4o-mini",   label: "GPT-4o mini" },
  { value: "gpt-4o",        label: "GPT-4o" },
  // Reasoning models
  { value: "o4-mini",       label: "o4-mini  · reasoning" },
  { value: "o3-mini",       label: "o3-mini  · reasoning" },
  { value: "o3",            label: "o3  · reasoning · premium" },
];

const DEEPSEEK_MODELS = [
  { value: "deepseek-chat",     label: "DeepSeek Chat (V3)  ★ fast · low cost" },
  { value: "deepseek-reasoner", label: "DeepSeek Reasoner (R1)  · reasoning" },
];

const QWEN_MODELS = [
  { value: "qwen-turbo", label: "Qwen Turbo  ★ fast · low cost" },
  { value: "qwen-flash", label: "Qwen Flash  · fastest · lowest cost" },
  { value: "qwen-plus",  label: "Qwen Plus" },
  { value: "qwen-max",   label: "Qwen Max  · premium" },
];

const BACKEND_BASE_URLS: Record<string, string> = {
  openai: "https://api.openai.com/v1",
  deepseek: "https://api.deepseek.com/v1",
  qwen: "https://dashscope.aliyuncs.com/compatible-mode/v1",
};

const OPENAI_EMBEDDING_MODELS = [
  { value: "text-embedding-3-large", label: "text-embedding-3-large  ★ higher accuracy" },
  { value: "text-embedding-3-small", label: "text-embedding-3-small  · fast · low cost" },
];

const VOYAGE_MODELS = [
  { value: "voyage-3.5",      label: "voyage-3.5  ★ latest · general purpose" },
  { value: "voyage-3.5-lite", label: "voyage-3.5-lite  · fast · low cost" },
  { value: "voyage-3",        label: "voyage-3  · previous generation" },
  { value: "voyage-3-lite",   label: "voyage-3-lite  · lightweight" },
  { value: "voyage-code-3",   label: "voyage-code-3  · optimized for code" },
];

const NAV: { id: string; label: string }[] = [
  { id: "projects", label: "settings.sec.projects" },
  { id: "embeddings", label: "settings.sec.embeddings" },
  { id: "injection", label: "settings.sec.injection" },
  { id: "summarization", label: "settings.sec.summarization" },
  { id: "sync", label: "settings.sec.sync" },
];

const DEFAULT_SETTINGS: AppSettings = {
  summary_enabled: false,
  top_k: 5,
  min_score: 0.7,
  scope: "auto",
  summary_backend: "openai",
  openai_api_key_set: false,
  voyage_api_key_set: false,
  deepseek_api_key_set: false,
  qwen_api_key_set: false,
  openai_model: "gpt-5.4-nano",
  openai_base_url: "",
  deepseek_model: "deepseek-chat",
  qwen_model: "qwen-turbo",
  embedding_backend: "voyage",
  openai_embedding_model: "text-embedding-3-large",
  voyage_model: "voyage-3.5",
  sync_enabled: false,
  turso_org: "",
  turso_group: "default",
  sync_url: "",
  turso_api_token_set: false,
  sync_token_set: false,
};

interface Props {
  open: boolean;
  onClose: () => void;
  /** Called after a rescan or visibility change so the tab bar can refresh. */
  onProjectsChanged?: () => void;
}

function KeyRow({
  label,
  isSet,
  pendingKey,
  onChange,
  onClear,
  placeholder,
}: {
  label: string;
  isSet: boolean;
  pendingKey: string | null;
  onChange: (v: string) => void;
  onClear: () => void;
  placeholder: string;
}) {
  const { t } = useI18n();
  return (
    <div className="settings-row">
      <div className="settings-label">
        <span>{label}</span>
        <span className="settings-hint">
          {pendingKey === ""
            ? <span className="settings-key-status unset">{t("settings.key.willRemove")}</span>
            : (isSet || (pendingKey !== null && pendingKey.length > 0))
              ? <span className="settings-key-status set">{t("settings.key.configured")}</span>
              : <span className="settings-key-status unset">{t("settings.key.notset")}</span>}
        </span>
      </div>
      <div className="settings-key-field">
        <input
          className="settings-input settings-input-key"
          type="text"
          value={pendingKey ?? ""}
          onChange={(e) => onChange(e.target.value)}
          placeholder={placeholder}
          autoComplete="off"
        />
        {isSet && pendingKey === null && (
          <button className="settings-key-clear" onClick={onClear} title={t("settings.key.remove")}>✕</button>
        )}
      </div>
    </div>
  );
}

export function SettingsPanel({ open, onClose, onProjectsChanged }: Props) {
  const { t } = useI18n();
  const [settings, setSettings] = useState<AppSettings>(DEFAULT_SETTINGS);
  const [projectScopes, setProjectScopes] = useState<ScopeInfo[]>([]);
  const [scanning, setScanning] = useState(false);
  const [openaiKey, setOpenaiKey] = useState<string | null>(null);
  const [voyageKey, setVoyageKey] = useState<string | null>(null);
  const [deepseekKey, setDeepseekKey] = useState<string | null>(null);
  const [qwenKey, setQwenKey] = useState<string | null>(null);
  const [tursoToken, setTursoToken] = useState<string | null>(null);
  const [syncToken, setSyncToken] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [active, setActive] = useState<string>("embeddings");
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    setError(null);
    setSaved(false);
    setOpenaiKey(null);
    setVoyageKey(null);
    setDeepseekKey(null);
    setQwenKey(null);
    setTursoToken(null);
    setSyncToken(null);
    api
      .getSettings()
      .then((s) => {
        setSettings(s);
        setOpenaiKey(s.openai_api_key_value ?? null);
        setVoyageKey(s.voyage_api_key_value ?? null);
        setDeepseekKey(s.deepseek_api_key_value ?? null);
        setQwenKey(s.qwen_api_key_value ?? null);
        setTursoToken(s.turso_api_token_value || null);
        setSyncToken(s.sync_token_value || null);
      })
      .catch((e) => setError(String(e)))
      .finally(() => setLoading(false));
    api.scopes().then((s) => setProjectScopes(s.scopes)).catch(() => setProjectScopes([]));
  }, [open]);

  const handleRescan = async () => {
    setScanning(true);
    setError(null);
    try {
      const s = await api.rescanProjects();
      setProjectScopes(s.scopes);
      onProjectsChanged?.();
    } catch (e) {
      setError(String(e));
    } finally {
      setScanning(false);
    }
  };

  const toggleProjectHidden = async (id: string, hidden: boolean) => {
    setProjectScopes((list) => list.map((p) => (p.id === id ? { ...p, hidden } : p)));
    try {
      await api.setProjectHidden(id, hidden);
      onProjectsChanged?.();
    } catch (e) {
      setError(String(e));
      setProjectScopes((list) => list.map((p) => (p.id === id ? { ...p, hidden: !hidden } : p)));
    }
  };

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    setSaved(false);
    try {
      const payload: AppSettings = {
        ...settings,
        openai_api_key: openaiKey ?? undefined,
        voyage_api_key: voyageKey ?? undefined,
        deepseek_api_key: deepseekKey ?? undefined,
        qwen_api_key: qwenKey ?? undefined,
        turso_api_token: tursoToken ?? undefined,
        sync_token: syncToken ?? undefined,
      };
      await api.putSettings(payload);
      onProjectsChanged?.();
      setSettings((s) => ({
        ...s,
        openai_api_key_set: openaiKey ? openaiKey.trim().length > 0 : s.openai_api_key_set,
        voyage_api_key_set: voyageKey ? voyageKey.trim().length > 0 : s.voyage_api_key_set,
        deepseek_api_key_set: deepseekKey ? deepseekKey.trim().length > 0 : s.deepseek_api_key_set,
        qwen_api_key_set: qwenKey ? qwenKey.trim().length > 0 : s.qwen_api_key_set,
        turso_api_token_set: tursoToken ? tursoToken.trim().length > 0 : s.turso_api_token_set,
        sync_token_set: syncToken ? syncToken.trim().length > 0 : s.sync_token_set,
      }));
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } catch (e) {
      setError(String(e));
    } finally {
      setSaving(false);
    }
  };

  const isOpenAIBackend = settings.summary_backend === "openai";
  const isDeepSeekBackend = settings.summary_backend === "deepseek";
  const isQwenBackend = settings.summary_backend === "qwen";

  const keyMissing = settings.summary_enabled && (
    (isOpenAIBackend && !settings.openai_api_key_set && !openaiKey?.trim()) ||
    (isDeepSeekBackend && !settings.deepseek_api_key_set && !deepseekKey?.trim()) ||
    (isQwenBackend && !settings.qwen_api_key_set && !qwenKey?.trim())
  );

  if (!open) return null;

  return (
    <div className="settings-overlay" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="settings-panel" ref={panelRef} role="dialog" aria-modal="true" aria-label={t("settings.title")}>
        <div className="settings-header">
          <span className="settings-title">{t("settings.title")}</span>
          <button className="settings-close" onClick={onClose} aria-label={t("close")}>✕</button>
        </div>

        {loading ? (
          <div className="settings-loading">{t("loading")}</div>
        ) : (
          <>
          <div className="settings-layout">
            <nav className="settings-nav" aria-label={t("settings.title")}>
              {NAV.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={`settings-nav-item${active === item.id ? " active" : ""}`}
                  onClick={() => setActive(item.id)}
                  aria-current={active === item.id}
                >
                  {t(item.label)}
                </button>
              ))}
            </nav>

            <div className="settings-content">

            {/* ── Memory directories ── */}
            {active === "projects" && (
            <section className="settings-section">
              <div className="settings-section-title">{t("settings.sec.projects")}</div>
              <p className="settings-subsection-desc">{t("settings.projects.desc")}</p>

              <div className="settings-projects-toolbar">
                <span className="settings-hint">
                  {t("settings.projects.found", {
                    n: projectScopes.filter((p) => p.kind === "project").length,
                  })}
                </span>
                <button type="button" className="ghost-btn" onClick={handleRescan} disabled={scanning}>
                  {scanning ? t("settings.projects.scanning") : t("settings.projects.rescan")}
                </button>
              </div>

              {projectScopes.filter((p) => p.kind === "project").length === 0 ? (
                <div className="settings-project-empty">{t("settings.projects.empty")}</div>
              ) : (
                <div className="settings-project-list">
                  {projectScopes
                    .filter((p) => p.kind === "project")
                    .map((p) => (
                      <div className={`settings-project-row${p.hidden ? " is-hidden" : ""}`} key={p.id}>
                        <div className="settings-project-meta">
                          <span className="settings-project-name">
                            {p.name}
                            {p.is_current && (
                              <span className="settings-project-current">{t("settings.projects.current")}</span>
                            )}
                          </span>
                          <span className="settings-project-path" title={p.root ?? p.dir}>
                            {p.root ?? p.dir}
                          </span>
                        </div>
                        <span className="settings-project-count">
                          {t("settings.projects.turns", { n: p.turn_count })}
                        </span>
                        <button
                          type="button"
                          className={`settings-toggle${!p.hidden ? " on" : ""}`}
                          onClick={() => toggleProjectHidden(p.id, !p.hidden)}
                          aria-pressed={!p.hidden}
                          title={p.hidden ? t("settings.projects.show") : t("settings.projects.hide")}
                        >
                          <span className="settings-toggle-knob" />
                        </button>
                      </div>
                    ))}
                </div>
              )}
            </section>
            )}

            {/* ── Embeddings ── */}
            {active === "embeddings" && (
            <section className="settings-section">
              <div className="settings-section-title">{t("settings.sec.embeddings")}</div>

              <div className="settings-row">
                <div className="settings-label">
                  <span>{t("settings.backend")}</span>
                  <span className="settings-hint">{t("settings.backend.hint.embed")}</span>
                </div>
                <select
                  className="settings-select"
                  value={settings.embedding_backend}
                  onChange={(e) => setSettings((s) => ({ ...s, embedding_backend: e.target.value }))}
                >
                  <option value="local">{t("settings.localRecall")}</option>
                  <option value="voyage">Voyage AI</option>
                  <option value="openai">OpenAI</option>
                </select>
              </div>

              {settings.embedding_backend === "local" && (
                <div className="settings-subsection-desc">{t("settings.localHint")}</div>
              )}
              {settings.embedding_backend === "voyage" && (
                <>
                  <div className="settings-row">
                    <div className="settings-label">
                      <span>{t("settings.voyageModel")}</span>
                    </div>
                    <select
                      className="settings-select"
                      value={settings.voyage_model}
                      onChange={(e) => setSettings((s) => ({ ...s, voyage_model: e.target.value }))}
                    >
                      {VOYAGE_MODELS.map((m) => (
                        <option key={m.value} value={m.value}>{m.label}</option>
                      ))}
                    </select>
                  </div>
                  <KeyRow
                    label="Voyage API key"
                    isSet={settings.voyage_api_key_set}
                    pendingKey={voyageKey}
                    onChange={setVoyageKey}
                    onClear={() => setVoyageKey("")}
                    placeholder="pa-…"
                  />
                  {!settings.voyage_api_key_set && voyageKey === null && (
                    <div className="settings-warning">{t("settings.warn.voyage")}</div>
                  )}
                </>
              )}

              {settings.embedding_backend === "openai" && (
                <>
                  <div className="settings-row">
                    <div className="settings-label">
                      <span>{t("settings.openaiEmbedModel")}</span>
                    </div>
                    <select
                      className="settings-select"
                      value={settings.openai_embedding_model}
                      onChange={(e) => setSettings((s) => ({ ...s, openai_embedding_model: e.target.value }))}
                    >
                      {OPENAI_EMBEDDING_MODELS.map((m) => (
                        <option key={m.value} value={m.value}>{m.label}</option>
                      ))}
                    </select>
                  </div>
                  <KeyRow
                    label="OpenAI API key"
                    isSet={settings.openai_api_key_set}
                    pendingKey={openaiKey}
                    onChange={setOpenaiKey}
                    onClear={() => setOpenaiKey("")}
                    placeholder="sk-…"
                  />
                  {!settings.openai_api_key_set && openaiKey === null && (
                    <div className="settings-warning">{t("settings.warn.openaiEmbed")}</div>
                  )}
                </>
              )}
            </section>
            )}

            {/* ── Memory Injection ── */}
            {active === "injection" && (
            <section className="settings-section">
              <div className="settings-section-title">{t("settings.sec.injection")}</div>

              <div className="settings-row">
                <div className="settings-label">
                  <span>{t("settings.topk")}</span>
                  <span className="settings-hint">{t("settings.topk.hint")}</span>
                </div>
                <div className="settings-control">
                  <input
                    type="range" min={1} max={20} step={1}
                    value={settings.top_k}
                    onChange={(e) => setSettings((s) => ({ ...s, top_k: Number(e.target.value) }))}
                  />
                  <span className="settings-value">{settings.top_k}</span>
                </div>
              </div>

              <div className="settings-row">
                <div className="settings-label">
                  <span>{t("settings.minScore")}</span>
                  <span className="settings-hint">{t("settings.minScore.hint")}</span>
                </div>
                <div className="settings-control">
                  <input
                    type="range" min={0} max={1} step={0.05}
                    value={settings.min_score}
                    onChange={(e) => setSettings((s) => ({ ...s, min_score: Number(e.target.value) }))}
                  />
                  <span className="settings-value">{settings.min_score.toFixed(2)}</span>
                </div>
              </div>

              <div className="settings-row">
                <div className="settings-label">
                  <span>{t("settings.retrScope")}</span>
                  <span className="settings-hint">{t("settings.retrScope.hint")}</span>
                </div>
                <select
                  className="settings-select"
                  value={settings.scope}
                  onChange={(e) => setSettings((s) => ({ ...s, scope: e.target.value }))}
                >
                  <option value="auto">{t("settings.scope.auto")}</option>
                  <option value="global">{t("settings.scope.global")}</option>
                  <option value="project">{t("settings.scope.project")}</option>
                </select>
              </div>
            </section>
            )}

            {/* ── Summarization ── */}
            {active === "summarization" && (
            <section className="settings-section">
              <div className="settings-section-title">{t("settings.sec.summarization")}</div>

              <div className="settings-row">
                <div className="settings-label">
                  <span>{t("settings.enableSummary")}</span>
                  <span className="settings-hint">{t("settings.enableSummary.hint")}</span>
                </div>
                <button
                  className={`settings-toggle${settings.summary_enabled ? " on" : ""}`}
                  onClick={() => setSettings((s) => ({ ...s, summary_enabled: !s.summary_enabled }))}
                  aria-pressed={settings.summary_enabled}
                >
                  <span className="settings-toggle-knob" />
                </button>
              </div>

              <div className="settings-row">
                <div className="settings-label">
                  <span>{t("settings.backend")}</span>
                  <span className="settings-hint">{t("settings.backend.hint.summary")}</span>
                </div>
                <select
                  className="settings-select"
                  value={settings.summary_backend}
                  onChange={(e) => setSettings((s) => ({ ...s, summary_backend: e.target.value }))}
                  disabled={!settings.summary_enabled}
                >
                  <option value="openai">OpenAI</option>
                  <option value="auto">Auto</option>
                  <option value="claude">Claude CLI</option>
                  <option value="deepseek">DeepSeek</option>
                  <option value="qwen">Qwen</option>
                </select>
              </div>

              {/* OpenAI branch */}
              {isOpenAIBackend && (
                <>
                  <div className="settings-row">
                    <div className="settings-label">
                      <span>{t("settings.model")}</span>
                      <span className="settings-hint">{t("settings.model.hint.openai")}</span>
                    </div>
                    <select
                      className="settings-select"
                      value={settings.openai_model}
                      onChange={(e) => setSettings((s) => ({ ...s, openai_model: e.target.value }))}
                      disabled={!settings.summary_enabled}
                    >
                      {OPENAI_MODELS.map((m) => (
                        <option key={m.value} value={m.value}>{m.label}</option>
                      ))}
                    </select>
                  </div>
                  <div className="settings-row">
                    <div className="settings-label">
                      <span>{t("settings.baseUrl")}</span>
                    </div>
                    <span className="settings-static">{BACKEND_BASE_URLS.openai}</span>
                  </div>
                  <KeyRow
                    label="OpenAI API key"
                    isSet={settings.openai_api_key_set}
                    pendingKey={openaiKey}
                    onChange={setOpenaiKey}
                    onClear={() => setOpenaiKey("")}
                    placeholder="sk-…"
                  />
                </>
              )}

              {/* DeepSeek branch */}
              {isDeepSeekBackend && (
                <>
                  <div className="settings-row">
                    <div className="settings-label">
                      <span>{t("settings.model")}</span>
                      <span className="settings-hint">{t("settings.model.hint.deepseek")}</span>
                    </div>
                    <select
                      className="settings-select"
                      value={settings.deepseek_model}
                      onChange={(e) => setSettings((s) => ({ ...s, deepseek_model: e.target.value }))}
                      disabled={!settings.summary_enabled}
                    >
                      {DEEPSEEK_MODELS.map((m) => (
                        <option key={m.value} value={m.value}>{m.label}</option>
                      ))}
                    </select>
                  </div>
                  <div className="settings-row">
                    <div className="settings-label">
                      <span>{t("settings.baseUrl")}</span>
                    </div>
                    <span className="settings-static">{BACKEND_BASE_URLS.deepseek}</span>
                  </div>
                  <KeyRow
                    label="DeepSeek API key"
                    isSet={settings.deepseek_api_key_set}
                    pendingKey={deepseekKey}
                    onChange={setDeepseekKey}
                    onClear={() => setDeepseekKey("")}
                    placeholder="sk-…"
                  />
                </>
              )}

              {/* Qwen branch */}
              {isQwenBackend && (
                <>
                  <div className="settings-row">
                    <div className="settings-label">
                      <span>{t("settings.model")}</span>
                      <span className="settings-hint">{t("settings.model.hint.qwen")}</span>
                    </div>
                    <select
                      className="settings-select"
                      value={settings.qwen_model}
                      onChange={(e) => setSettings((s) => ({ ...s, qwen_model: e.target.value }))}
                      disabled={!settings.summary_enabled}
                    >
                      {QWEN_MODELS.map((m) => (
                        <option key={m.value} value={m.value}>{m.label}</option>
                      ))}
                    </select>
                  </div>
                  <div className="settings-row">
                    <div className="settings-label">
                      <span>{t("settings.baseUrl")}</span>
                    </div>
                    <span className="settings-static">{BACKEND_BASE_URLS.qwen}</span>
                  </div>
                  <KeyRow
                    label="Qwen API key"
                    isSet={settings.qwen_api_key_set}
                    pendingKey={qwenKey}
                    onChange={setQwenKey}
                    onClear={() => setQwenKey("")}
                    placeholder="sk-…"
                  />
                </>
              )}

              {keyMissing && <div className="settings-warning">{t("settings.warn.keyMissing")}</div>}
            </section>
            )}

            {/* ── Cloud sync (Turso) ── */}
            {active === "sync" && (
            <section className="settings-section">
              <div className="settings-section-title">{t("settings.sec.sync")}</div>

              {/* Group A — sync the global store to an existing database */}
              <div className="settings-subsection">
                <div className="settings-subsection-title">{t("settings.sync.global.title")}</div>
                <p className="settings-subsection-desc">{t("settings.sync.global.desc")}</p>

                <div className="settings-row">
                  <div className="settings-label">
                    <span>{t("settings.enableSync")}</span>
                  </div>
                  <button
                    className={`settings-toggle${settings.sync_enabled ? " on" : ""}`}
                    onClick={() => setSettings((s) => ({ ...s, sync_enabled: !s.sync_enabled }))}
                    aria-pressed={settings.sync_enabled}
                  >
                    <span className="settings-toggle-knob" />
                  </button>
                </div>

                <div className="settings-row">
                  <div className="settings-label">
                    <span>{t("settings.syncUrl")}</span>
                    <span className="settings-hint">{t("settings.syncUrl.hint")}</span>
                  </div>
                  <input
                    className="settings-input"
                    type="text"
                    value={settings.sync_url}
                    onChange={(e) => setSettings((s) => ({ ...s, sync_url: e.target.value }))}
                    placeholder="libsql://…turso.io"
                    autoComplete="off"
                  />
                </div>

                <KeyRow
                  label="Global sync token"
                  isSet={settings.sync_token_set}
                  pendingKey={syncToken}
                  onChange={setSyncToken}
                  onClear={() => setSyncToken("")}
                  placeholder="eyJhbGci…"
                />

                {settings.sync_enabled &&
                  (!settings.sync_url.trim() || (!settings.sync_token_set && !syncToken?.trim())) && (
                    <div className="settings-warning">{t("settings.warn.syncGlobal")}</div>
                  )}
              </div>

              {/* Group B — credentials to auto-provision per-project databases */}
              <div className="settings-subsection">
                <div className="settings-subsection-title">{t("settings.sync.provision.title")}</div>
                <p className="settings-subsection-desc">{t("settings.sync.provision.desc")}</p>

                <KeyRow
                  label="Turso API token"
                  isSet={settings.turso_api_token_set}
                  pendingKey={tursoToken}
                  onChange={setTursoToken}
                  onClear={() => setTursoToken("")}
                  placeholder="eyJhbGci…"
                />

                <div className="settings-row">
                  <div className="settings-label">
                    <span>{t("settings.tursoOrg")}</span>
                    <span className="settings-hint">{t("settings.tursoOrg.hint")}</span>
                  </div>
                  <input
                    className="settings-input"
                    type="text"
                    value={settings.turso_org}
                    onChange={(e) => setSettings((s) => ({ ...s, turso_org: e.target.value }))}
                    placeholder="my-org"
                    autoComplete="off"
                  />
                </div>

                <div className="settings-row">
                  <div className="settings-label">
                    <span>{t("settings.tursoGroup")}</span>
                    <span className="settings-hint">{t("settings.tursoGroup.hint")}</span>
                  </div>
                  <input
                    className="settings-input"
                    type="text"
                    value={settings.turso_group}
                    onChange={(e) => setSettings((s) => ({ ...s, turso_group: e.target.value }))}
                    placeholder="default"
                    autoComplete="off"
                  />
                </div>
              </div>
            </section>
            )}

            {error && <div className="settings-error">{error}</div>}
            </div>
          </div>

          <div className="settings-footer">
            <button className="settings-cancel" onClick={onClose}>{t("settings.cancel")}</button>
            <button
              className={`settings-save${saved ? " saved" : ""}`}
              onClick={handleSave}
              disabled={saving}
            >
              {saved ? t("settings.saved") : saving ? t("settings.saving") : t("settings.save")}
            </button>
          </div>
          </>
        )}
      </div>
    </div>
  );
}
