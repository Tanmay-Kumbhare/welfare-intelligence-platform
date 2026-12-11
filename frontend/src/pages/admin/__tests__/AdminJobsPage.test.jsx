import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { api } from "../../../services/api";
import AdminJobsPage from "../AdminJobsPage";
import AdminJobDetailPage from "../AdminJobDetailPage";

vi.mock("../../../services/api", () => ({ api: { get: vi.fn() } }));

const JOB = {
  job_id: "job-1",
  job_type: "SOURCE_FETCH",
  status: "SUCCEEDED",
  payload: { source_id: "source-1", resource_id: null },
  attempt_count: 1,
  max_attempts: 3,
  created_at: "2026-12-11T08:00:00Z",
  completed_at: "2026-12-11T08:01:00Z",
  result: { ingestion_run_id: "run-1" },
  attempts: [{ attempt_number: 1, status: "SUCCEEDED", started_at: "2026-12-11T08:00:00Z", completed_at: "2026-12-11T08:01:00Z" }],
};

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) => Promise.resolve({ data: url === "/admin/jobs" ? { items: [JOB] } : JOB }));
});

describe("admin background jobs", () => {
  it("lists queued ingestion work and links to the resulting run", async () => {
    render(<MemoryRouter><AdminJobsPage /></MemoryRouter>);
    expect(await screen.findByText(/SOURCE FETCH · SUCCEEDED/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open ingestion run" })).toHaveAttribute("href", "/admin/ingestion-runs/run-1");
  });

  it("shows attempt history and the resulting ingestion run", async () => {
    render(<MemoryRouter initialEntries={["/admin/jobs/job-1"]}><Routes>
      <Route path="/admin/jobs/:id" element={<AdminJobDetailPage />} />
    </Routes></MemoryRouter>);
    expect(await screen.findByText("Attempt history")).toBeInTheDocument();
    expect(screen.getByText("Attempt 1")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open ingestion run/ })).toHaveAttribute("href", "/admin/ingestion-runs/run-1");
  });
});
