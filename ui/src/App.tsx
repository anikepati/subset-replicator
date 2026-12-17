import { FormEvent, useEffect, useState } from "react";

import { createJob, Job, listJobs } from "./api";

type SeedMode = "ids" | "limit";

export function App() {
  const [sourceDsn, setSourceDsn] = useState("");
  const [targetDsn, setTargetDsn] = useState("");
  const [seedTable, setSeedTable] = useState("");
  const [seedMode, setSeedMode] = useState<SeedMode>("ids");
  const [seedIds, setSeedIds] = useState("");
  const [limit, setLimit] = useState("10");
  const [jobs, setJobs] = useState<Job[]>([]);
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    let cancelled = false;

    async function refresh() {
      try {
        const next = await listJobs();
        if (!cancelled) {
          setJobs(next);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Could not load jobs");
        }
      }
    }

    void refresh();
    const timer = window.setInterval(() => void refresh(), 2000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      await createJob({
        source_dsn: sourceDsn.trim(),
        target_dsn: targetDsn.trim() || undefined,
        seed_table: seedTable.trim(),
        seed_ids: seedMode === "ids" ? parseSeedIds(seedIds) : [],
        limit: seedMode === "limit" ? Number(limit) : undefined,
      });
      setJobs(await listJobs());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the job");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="app">
      <header>
        <h1>Subset Replicator</h1>
        <p>
          Copy a PostgreSQL schema and the rows related to a seed into a mini database, or download
          the SQL.
        </p>
      </header>
      <div className="layout">
        <section className="panel">
          <form onSubmit={onSubmit}>
            <label>
              Source DSN
              <input
                value={sourceDsn}
                onChange={(event) => setSourceDsn(event.target.value)}
                placeholder="postgresql://user:pass@host:5432/app"
                autoComplete="off"
                required
              />
            </label>
            <label>
              Target DSN (optional)
              <input
                value={targetDsn}
                onChange={(event) => setTargetDsn(event.target.value)}
                placeholder="postgresql://user:pass@host:5432/mini"
                autoComplete="off"
              />
            </label>
            <label>
              Seed table
              <input
                value={seedTable}
                onChange={(event) => setSeedTable(event.target.value)}
                placeholder="public.orders"
                required
              />
            </label>
            <div className="mode">
              <label>
                <input
                  type="radio"
                  name="seed-mode"
                  checked={seedMode === "ids"}
                  onChange={() => setSeedMode("ids")}
                />
                Seed ids
              </label>
              <label>
                <input
                  type="radio"
                  name="seed-mode"
                  checked={seedMode === "limit"}
                  onChange={() => setSeedMode("limit")}
                />
                First N rows
              </label>
            </div>
            {seedMode === "ids" ? (
              <label>
                Ids
                <input
                  value={seedIds}
                  onChange={(event) => setSeedIds(event.target.value)}
                  placeholder="100, 101"
                  required
                />
              </label>
            ) : (
              <label>
                How many seed rows
                <input
                  type="number"
                  min={1}
                  value={limit}
                  onChange={(event) => setLimit(event.target.value)}
                  required
                />
              </label>
            )}
            {error ? <p className="banner">{error}</p> : null}
            <button type="submit" disabled={submitting}>
              {submitting ? "Submitting…" : "Start subset"}
            </button>
          </form>
        </section>
        <section className="panel jobs">
          <h2>Jobs</h2>
          {jobs.length === 0 ? <p className="empty">No jobs yet.</p> : null}
          {jobs.map((job) => (
            <article className="job" key={job.id}>
              <header>
                <strong>{job.seed_table}</strong>
                <span className={`status ${job.status}`}>{job.status}</span>
              </header>
              <p className="meta">
                {job.seed_ids.length > 0 ? `ids ${job.seed_ids.join(", ")}` : `first ${job.limit}`}
                {job.locked_by ? ` · ${job.locked_by}` : ""}
              </p>
              {job.status === "completed" && job.has_target ? (
                <p className="meta">Applied to the target database.</p>
              ) : null}
              {job.result_url ? <a href={job.result_url}>Download SQL</a> : null}
              {job.error ? <p className="error">{job.error}</p> : null}
            </article>
          ))}
        </section>
      </div>
    </main>
  );
}

function parseSeedIds(value: string): Array<string | number> {
  return value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean)
    .map((item) => (/^-?\d+$/.test(item) ? Number(item) : item));
}
