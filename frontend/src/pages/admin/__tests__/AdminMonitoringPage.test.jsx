import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { adminService } from "../../../services/api";
import AdminMonitoringPage from "../AdminMonitoringPage";

vi.mock("../../../services/api", () => ({ adminService: {
  listSourceMonitoringSummary: vi.fn(), listSourceMonitoringChanges: vi.fn(),
  getSourceChangeComparison: vi.fn(), reviewSourceChange: vi.fn(),
} }));

beforeEach(() => {
  vi.clearAllMocks();
  adminService.listSourceMonitoringSummary.mockResolvedValue({ data: { active_sources: 1, never_checked: 0, sources_queued_or_running: 0, sources_failed: 0, new_changes: 1, recent_sources: [] } });
  adminService.listSourceMonitoringChanges.mockResolvedValue({ data: { items: [{ change_id: "change-1", source_id: "source-1", source_name: "Official portal", current_document_id: "doc-new", change_type: "UPDATED_DOCUMENT", materiality: "POTENTIAL", review_status: "NEW", summary: "An official document changed." }] } });
  adminService.getSourceChangeComparison.mockResolvedValue({ data: { change_id: "change-1", change_type: "UPDATED_DOCUMENT", summary: "An official document changed.", materiality: "POTENTIAL", previous: { document_name: "Rules.pdf", version: 1, excerpt: "Old text", content_hash: "old" }, current: { document_name: "Rules.pdf", version: 2, excerpt: "New text", content_hash: "new" }, comparison: { text_similarity: 0.7 } } });
  adminService.reviewSourceChange.mockResolvedValue({ data: { review_status: "REVIEWED" } });
});

describe("AdminMonitoringPage", () => {
  it("compares preserved snapshots and records an admin review decision", async () => {
    render(<MemoryRouter><AdminMonitoringPage /></MemoryRouter>);
    expect(await screen.findByText("An official document changed.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Compare snapshots" }));
    expect(await screen.findByText("Old text")).toBeInTheDocument();
    expect(screen.getByText("New text")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Mark reviewed" }));
    await waitFor(() => expect(adminService.reviewSourceChange).toHaveBeenCalledWith("change-1", "REVIEWED"));
  });
});
