import React, { useState } from "react";

interface VerdictItem {
  id: string;
  method: string;
  state: "supported" | "contradicted" | "inconclusive" | "abstain";
  probability: number | null;
  abstain_reasons: string[];
  info_gain?: { n0: number; n1: number; bits: number } | null;
}

interface EvidenceItem {
  id: string;
  relation: string;
  log_lr: number | null;
  dependency_group: string | null;
  limits: string[];
}

interface CaseDetails {
  case: { id: string; mode: string; media_sha256s: string[] };
  claims: Array<{
    id: string;
    type: string;
    statement: string | null;
    place: { lat?: number; lon?: number; radius_m?: number } | null;
    time: { start_utc: string; end_utc: string } | null;
  }>;
  evidence_records: EvidenceItem[];
  verdicts: VerdictItem[];
}

const API_BASE = "http://127.0.0.1:8000";

export function App(): React.ReactElement {
  const [token, setToken] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [purpose, setPurpose] = useState("claim_verification");
  const [subjectType, setSubjectType] = useState("public_event");
  const [statement, setStatement] = useState("");
  const [lat, setLat] = useState("51.5074");
  const [lon, setLon] = useState("-0.1278");
  const [timeUtc, setTimeUtc] = useState("2026-06-21T11:30:00Z");
  const [caseData, setCaseData] = useState<CaseDetails | null>(null);
  const [reportText, setReportText] = useState("");
  const [error, setError] = useState("");

  async function handleCreateAndRun(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    setError("");
    if (!file) {
      setError("Select a media file first.");
      return;
    }
    const form = new FormData();
    form.append("file", file);
    form.append(
      "declaration_json",
      JSON.stringify({
        purpose,
        subject_type: subjectType,
        statement,
        lat: Number(lat),
        lon: Number(lon),
        radius_m: 100000,
        time_utc: timeUtc,
      })
    );

    const headers: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {};
    const createRes = await fetch(`${API_BASE}/cases`, { method: "POST", headers, body: form });
    if (!createRes.ok) {
      setError(`Policy/Intake error (${createRes.status}): ${await createRes.text()}`);
      return;
    }
    const created = (await createRes.json()) as { case: { id: string } };
    const runRes = await fetch(`${API_BASE}/cases/${created.case.id}/run`, {
      method: "POST",
      headers: { ...headers, "Content-Type": "application/json" },
      body: JSON.stringify({ method: "dependency_aware" }),
    });
    if (!runRes.ok) {
      setError(`Run error (${runRes.status}): ${await runRes.text()}`);
      return;
    }
    const caseRes = await fetch(`${API_BASE}/cases/${created.case.id}`, { headers });
    if (caseRes.ok) {
      setCaseData((await caseRes.json()) as CaseDetails);
    }
  }

  async function handleDownloadReport(fmt: "markdown" | "html"): Promise<void> {
    if (!caseData) return;
    const headers: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {};
    const res = await fetch(`${API_BASE}/cases/${caseData.case.id}/report?fmt=${fmt}`, { headers });
    if (res.ok) {
      setReportText(await res.text());
    }
  }

  return (
    <main style={{ fontFamily: "system-ui, sans-serif", maxWidth: 900, margin: "2rem auto" }}>
      <h1>SIGNALTRACE</h1>
      <p>Physical-evidence media claim verification (local institutional interface).</p>

      <form onSubmit={(e) => void handleCreateAndRun(e)} style={{ display: "grid", gap: "0.75rem" }}>
        <label>
          Bearer Token
          <input value={token} onChange={(e) => setToken(e.target.value)} style={{ width: "100%" }} />
        </label>
        <label>
          Media File
          <input type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        </label>
        <label>
          Purpose
          <select value={purpose} onChange={(e) => setPurpose(e.target.value)}>
            <option value="claim_verification">claim_verification</option>
            <option value="evaluation">evaluation</option>
            <option value="research">research</option>
          </select>
        </label>
        <label>
          Subject Type
          <select value={subjectType} onChange={(e) => setSubjectType(e.target.value)}>
            <option value="public_event">public_event</option>
            <option value="public_place">public_place</option>
            <option value="consented_volunteer">consented_volunteer</option>
            <option value="synthetic">synthetic</option>
            <option value="other">other</option>
          </select>
        </label>
        <label>
          Claim Statement
          <input
            value={statement}
            onChange={(e) => setStatement(e.target.value)}
            placeholder="Verify public event location and time"
            style={{ width: "100%" }}
          />
        </label>
        <div style={{ display: "flex", gap: "0.5rem" }}>
          <input value={lat} onChange={(e) => setLat(e.target.value)} placeholder="Lat" />
          <input value={lon} onChange={(e) => setLon(e.target.value)} placeholder="Lon" />
          <input value={timeUtc} onChange={(e) => setTimeUtc(e.target.value)} placeholder="UTC ISO" />
        </div>
        <button type="submit">Submit Case & Run</button>
      </form>

      {error && <p style={{ color: "crimson" }}>{error}</p>}

      {caseData && (
        <section style={{ marginTop: "2rem" }}>
          <h2>Case {caseData.case.id}</h2>
          <h3>Verdict Panel</h3>
          {caseData.verdicts.map((v) => (
            <div key={v.id} style={{ border: "1px solid #ccc", padding: "0.75rem", marginBottom: "0.5rem" }}>
              <strong>State:</strong> {v.state} ({v.method}){" "}
              {v.probability !== null && <span>| p = {v.probability.toFixed(3)}</span>}
              {v.abstain_reasons.length > 0 && (
                <div>Abstain reasons: {v.abstain_reasons.join(", ")}</div>
              )}
              {v.info_gain && <div>Info gain: {v.info_gain.bits.toFixed(2)} bits</div>}
            </div>
          ))}

          <h3>Place & Timeline</h3>
          {caseData.claims.map((c) => (
            <div key={c.id}>
              <div>{c.statement}</div>
              {c.place && (
                <div>
                  Region center: ({c.place.lat}, {c.place.lon}), radius {c.place.radius_m} m
                </div>
              )}
              {c.time && (
                <div>
                  Window: {c.time.start_utc} to {c.time.end_utc}
                </div>
              )}
            </div>
          ))}

          <h3>Evidence List</h3>
          <ul>
            {caseData.evidence_records.map((ev) => (
              <li key={ev.id}>
                {ev.relation} | group={ev.dependency_group ?? "none"} | limits:{" "}
                {ev.limits.join("; ")}
              </li>
            ))}
          </ul>

          <div style={{ display: "flex", gap: "0.5rem" }}>
            <button type="button" onClick={() => void handleDownloadReport("markdown")}>
              View Markdown Report
            </button>
            <button type="button" onClick={() => void handleDownloadReport("html")}>
              View HTML Report
            </button>
          </div>
        </section>
      )}

      {reportText && (
        <pre style={{ background: "#f5f5f5", padding: "1rem", marginTop: "1rem", overflow: "auto" }}>
          {reportText}
        </pre>
      )}
    </main>
  );
}
