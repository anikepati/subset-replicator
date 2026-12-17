export type JobStatus = "pending" | "running" | "completed" | "failed";

export type Job = {
  id: string;
  status: JobStatus;
  locked_by: string | null;
  seed_table: string;
  seed_ids: Array<string | number>;
  limit: number | null;
  has_target: boolean;
  result_url: string | null;
  error: string | null;
  created_at: string;
  updated_at: string;
};

export type JobRequest = {
  source_dsn: string;
  target_dsn?: string;
  seed_table: string;
  seed_ids: Array<string | number>;
  limit?: number;
};

export async function createJob(payload: JobRequest): Promise<string> {
  const response = await fetch("/jobs", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    throw new Error(await errorMessage(response));
  }
  const body = (await response.json()) as { job_id: string };
  return body.job_id;
}

export async function listJobs(): Promise<Job[]> {
  const response = await fetch("/jobs");
  if (!response.ok) {
    throw new Error(await errorMessage(response));
  }
  return (await response.json()) as Job[];
}

async function errorMessage(response: Response): Promise<string> {
  try {
    const body = await response.json();
    if (typeof body.detail === "string") {
      return body.detail;
    }
    if (Array.isArray(body.detail) && body.detail.length > 0) {
      return body.detail.map((item: { msg?: string }) => item.msg || "Invalid request").join(" ");
    }
  } catch {
    return response.statusText || "Request failed";
  }
  return "Request failed";
}
