import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { adminService } from "../../../services/api";
import AdminPublicationPage from "../AdminPublicationPage";

vi.mock("../../../services/api", () => ({ adminService: {
  listSchemeReviewBundles: vi.fn(), getSchemeReviewBundle: vi.fn(), listSchemePublications: vi.fn(),
  reviewSchemeBundle: vi.fn(), previewSchemePublication: vi.fn(), publishSchemeBundle: vi.fn(),
  rollbackSchemePublication: vi.fn(),
} }));

const bundle = { bundle_id: "bundle-1", scheme_id: null, canonical_scheme_name: "Education Support Scheme", department_name: "Education Department", bundle_review_status: "APPROVED", unified_review_status: "APPROVED", overall_validation_status: "VALID", is_ready_to_publish: true, review_blockers: [], metadata_count: 1, document_count: 2, eligibility_count: 1 };

beforeEach(() => {
  vi.clearAllMocks();
  adminService.listSchemeReviewBundles.mockResolvedValue({ data: { items: [bundle] } });
  adminService.getSchemeReviewBundle.mockResolvedValue({ data: bundle });
  adminService.listSchemePublications.mockResolvedValue({ data: { items: [] } });
  adminService.previewSchemePublication.mockResolvedValue({ data: { can_publish: true, publish_mode: "COORDINATED", will_create_scheme: true, blockers: [], warnings: [], metadata_changes: [{ field: "scheme_name", action: "CREATE", new_value: "Education Support Scheme" }], document_changes: [], rule_summary: null } });
  adminService.publishSchemeBundle.mockResolvedValue({ data: { publication_number: 1 } });
});

describe("AdminPublicationPage", () => {
  it("requires a preview and explicit confirmation before publishing", async () => {
    render(<MemoryRouter><AdminPublicationPage /></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: "Education Support Scheme" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Change summary"), { target: { value: "Verified updated scheme details" } });
    fireEvent.click(screen.getByRole("button", { name: "Generate read-only preview" }));
    await waitFor(() => expect(adminService.previewSchemePublication).toHaveBeenCalledWith("bundle-1", { change_summary: "Verified updated scheme details" }));
    expect(await screen.findByText("Ready to publish")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Publish approved version" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Confirm publication" }));
    await waitFor(() => expect(adminService.publishSchemeBundle).toHaveBeenCalledWith("bundle-1", { change_summary: "Verified updated scheme details" }));
  });
});
