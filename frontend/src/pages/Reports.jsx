// frontend/src/pages/Reports.jsx
//
// Operator analytics. Everything comes from one GET /reports/dashboard call: the figures are
// parts of a single picture that have to agree with each other, so fetching them separately
// would render the page a piece at a time and let the parts disagree mid-load.
//
// Charts are hand-rolled SVG on purpose. The project has no charting dependency (only bootstrap,
// leaflet and react), and adding one for five charts would mean a new install step on every
// fresh checkout for no gain the page cannot get from a few <rect>s. Colours come from the
// palette in tailwind.config.cjs, written as literal hex: the app's `text-h2`/`shadow-card`
// utility classes are not actually defined anywhere, so relying on them here would silently
// render unstyled.
import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../lib/api";

const PALETTE = {
  ink: "#2C3E50",
  accent: "#F39C12",
  blue: "#3498DB",
  success: "#1E8449",
  danger: "#E74C3C",
  neutral: "#95A5A6",
  grid: "#E5E7EB",
};

const MONTH_OPTIONS = [3, 6, 12];

function useMoney(currency) {
  return useMemo(
    () =>
      new Intl.NumberFormat("es-CL", {
        style: "currency",
        currency: currency || "CLP",
        maximumFractionDigits: 0,
      }),
    [currency]
  );
}

const pct = (v) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(1)}%`);

const monthLabel = (iso) =>
  new Date(iso + "T00:00:00Z").toLocaleDateString("es-CL", {
    month: "short",
    year: "2-digit",
    timeZone: "UTC",
  });

/* ------------------------------------------------------------------ KPI tile */
function Kpi({ label, value, hint, tone = "ink" }) {
  return (
    <div className="col-6 col-lg-3">
      <div className="border rounded p-3 h-100 bg-white">
        <div className="text-uppercase small mb-1" style={{ color: PALETTE.neutral, letterSpacing: ".04em" }}>
          {label}
        </div>
        <div className="fs-4 fw-semibold" style={{ color: PALETTE[tone] }}>
          {value}
        </div>
        {hint && <div className="small mt-1" style={{ color: PALETTE.neutral }}>{hint}</div>}
      </div>
    </div>
  );
}

/* --------------------------------------------------- revenue by month (bars) */
// Short money for an axis label: "18.916.000" does not fit above a bar, and "18916k" is unreadable.
const compact = (v) => {
  if (v >= 1e6) return `${(v / 1e6).toFixed(1).replace(".", ",")}M`;
  if (v >= 1e3) return `${Math.round(v / 1e3)}k`;
  return String(Math.round(v));
};

// The API returns only months that had departures. Rendering those alone silently closes the gaps,
// so a quiet month looks like it never existed and the axis stops being a timeline. Fill the
// window so an empty month shows as the zero it is.
function fillMonths(points, fromDate) {
  if (!points.length) return [];
  const byMonth = new Map(points.map((p) => [p.month, p]));
  const start = new Date(fromDate + "T00:00:00Z");
  const last = new Date(points[points.length - 1].month + "T00:00:00Z");
  const out = [];
  const cursor = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth(), 1));
  while (cursor <= last) {
    const key = cursor.toISOString().slice(0, 10);
    out.push(byMonth.get(key) || { month: key, revenue: 0, bookings: 0, participants: 0 });
    cursor.setUTCMonth(cursor.getUTCMonth() + 1);
  }
  return out;
}

function RevenueChart({ points: rawPoints, fromDate, money }) {
  const points = fillMonths(rawPoints, fromDate);
  if (!points.length) {
    return <p className="text-muted mb-0">Sin salidas en el período.</p>;
  }

  const W = 720;
  const H = 240;
  const pad = { top: 16, right: 12, bottom: 32, left: 12 };
  const max = Math.max(...points.map((p) => p.revenue), 1);
  const innerW = W - pad.left - pad.right;
  const innerH = H - pad.top - pad.bottom;
  const slot = innerW / points.length;
  const barW = Math.min(slot * 0.6, 72);

  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      style={{ width: "100%", height: "auto" }}
      role="img"
      aria-label={`Ingreso neto por mes. ${points
        .map((p) => `${monthLabel(p.month)}: ${money.format(p.revenue)}`)
        .join(". ")}`}
    >
      {[0, 0.5, 1].map((t) => {
        const y = pad.top + innerH * (1 - t);
        return (
          <line key={t} x1={pad.left} x2={W - pad.right} y1={y} y2={y} stroke={PALETTE.grid} strokeWidth="1" />
        );
      })}
      {points.map((p, i) => {
        const h = (p.revenue / max) * innerH;
        const x = pad.left + slot * i + (slot - barW) / 2;
        const y = pad.top + innerH - h;
        // A tall bar has no room above it, and clamping the label down into the chart painted
        // dark text onto the dark bar, which made the two biggest months look unlabelled. Put the
        // label inside in white when the bar can hold it, above it otherwise.
        const inside = h > 28;
        return (
          <g key={p.month}>
            <rect x={x} y={y} width={barW} height={Math.max(h, 1)} rx="3" fill={PALETTE.ink} />
            {p.revenue > 0 && (
              <text
                x={x + barW / 2}
                y={inside ? y + 16 : y - 6}
                textAnchor="middle"
                fontSize="11"
                fontWeight="600"
                fill={inside ? "#FFFFFF" : PALETTE.ink}
              >
                {compact(p.revenue)}
              </text>
            )}
            <text
              x={x + barW / 2}
              y={H - 10}
              textAnchor="middle"
              fontSize="12"
              fill={PALETTE.neutral}
            >
              {monthLabel(p.month)}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

/* ---------------------------------------------------------------- the funnel */
function Funnel({ funnel }) {
  const steps = [
    { key: "created", label: "Reservadas", color: PALETTE.blue },
    { key: "paid", label: "Pagadas", color: PALETTE.ink },
    { key: "confirmed", label: "Confirmadas", color: PALETTE.success },
    { key: "attended", label: "Asistieron", color: PALETTE.accent },
  ];
  const max = Math.max(funnel.created, 1);

  return (
    <div>
      {steps.map((s) => {
        const v = funnel[s.key] ?? 0;
        return (
          <div key={s.key} className="mb-2">
            <div className="d-flex justify-content-between small mb-1">
              <span>{s.label}</span>
              <span className="fw-semibold">
                {v}
                <span style={{ color: PALETTE.neutral }}> · {pct(v / max)}</span>
              </span>
            </div>
            <div style={{ background: PALETTE.grid, borderRadius: 4, height: 10 }}>
              <div
                style={{
                  width: `${(v / max) * 100}%`,
                  background: s.color,
                  height: "100%",
                  borderRadius: 4,
                }}
              />
            </div>
          </div>
        );
      })}
      <div className="d-flex gap-3 small mt-3 pt-2 border-top">
        <span style={{ color: PALETTE.danger }}>Canceladas: <strong>{funnel.cancelled}</strong></span>
        <span style={{ color: PALETTE.neutral }}>No se presentaron: <strong>{funnel.no_show}</strong></span>
      </div>
    </div>
  );
}

/* ------------------------------------------------------- horizontal bar list */
function BarList({ rows, valueOf, labelOf, noteOf, color, empty }) {
  if (!rows.length) return <p className="text-muted mb-0">{empty}</p>;
  const max = Math.max(...rows.map(valueOf), 1);

  return (
    <div>
      {rows.map((r, i) => (
        <div key={i} className="mb-2">
          <div className="d-flex justify-content-between small mb-1">
            <span className="text-truncate pe-2">{labelOf(r)}</span>
            <span className="fw-semibold text-nowrap">{noteOf(r)}</span>
          </div>
          <div style={{ background: PALETTE.grid, borderRadius: 4, height: 8 }}>
            <div
              style={{
                width: `${(valueOf(r) / max) * 100}%`,
                background: color,
                height: "100%",
                borderRadius: 4,
              }}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

/* -------------------------------------------- why the catalogue is (in)visible */
// Only renders when something is hidden. A banner that says "all good" every day stops being
// read, and the point of this is to be noticed on the one day it matters.
function CatalogueHealth({ catalogue }) {
  const hidden = catalogue.total - catalogue.listed;
  if (hidden <= 0) return null;

  const onboarding = !catalogue.can_take_payment;

  return (
    <div
      className="border rounded p-3 mb-3"
      style={{ borderColor: onboarding ? PALETTE.danger : PALETTE.accent, background: "#fff" }}
      role="status"
    >
      <h3 className="h6 mb-1" style={{ color: onboarding ? PALETTE.danger : PALETTE.ink }}>
        {hidden} de {catalogue.total} ofertas no se ven en el catálogo público
      </h3>

      {catalogue.blocked_on_payments > 0 && (
        <p className="small mb-1">
          <strong>{catalogue.blocked_on_payments}</strong> tienen salidas con cupo, pero{" "}
          {onboarding ? (
            <>
              la empresa todavía no completó el <strong>onboarding de pagos</strong>. Hasta que
              haya una cuenta de cobro verificada, un viajero no puede reservarlas y por eso no
              se publican.
            </>
          ) : (
            <>la empresa que las vende no tiene cobros habilitados.</>
          )}
        </p>
      )}

      {catalogue.no_upcoming_departure > 0 && (
        <p className="small mb-1">
          <strong>{catalogue.no_upcoming_departure}</strong> no tienen ninguna salida futura
          programada. Al agregar una fecha vuelven a aparecer.
        </p>
      )}

      <p className="small mb-0" style={{ color: PALETTE.neutral }}>
        El catálogo público solo muestra ofertas que un viajero puede reservar hoy.
      </p>
    </div>
  );
}

/* ------------------------------------------------------------------- the page */
export default function Reports() {
  const [months, setMonths] = useState(6);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError("");
    api
      .get(`/reports/dashboard?months=${months}`)
      .then((d) => alive && setData(d))
      .catch((e) => {
        if (!alive) return;
        if (e instanceof ApiError && e.status === 403) {
          setError("Solo los administradores de la empresa pueden ver estos reportes.");
        } else if (e instanceof ApiError) {
          setError(e.message);
        } else {
          setError("No se pudo cargar el reporte.");
        }
      })
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [months]);

  const money = useMoney(data?.currency);

  if (loading && !data) {
    return <p className="text-muted">Cargando reporte…</p>;
  }
  if (error) {
    return (
      <div>
        <h2 className="h4 mb-3">Reportes</h2>
        <div className="alert alert-warning mb-0">{error}</div>
      </div>
    );
  }
  if (!data) return null;

  const k = data.kpis;

  return (
    <div>
      <div className="d-flex flex-wrap justify-content-between align-items-start gap-2 mb-1">
        <div>
          <h2 className="h4 mb-0">Reportes</h2>
          <div className="small" style={{ color: PALETTE.neutral }}>
            {data.company_name} · salidas entre {data.window.from_date} y {data.window.to_date}
          </div>
        </div>
        <div className="btn-group btn-group-sm" role="group" aria-label="Período">
          {MONTH_OPTIONS.map((m) => (
            <button
              key={m}
              type="button"
              className={`btn ${m === months ? "btn-dark" : "btn-outline-secondary"}`}
              onClick={() => setMonths(m)}
            >
              {m}m
            </button>
          ))}
        </div>
      </div>

      <p className="small mb-3" style={{ color: PALETTE.neutral }}>
        El ingreso es lo que la empresa retuvo: lo pagado en reservas vigentes más las multas de
        cancelación, ya descontados los reembolsos. Los períodos se agrupan por fecha de salida.
      </p>

      <CatalogueHealth catalogue={data.catalogue} />

      <div className="row g-2 mb-4">
        <Kpi
          label="Ingreso neto"
          value={money.format(k.net_revenue)}
          hint={`${k.bookings} reservas · ${k.participants} participantes`}
        />
        <Kpi
          label="Comprometido a futuro"
          value={money.format(k.upcoming_revenue)}
          hint={`${k.upcoming_bookings} reservas en ${k.upcoming_departures} salidas`}
          tone="blue"
        />
        <Kpi
          label="Ocupación media"
          value={pct(k.avg_fill_rate)}
          hint={`${k.nearly_full} casi llenas · ${k.under_filled} bajo 40%`}
          tone="success"
        />
        <Kpi
          label="Tasa de cancelación"
          value={pct(k.cancellation_rate)}
          hint={`${k.cancelled} canceladas, ${k.vendor_cancelled} por la empresa`}
          tone={k.cancellation_rate > 0.2 ? "danger" : "ink"}
        />
      </div>

      <div className="row g-3">
        <div className="col-12 col-xl-7">
          <div className="border rounded p-3 bg-white h-100">
            <h3 className="h6 mb-3">Ingreso por mes</h3>
            <RevenueChart
              points={data.revenue_by_month}
              fromDate={data.window.from_date}
              money={money}
            />
          </div>
        </div>

        <div className="col-12 col-xl-5">
          <div className="border rounded p-3 bg-white h-100">
            <h3 className="h6 mb-3">Embudo de reservas</h3>
            <Funnel funnel={data.funnel} />
          </div>
        </div>

        <div className="col-12 col-xl-7">
          <div className="border rounded p-3 bg-white h-100">
            <h3 className="h6 mb-1">Ofertas por ingreso</h3>
            <p className="small mb-3" style={{ color: PALETTE.neutral }}>
              La barra mide el ingreso; la ocupación va al lado.
            </p>
            <BarList
              rows={data.top_offerings}
              valueOf={(r) => r.revenue}
              labelOf={(r) => r.title}
              noteOf={(r) =>
                `${money.format(r.revenue)} · ${r.departures} salidas · ${pct(r.fill_rate)}`
              }
              color={PALETTE.ink}
              empty="Sin ofertas con ingreso en el período."
            />
          </div>
        </div>

        <div className="col-12 col-xl-5">
          <div className="border rounded p-3 bg-white h-100">
            <h3 className="h6 mb-1">Carga por guía</h3>
            <p className="small mb-3" style={{ color: PALETTE.neutral }}>
              Días trabajados, contando solo asignaciones aceptadas.
            </p>
            <BarList
              rows={data.guide_utilization}
              valueOf={(r) => r.days_worked}
              labelOf={(r) => r.display_name}
              noteOf={(r) => `${r.days_worked} d · ${r.as_leader} como líder`}
              color={PALETTE.accent}
              empty="Sin asignaciones aceptadas en el período."
            />
          </div>
        </div>

        <div className="col-12">
          <div className="border rounded p-3 bg-white">
            <h3 className="h6 mb-3">Cancelaciones y devoluciones</h3>
            <div className="row g-3 small">
              <div className="col-6 col-md-3">
                <div style={{ color: PALETTE.neutral }}>Reembolsado</div>
                <div className="fs-6 fw-semibold" style={{ color: PALETTE.danger }}>
                  {money.format(k.refunded)}
                </div>
              </div>
              <div className="col-6 col-md-3">
                <div style={{ color: PALETTE.neutral }}>Multas retenidas</div>
                <div className="fs-6 fw-semibold" style={{ color: PALETTE.success }}>
                  {money.format(k.fees_kept)}
                </div>
              </div>
              <div className="col-6 col-md-3">
                <div style={{ color: PALETTE.neutral }}>Salidas en el período</div>
                <div className="fs-6 fw-semibold">{k.departures}</div>
              </div>
              <div className="col-6 col-md-3">
                <div style={{ color: PALETTE.neutral }}>Canceladas por la empresa</div>
                <div className="fs-6 fw-semibold">{k.vendor_cancelled}</div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
