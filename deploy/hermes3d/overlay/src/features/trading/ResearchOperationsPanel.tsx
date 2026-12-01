"use client";

import { useCallback, useEffect, useState } from "react";

const OPERATIONS_URL = "/api/trading-runtime?resource=research-operations";
const OFFICE_LOCALE_STORAGE_KEY = "hermes3d-office-locale";
const REFRESH_MS = 10_000;

type OfficeLocale = "th" | "en";
type PanelStatus = "loading" | "ready" | "error";

type Counter = {
  current?: number | null;
  required?: number | null;
};

type CandidateV2Health = {
  operational_state?: string;
  watcher_state?: string;
  integrity_state?: string;
  policy_name?: string;
  source_accumulator_state?: string | null;
  observed_at?: string;
  last_success_at?: string | null;
  heartbeat_age_seconds?: number | null;
  market_data_lag_seconds?: number | null;
  issues?: string[];
  promotion_allowed?: boolean;
  counts?: {
    candidate_v2_closed?: number | null;
    canonical_rule_based_closed?: number | null;
  };
  metrics?: {
    candidate_v2?: {
      expectancy_r?: number | null;
      profit_factor?: number | null;
      max_drawdown_r?: number | null;
    };
    baseline?: {
      expectancy_r?: number | null;
      profit_factor?: number | null;
      max_drawdown_r?: number | null;
    };
  };
};

type MilestoneEntry = {
  milestone_signals?: number;
  observed_signals?: number;
  capture_mode?: string;
  recorded_at?: string;
  evidence_stage?: string | null;
  promotion?: {
    state?: string | null;
  };
  performance_gate?: {
    policy_metrics?: {
      expectancy_r?: number | null;
      profit_factor?: number | null;
      max_drawdown_r?: number | null;
      total_realized_r?: number | null;
    };
  };
};

type PortfolioAccount = {
  equity_usdt?: number | null;
  return_fraction?: number | null;
  max_sampled_drawdown?: number | null;
  closed_trades?: number | null;
  open_positions?: number | null;
  circuit_breaker_latched?: boolean;
  equity_history?: { hour_ms: number; equity_usdt: number }[];
};
type PortfolioOOS = {
  operational_state?: string;
  observed_hours?: number;
  frozen_at?: string;
  observed_at?: string;
  last_processed_until_ms?: number | null;
  accounts?: Record<string, PortfolioAccount>;
};

type PortfolioGate = {
  state?: string;
  reason?: string | null;
  observed_hours?: number;
  required_hours?: number;
  evaluation_end_exclusive_ms?: number;
  gates?: Record<string, string>;
  metrics?: Record<string, {
    closed_trades?: number;
    profit_factor?: number | null;
    profit_factor_unbounded?: boolean;
    expectancy_usdt?: number | null;
    sharpe_daily_annualized?: number | null;
    sortino_daily_annualized?: number | null;
  }>;
};
function PortfolioGatePanel({ gate, locale }: { gate?: PortfolioGate; locale: OfficeLocale }) {
  const th = locale === "th";
  const state = gate?.state ?? "NOT_CONFIGURED";
  const c = gate?.metrics?.candidate_v2;
  const fmt = (n?: number | null) => n == null ? "-" : n.toFixed(2);
  const names: Record<string, string> = th ? {
    evidence_integrity: "ความสมบูรณ์ของหลักฐาน",
    fixed_horizon: "ครบระยะประเมิน",
    sample_size: "จำนวนตัวอย่าง",
    net_profitability: "กำไรสุทธิ",
    profit_factor: "Profit Factor",
    sharpe: "Sharpe Ratio",
    portfolio_risk: "ความเสี่ยงพอร์ต",
    cost_stress: "ทนต่อต้นทุนสูง",
    relative_return: "ผลตอบแทนเทียบระบบเดิม",
    entry_regime_coverage: "สภาวะตลาดของเทรด",
    statistical_confidence: "ความเชื่อมั่นทางสถิติ",
  } : {};
  return (
    <div data-research-portfolio-gate className="space-y-1 rounded border border-violet-300/25 p-2">
      <div className="font-semibold">{th ? "เกณฑ์ประเมินพอร์ต 5.7.8" : "Portfolio Promotion Gate 5.7.8"}</div>
      <strong className="break-words text-amber-200">{state}</strong>
      {gate?.reason ? <div className="break-words">{gate.reason}</div> : null}
      <div>{th ? "ชั่วโมงประเมิน" : "Evaluation hours"}: {gate?.observed_hours ?? "-"} / {gate?.required_hours ?? "-"}</div>
      <div className="break-words">{th ? "สิ้นสุดการประเมิน" : "Fixed endpoint"}: {
        gate?.evaluation_end_exclusive_ms == null ? "-" : timestampText(new Date(gate.evaluation_end_exclusive_ms).toISOString())
      }</div>
      <div>{th ? "เทรดปิด V2" : "V2 closed"}: {c?.closed_trades ?? "-"} / 100</div>
      <div>PF: {c?.profit_factor_unbounded ? "∞" : fmt(c?.profit_factor)} · Exp: {fmt(c?.expectancy_usdt)}</div>
      <div>Sharpe: {fmt(c?.sharpe_daily_annualized)} · Sortino: {fmt(c?.sortino_daily_annualized)}</div>
      {Object.entries(gate?.gates ?? {}).map(([name, value]) => (
        <div key={name} className="flex justify-between gap-2">
          <span className="min-w-0 break-words">{names[name] ?? name.replace(/_/g, " ")}</span>
          <span className={value === "PASS" ? "text-green-300" : value === "FAIL" ? "text-red-300" : "text-amber-200"}>{value}</span>
        </div>
      ))}
      <div className="break-words text-amber-200">{th ? "พิจารณาโดยมนุษย์เท่านั้น — ไม่อนุญาตให้ส่งออเดอร์" : "Human review only — no execution authorization"}</div>
    </div>
  );
}

type ShadowState = {
  state?: string;
  gate_state?: string;
  reason?: string | null;
  observed_hours?: number;
  missing_hours?: number;
  reference_entries?: number;
  filtered_entries?: number;
  entry_acceptance_fraction?: number | null;
  latest?: {
    recorded_at_ms?: number;
    comparisons?: {
      strategy_id: string;
      reference: { action: string };
      candidate: { action: string; reasons: string[] };
    }[];
  } | null;
};

function ShadowPanel({ shadow, locale }: { shadow?: ShadowState; locale: OfficeLocale }) {
  const th = locale === "th";
  const pct = shadow?.entry_acceptance_fraction;
  return (
    <div data-research-shadow className="space-y-1 rounded border border-violet-300/25 p-2">
      <div className="font-semibold">{th ? "Shadow Trading 5.8.0 — ระบบสังเกตการณ์" : "Shadow Trading 5.8.0 — Observation"}</div>
      <strong className="break-words text-amber-200">{shadow?.state ?? "NOT_CONFIGURED"}</strong>
      <div>Gate: {shadow?.gate_state ?? "-"}</div>
      {shadow?.reason ? <div className="break-words">{shadow.reason}</div> : null}
      <div>{th ? "ชั่วโมงสังเกต / ขาดหาย" : "Observed / missing hours"}: {shadow?.observed_hours ?? "-"} / {shadow?.missing_hours ?? "-"}</div>
      <div>{th ? "สัญญาณอ้างอิง / ถูกกรอง" : "Reference entries / filtered"}: {shadow?.reference_entries ?? "-"} / {shadow?.filtered_entries ?? "-"}</div>
      <div>{th ? "อัตรายอมรับ Entry" : "Entry acceptance"}: {pct == null ? "-" : (pct * 100).toFixed(2) + "%"}</div>
      {shadow?.latest?.recorded_at_ms != null ? <div>{timestampText(new Date(shadow.latest.recorded_at_ms).toISOString())}</div> : null}
      {shadow?.latest?.comparisons?.map((item) => (
        <div key={item.strategy_id} className="rounded border border-slate-600 p-1 break-words">
          <div>{item.strategy_id}: {item.reference.action} → {item.candidate.action}</div>
          <div>{item.candidate.reasons.join("; ")}</div>
        </div>
      ))}
      <div className="text-amber-200">{th ? "สัญญาณอ้างอิง ไม่ใช่ออเดอร์จริง — ล็อกการส่งออเดอร์เสมอ" : "Reference signals, not actual orders — execution always locked"}</div>
    </div>
  );
}

type ExplanationCheck = {
  name: string;
  observed: number | string | null;
  operator: string;
  threshold: number | string | number[];
  status: string;
};
type ShadowExplanation = {
  state?: string;
  reason?: string | null;
  source_state?: string;
  policy_name?: string;
  comparisons?: {
    strategy_id: string;
    reference_action: string;
    candidate_action: string;
    reason_code: string;
    policy_state: string;
    checks: ExplanationCheck[];
    reference_reasons: string[];
    candidate_reasons: string[];
    indicative_risk_state: string;
    indicative_risk?: { approved: boolean; quantity: number; max_loss: number; reason: string } | null;
    entry_price?: number | null;
    stop_loss?: number | null;
    take_profit?: number | null;
  }[];
};
function ExplainabilityPanel({ data, locale }: { data?: ShadowExplanation; locale: OfficeLocale }) {
  const th = locale === "th";
  const labels: Record<string, string> = th ? {
    market_regime: "สภาวะตลาด", trend_strength_atr: "ความแรงแนวโน้ม (ATR)",
    volume_ratio_20: "อัตราปริมาณซื้อขาย", atr_pct: "ATR / ราคา (สัดส่วน)",
    rsi_14: "RSI 14", ema20_slope_3: "ความชัน EMA20", ema50_slope_3: "ความชัน EMA50",
    ENTRY_ACCEPTED: "ผ่านตัวกรอง Entry", ENTRY_FILTERED: "ไม่ผ่านตัวกรอง Entry",
    REFERENCE_EXIT: "สัญญาณออกอ้างอิง", REFERENCE_HOLD: "รอสัญญาณอ้างอิง",
    NOT_APPLICABLE: "ไม่ต้องประเมิน", MISSING: "ข้อมูลไม่ครบ",
    PASS: "ผ่าน", FAIL: "ไม่ผ่าน", LOCKED: "ล็อก", WAITING: "รอข้อมูล",
    INVALID: "ข้อมูลไม่ถูกต้อง", EXPLAINED: "อธิบายแล้ว", STALE: "ข้อมูลเก่า",
    PORTFOLIO_GATE_NOT_ELIGIBLE: "ยังไม่ผ่านเกณฑ์ Portfolio Gate",
    HUMAN_AUTHORIZATION_REQUIRED: "รอมนุษย์อนุมัติ", NO_RECORDED_DECISION: "ยังไม่มีการตัดสินใจ",
  } : {};
  const label = (key: string) => labels[key] ?? key;
  const fmt = (v: number | string | number[] | null | undefined): string =>
    v == null ? "-" : Array.isArray(v) ? v.map(fmt).join(" – ") : typeof v === "number" ? String(v) : v;
  return (
    <div data-research-shadow-explainability className="space-y-2 rounded border border-violet-300/25 p-2">
      <div className="font-semibold">{th ? "เหตุผลการตัดสินใจ 5.8.1" : "Decision Explainability 5.8.1"}</div>
      <div className="break-words">{label(data?.state ?? "NOT_CONFIGURED")} {data?.policy_name ?? ""}</div>
      {data?.source_state === "STALE" ? <div className="text-amber-200">{label("STALE")}</div> : null}
      {data?.reason ? <div className="break-words">{label(data.reason)}</div> : null}
      {data?.comparisons?.map((item) => (
        <details key={item.strategy_id} className="rounded border border-slate-600 p-1 break-words">
          <summary>{item.strategy_id}: {item.reference_action} → {item.candidate_action}</summary>
          <div>{label(item.reason_code)} · {label(item.policy_state)}</div>
          <div>{item.reference_reasons.join("; ")}</div>
          <div>{item.candidate_reasons.join("; ")}</div>
          {item.checks.map((check) => (
            <div key={check.name} className="grid grid-cols-[1fr_auto] gap-1 border-t border-slate-700 py-1">
              <span className="min-w-0 break-words">{label(check.name)}: {fmt(check.observed)} {check.operator === "between_inclusive" ? (th ? "ในช่วง" : "in range") : check.operator} {fmt(check.threshold)}</span>
              <span className={check.status === "PASS" ? "text-green-300" : "text-amber-200"}>{label(check.status)}</span>
            </div>
          ))}
          <div>{th ? "ความเสี่ยงจำลอง" : "Indicative risk"}: {label(item.indicative_risk_state)}</div>
          {item.indicative_risk ? <div>{item.indicative_risk.reason} · Qty {fmt(item.indicative_risk.quantity)} · Max loss {fmt(item.indicative_risk.max_loss)} USDT</div> : null}
          {item.entry_price != null ? <div>Entry {fmt(item.entry_price)} · SL {fmt(item.stop_loss)} · TP {fmt(item.take_profit)}</div> : null}
        </details>
      ))}
      <div className="text-amber-200">{th ? "อธิบายจากกฎเดิมเท่านั้น ไม่ใช่สิทธิ์ส่งออเดอร์" : "Derived rule trace only — no order permission"}</div>
    </div>
  );
}

function PortfolioPanel({ data, gate, shadow, explanation, locale }: { data?: PortfolioOOS; gate?: PortfolioGate; shadow?: ShadowState; explanation?: ShadowExplanation; locale: OfficeLocale }) {
  const th = locale === "th";
  const accountNames = ["canonical", "candidate_v2", "canonical_stress", "candidate_v2_stress"];
  const names = ["Triple EMA", "Candidate V2", "Triple EMA Stress", "V2 Stress"];
  const curves = accountNames.slice(0, 2).map((name) => data?.accounts?.[name]?.equity_history ?? []);
  const values = curves.flatMap((curve) => curve.map((point) => point.equity_usdt));
  const min = values.length ? Math.min(...values) : 0;
  const max = values.length ? Math.max(...values) : 1;
  const span = max - min || 1;
  const pct = (value?: number | null) => value == null ? "-" : (value * 100).toFixed(2) + "%";
  const money = (value?: number | null) => value == null ? "-" : value.toFixed(2) + " USDT";
  const state = data?.operational_state ?? "UNKNOWN";
  const healthy = ["HEALTHY", "WAITING", "HORIZON_COMPLETE"].includes(state);
  return (
    <section data-research-portfolio-oos className="space-y-2">
      <div className={healthy ? "text-cyan-100" : "text-amber-200"}>
        {th ? "สถานะพอร์ต OOS" : "Portfolio OOS status"}: <strong>{state}</strong>
      </div>
      <div className="break-words">{th ? "เริ่ม Freeze" : "Frozen"}: {timestampText(data?.frozen_at)}</div>
      <div>{th ? "ชั่วโมงที่สะสม" : "Observed hours"}: {data?.observed_hours ?? "-"}</div>
      <div className="break-words">{th ? "ข้อมูลล่าสุด" : "Last evidence"}: {
        data?.last_processed_until_ms == null ? "-" : timestampText(new Date(data.last_processed_until_ms).toISOString())
      }</div>
      <div className="grid grid-cols-2 gap-1">
        {accountNames.map((name, index) => {
          const account = data?.accounts?.[name];
          return (
            <div key={name} className="min-w-0 rounded border border-violet-300/20 p-2">
              <div className="break-words font-medium">{names[index]}</div>
              <div>{money(account?.equity_usdt)}</div>
              <div>{th ? "ผลตอบแทน" : "Return"}: {pct(account?.return_fraction)}</div>
              <div>DD: {pct(account?.max_sampled_drawdown)}</div>
              <div>{th ? "ปิดเทรด" : "Closed"}: {account?.closed_trades ?? "-"}</div>
              <div>{th ? "เปิดอยู่" : "Open"}: {account?.open_positions ?? "-"}</div>
              <div>Breaker: {account?.circuit_breaker_latched == null ? "-" : account.circuit_breaker_latched ? "HALTED" : "Standby"}</div>
            </div>
          );
        })}
      </div>
      {values.length > 0 ? (
        <div>
          <div>{th ? "กราฟ Equity 168 ชั่วโมงล่าสุด (Base)" : "Last 168 hours equity (base)"}</div>
          <svg viewBox="0 0 300 90" className="w-full" role="img" aria-label={th ? "กราฟเปรียบเทียบ Equity" : "Equity comparison"}>
            {curves.map((curve, index) => (
              <polyline key={index} fill="none" stroke={index === 0 ? "#a78bfa" : "#22d3ee"} strokeWidth="2"
                points={curve.map((point, i) => (5 + 290 * i / Math.max(1, curve.length - 1)) + "," + (85 - 80 * (point.equity_usdt - min) / span)).join(" ")} />
            ))}
          </svg>
          <div className="flex gap-3"><span className="text-violet-300">Triple EMA</span><span className="text-cyan-300">Candidate V2</span></div>
        </div>
      ) : null}
      <PortfolioGatePanel gate={gate} locale={locale} />
      <ShadowPanel shadow={shadow} locale={locale} />
      <ExplainabilityPanel data={explanation} locale={locale} />
      <div className="text-amber-200">{th ? "จำลองเท่านั้น — ไม่ส่งออเดอร์ / ไม่อนุญาต Promotion" : "Simulation only — no orders / no promotion"}</div>
    </section>
  );
}

type ResearchOperations = {
  portfolio_oos?: PortfolioOOS;
  portfolio_promotion_gate?: PortfolioGate;
  shadow_trading?: ShadowState;
  shadow_explainability?: ShadowExplanation;
  operational_state?: string;
  candidate_v2?: CandidateV2Health;
  forward_oos?: {
    signals?: Counter;
    policy_selected_trades?: Counter;
    run_count?: number | null;
    last_processed_until?: string | null;
    last_evidence_stage?: string | null;
  };
  integrity?: {
    state?: string;
    operational_state?: string;
  };
  promotion?: {
    state?: string | null;
    promotion_allowed?: boolean;
    operational_state?: string;
  };
  frozen_contract?: {
    model?: boolean;
    policy?: boolean;
    threshold?: boolean;
  } | null;
  milestone_evidence?: {
    operational_state?: string;
    targets?: number[];
    recorded_count?: number;
    next_target?: number | null;
    milestones?: MilestoneEntry[];
  };
  scheduler?: {
    operational_state?: string;
    last_result?: string | null;
    last_attempt_at?: string | null;
    timezone?: string | null;
    scheduled_local_time?: string | null;
  };
};

type Labels = {
  title: string;
  details: string;
  hide: string;
  show: string;
  loading: string;
  unavailable: string;
  overall: string;
  promotion: string;
  promotionAllowed: string;
  integrity: string;
  signals: string;
  selectedTrades: string;
  runCount: string;
  lastProcessed: string;
  evidenceStage: string;
  frozen: string;
  model: string;
  policy: string;
  threshold: string;
  scheduler: string;
  schedule: string;
  lastAttempt: string;
  evidenceJourney: string;
  waiting: string;
  expectancy: string;
  profitFactor: string;
  drawdown: string;
  yes: string;
  no: string;
  readOnly: string;
  v1Tab: string;
  v2Tab: string;
  watcher: string;
  heartbeat: string;
  v2Closed: string;
  baselineClosed: string;
  lastObserved: string;
  noPromotion: string;
  alerts: string;
};

const LABELS: Record<OfficeLocale, Labels> = {
  th: {
    title: "ศูนย์ปฏิบัติการ Research",
    details: "รายละเอียด",
    hide: "ซ่อนสถานะ Research",
    show: "แสดงสถานะ Research",
    loading: "กำลังโหลด",
    unavailable: "ไม่พร้อมใช้งาน",
    overall: "สุขภาพระบบ",
    promotion: "Promotion Gate",
    promotionAllowed: "อนุญาต Promotion",
    integrity: "Evidence Integrity",
    signals: "OOS Signals",
    selectedTrades: "Policy Selected",
    runCount: "จำนวนรอบ OOS",
    lastProcessed: "ประมวลผลล่าสุด",
    evidenceStage: "Evidence Stage",
    frozen: "Frozen Contract",
    model: "Model",
    policy: "Policy",
    threshold: "Threshold",
    scheduler: "Scheduler",
    schedule: "เวลารัน",
    lastAttempt: "พยายามล่าสุด",
    evidenceJourney: "เส้นทางหลักฐาน OOS",
    waiting: "รอข้อมูล",
    expectancy: "Exp",
    profitFactor: "PF",
    drawdown: "DD",
    yes: "ใช่",
    no: "ไม่",
    readOnly: "อ่านอย่างเดียว",
    v1Tab: "OOS V1",
    v2Tab: "Candidate V2",
    watcher: "ตัวสะสม V2",
    heartbeat: "Heartbeat",
    v2Closed: "ปิดออเดอร์ V2",
    baselineClosed: "ปิดออเดอร์ Baseline",
    lastObserved: "ตรวจล่าสุด",
    noPromotion: "ล็อก Promotion (Research only)",
    alerts: "ข้อควรตรวจสอบ",
  },
  en: {
    title: "Research Operations",
    details: "Details",
    hide: "Hide research status",
    show: "Show research status",
    loading: "loading",
    unavailable: "unavailable",
    overall: "Operations health",
    promotion: "Promotion Gate",
    promotionAllowed: "Promotion allowed",
    integrity: "Evidence Integrity",
    signals: "OOS Signals",
    selectedTrades: "Policy Selected",
    runCount: "OOS runs",
    lastProcessed: "Last processed",
    evidenceStage: "Evidence Stage",
    frozen: "Frozen Contract",
    model: "Model",
    policy: "Policy",
    threshold: "Threshold",
    scheduler: "Scheduler",
    schedule: "Schedule",
    lastAttempt: "Last attempt",
    evidenceJourney: "OOS Evidence Journey",
    waiting: "Waiting",
    expectancy: "Exp",
    profitFactor: "PF",
    drawdown: "DD",
    yes: "yes",
    no: "no",
    readOnly: "read only",
    v1Tab: "OOS V1",
    v2Tab: "Candidate V2",
    watcher: "V2 watcher",
    heartbeat: "Heartbeat",
    v2Closed: "Candidate closed",
    baselineClosed: "Baseline closed",
    lastObserved: "Last audited",
    noPromotion: "Promotion locked (research only)",
    alerts: "Issues",
  },
};

const readOfficeLocale = (): OfficeLocale => {
  if (typeof window === "undefined") return "th";
  return window.localStorage.getItem(OFFICE_LOCALE_STORAGE_KEY) === "en" ? "en" : "th";
};

const counterText = (counter?: Counter): string => {
  const current = counter?.current;
  const required = counter?.required;
  return (current ?? "-") + " / " + (required ?? "-");
};

const timestampText = (value?: string | null): string => {
  if (!value) return "-";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
};

const lockText = (value?: boolean): string => value ? "FROZEN ✓" : "CHECK";

const metricText = (value?: number | null): string => {
  if (typeof value !== "number" || !Number.isFinite(value)) return "-";
  return value.toFixed(2);
};

export function ResearchOperationsPanel() {
  const [operations, setOperations] = useState<ResearchOperations | null>(null);
  const [status, setStatus] = useState<PanelStatus>("loading");
  const [locale, setLocale] = useState<OfficeLocale>("th");
  const [expanded, setExpanded] = useState(false);
  const [researchTab, setResearchTab] = useState<"v1" | "v2" | "portfolio">("v1");

  const refresh = useCallback(async () => {
    try {
      const response = await fetch(OPERATIONS_URL, { cache: "no-store" });
      if (!response.ok) throw new Error("research operations request failed: " + response.status);
      setOperations((await response.json()) as ResearchOperations);
      setLocale(readOfficeLocale());
      setStatus("ready");
    } catch {
      setStatus("error");
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const labels = LABELS[locale];
  const overall = status === "loading"
    ? labels.loading
    : status === "error"
      ? labels.unavailable
      : operations?.operational_state ?? "UNKNOWN";
  const promotion = operations?.promotion?.state ?? "UNKNOWN";
  const integrity = operations?.integrity?.state ?? "UNKNOWN";
  const frozen = operations?.frozen_contract;

  return (
    <aside
      data-hq-panel
      data-research-operations-panel
      className="fixed left-2 top-2 z-[98] w-[min(92vw,360px)] text-[11px] text-cyan-50"
      aria-live="polite"
    >
      <div
        data-research-operations-hud
        className="pointer-events-auto rounded-lg border border-violet-400/40 bg-black/88 p-2.5 shadow-xl backdrop-blur"
      >
        <div className="flex items-center justify-between gap-2">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span aria-hidden="true" className={status === "error" ? "text-red-300" : "text-violet-300"}>●</span>
              <span className="truncate text-[12px] font-semibold">{labels.title}</span>
            </div>
            <div className="mt-1 truncate text-[10px] text-cyan-100/60">
              {promotion} · {integrity} · {labels.readOnly}
            </div>
          </div>
          <button
            type="button"
            onClick={() => setExpanded((value) => !value)}
            className="flex min-h-8 shrink-0 items-center gap-1 rounded-md border border-violet-400/30 bg-violet-500/5 px-2 py-1 text-cyan-100/80 transition-colors hover:border-violet-300/60 hover:text-cyan-50"
            aria-expanded={expanded}
            aria-controls="research-operations-panel-body"
            aria-label={expanded ? labels.hide : labels.show}
          >
            <span>{labels.details}</span>
            <span aria-hidden="true">{expanded ? "▴" : "▾"}</span>
          </button>
        </div>
      </div>

      {expanded ? (
        <div
          id="research-operations-panel-body"
          className="pointer-events-auto mt-1 max-h-[min(66dvh,34rem)] overflow-y-auto rounded-md border border-violet-400/30 bg-black/88 p-2.5 leading-4 shadow-xl backdrop-blur"
        >
          {status === "error" ? <div className="text-red-200">{labels.unavailable}</div> : (
            <>
              <div role="tablist" aria-label="Research version" className="mb-2 flex gap-1">
                <button type="button" role="tab" aria-selected={researchTab === "v1"}
                  className={`min-h-9 flex-1 rounded border px-2 ${researchTab === "v1" ? "border-cyan-300 text-cyan-100" : "border-slate-600 text-cyan-100/60"}`}
                  onClick={() => setResearchTab("v1")}>{labels.v1Tab}</button>
                <button type="button" role="tab" aria-selected={researchTab === "v2"}
                  className={`min-h-9 flex-1 rounded border px-2 ${researchTab === "v2" ? "border-cyan-300 text-cyan-100" : "border-slate-600 text-cyan-100/60"}`}
                  onClick={() => setResearchTab("v2")}>{labels.v2Tab}</button>
                <button type="button" role="tab" aria-selected={researchTab === "portfolio"}
                  className={`min-h-9 flex-1 rounded border px-2 ${researchTab === "portfolio" ? "border-cyan-300 text-cyan-100" : "border-slate-600 text-cyan-100/60"}`}
                  onClick={() => setResearchTab("portfolio")}>{locale === "th" ? "พอร์ต OOS" : "Portfolio"}</button>
              </div>
              {researchTab === "v1" ? (
              <>
              <section data-research-operations-summary>
                <div className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
                  <span className="text-cyan-100/55">{labels.overall}</span><span className="font-semibold">{overall}</span>
                  <span className="text-cyan-100/55">{labels.promotion}</span><span>{promotion}</span>
                  <span className="text-cyan-100/55">{labels.promotionAllowed}</span><span>{operations?.promotion?.promotion_allowed ? labels.yes : labels.no}</span>
                  <span className="text-cyan-100/55">{labels.integrity}</span><span>{integrity} / {operations?.integrity?.operational_state ?? "UNKNOWN"}</span>
                </div>
              </section>

              <section data-forward-oos-metrics className="mt-2 border-t border-violet-300/20 pt-2">
                <div className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
                  <span className="text-cyan-100/55">{labels.signals}</span><span>{counterText(operations?.forward_oos?.signals)}</span>
                  <span className="text-cyan-100/55">{labels.selectedTrades}</span><span>{counterText(operations?.forward_oos?.policy_selected_trades)}</span>
                  <span className="text-cyan-100/55">{labels.runCount}</span><span>{operations?.forward_oos?.run_count ?? "-"}</span>
                  <span className="text-cyan-100/55">{labels.evidenceStage}</span><span>{operations?.forward_oos?.last_evidence_stage ?? "-"}</span>
                  <span className="text-cyan-100/55">{labels.lastProcessed}</span><span>{timestampText(operations?.forward_oos?.last_processed_until)}</span>
                </div>
              </section>

              <section data-oos-evidence-journey className="mt-2 border-t border-violet-300/20 pt-2">
                <div className="mb-1 font-medium text-cyan-100/80">{labels.evidenceJourney}</div>
                <div className="space-y-1">
                  {(operations?.milestone_evidence?.targets ?? [20, 50, 100]).map((target) => {
                    const entry = operations?.milestone_evidence?.milestones?.find(
                      (item) => item.milestone_signals === target
                    );
                    const metrics = entry?.performance_gate?.policy_metrics;
                    return (
                      <div
                        key={target}
                        data-oos-milestone={target}
                        className="grid grid-cols-[42px_1fr] gap-x-2 rounded border border-violet-300/10 px-2 py-1"
                      >
                        <strong>{target}</strong>
                        <div className="min-w-0">
                          <div className="truncate">
                            {entry?.promotion?.state ?? labels.waiting}
                            {entry?.evidence_stage ? " · " + entry.evidence_stage : ""}
                          </div>
                          {entry ? (
                            <div className="truncate text-[10px] text-cyan-100/55">
                              {labels.expectancy} {metricText(metrics?.expectancy_r)} · {labels.profitFactor} {metricText(metrics?.profit_factor)} · {labels.drawdown} {metricText(metrics?.max_drawdown_r)}
                            </div>
                          ) : null}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </section>

              <section data-frozen-research-contract className="mt-2 border-t border-violet-300/20 pt-2">
                <div className="mb-1 font-medium text-cyan-100/80">{labels.frozen}</div>
                <div className="grid grid-cols-3 gap-1 text-center">
                  <div><div className="text-cyan-100/55">{labels.model}</div><strong>{lockText(frozen?.model)}</strong></div>
                  <div><div className="text-cyan-100/55">{labels.policy}</div><strong>{lockText(frozen?.policy)}</strong></div>
                  <div><div className="text-cyan-100/55">{labels.threshold}</div><strong>{lockText(frozen?.threshold)}</strong></div>
                </div>
              </section>

              <section data-research-scheduler className="mt-2 border-t border-violet-300/20 pt-2">
                <div className="mb-1 font-medium text-cyan-100/80">{labels.scheduler}</div>
                <div className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
                  <span className="text-cyan-100/55">{labels.overall}</span><span>{operations?.scheduler?.operational_state ?? "UNKNOWN"}</span>
                  <span className="text-cyan-100/55">{labels.schedule}</span><span>{operations?.scheduler?.scheduled_local_time ?? "-"} {operations?.scheduler?.timezone ?? ""}</span>
                  <span className="text-cyan-100/55">{labels.lastAttempt}</span><span>{timestampText(operations?.scheduler?.last_attempt_at)}</span>
                </div>
              </section>
              </>
              ) : researchTab === "portfolio" ? (
                <PortfolioPanel data={operations?.portfolio_oos} gate={operations?.portfolio_promotion_gate} shadow={operations?.shadow_trading} explanation={operations?.shadow_explainability} locale={locale} />
              ) : (
                <section data-research-candidate-v2 className="space-y-2" aria-label={labels.v2Tab}>
                  <div className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-2">
                    <span className="text-cyan-100/55">{labels.overall}</span>
                    <strong className="break-words">{operations?.candidate_v2?.operational_state ?? "UNKNOWN"}</strong>
                    <span className="text-cyan-100/55">{labels.watcher}</span>
                    <span>{operations?.candidate_v2?.watcher_state ?? "-"}</span>
                    <span className="text-cyan-100/55">{labels.integrity}</span>
                    <span>{operations?.candidate_v2?.integrity_state ?? "-"}</span>
                    <span className="text-cyan-100/55">{labels.lastObserved}</span>
                    <span className="break-words">{timestampText(operations?.candidate_v2?.observed_at)}</span>
                    <span className="text-cyan-100/55">{labels.heartbeat}</span>
                    <span>{operations?.candidate_v2?.heartbeat_age_seconds == null ? "-" : Math.round(operations.candidate_v2.heartbeat_age_seconds) + "s"}</span>
                    <span className="text-cyan-100/55">Policy</span>
                    <strong>{operations?.candidate_v2?.policy_name ?? "-"}</strong>
                    <span className="text-cyan-100/55">Replay</span>
                    <span className="break-words">{operations?.candidate_v2?.source_accumulator_state ?? "-"}</span>
                  </div>
                  <div className="grid grid-cols-2 gap-2 border-t border-violet-300/20 pt-2">
                    <div className="rounded border border-violet-300/20 p-2">
                      <div className="text-cyan-100/55">{labels.v2Closed}</div>
                      <strong className="text-sm">{operations?.candidate_v2?.counts?.candidate_v2_closed ?? "-"}</strong>
                    </div>
                    <div className="rounded border border-violet-300/20 p-2">
                      <div className="text-cyan-100/55">{labels.baselineClosed}</div>
                      <strong className="text-sm">{operations?.candidate_v2?.counts?.canonical_rule_based_closed ?? "-"}</strong>
                    </div>
                  </div>
                  {(["candidate_v2", "baseline"] as const).map((name) => (
                    <div key={name} className="rounded border border-violet-300/15 p-2">
                      <div className="mb-1 font-medium">{name === "candidate_v2" ? labels.v2Tab : "Baseline"}</div>
                      <div className="grid grid-cols-3 gap-2 text-center">
                        <div><div className="text-cyan-100/55">{labels.profitFactor}</div>{metricText(operations?.candidate_v2?.metrics?.[name]?.profit_factor)}</div>
                        <div><div className="text-cyan-100/55">{labels.expectancy}</div>{metricText(operations?.candidate_v2?.metrics?.[name]?.expectancy_r)}</div>
                        <div><div className="text-cyan-100/55">{labels.drawdown}</div>{metricText(operations?.candidate_v2?.metrics?.[name]?.max_drawdown_r)}</div>
                      </div>
                    </div>
                  ))}
                  {(operations?.candidate_v2?.issues?.length ?? 0) > 0 ? (
                    <div className="border-t border-violet-300/20 pt-2">
                      <strong>{labels.alerts}</strong>
                      <ul className="mt-1 list-disc space-y-1 pl-4 break-words">
                        {operations?.candidate_v2?.issues?.slice(0, 4).map((issue, index) => <li key={index}>{issue}</li>)}
                      </ul>
                    </div>
                  ) : null}
                  <div className="border-t border-violet-300/20 pt-2 text-amber-200">{labels.noPromotion}</div>
                </section>
              )}
            </>
          )}
        </div>
      ) : null}
    </aside>
  );
}
