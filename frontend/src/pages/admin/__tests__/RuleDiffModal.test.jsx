import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import userEvent from "@testing-library/user-event";
import RuleDiffModal from "../../../components/admin/RuleDiffModal";
import { adminService } from "../../../services/api";

const { mockAdminService } = vi.hoisted(() => {
  return {
    mockAdminService: {
      getRuleCandidateDiff: vi.fn(),
      publishRuleCandidate: vi.fn(),
    },
  };
});

vi.mock("../../../services/api", () => ({
  default: {},
  api: {},
  adminService: mockAdminService,
}));

const CANDIDATE = {
  candidate_id: "cand-123",
  scheme_id: "scheme-456",
  parameter_name: "income",
  status: "APPROVED",
};

const SAMPLE_DIFF = {
  candidate_id: "cand-123",
  scheme_id: "scheme-456",
  current_active_version_id: "ver-1",
  current_version_number: 1,
  target_version_number: 2,
  is_initial_version: false,
  has_changes: true,
  candidate_hash: "hash-cand",
  current_hash: "hash-curr",
  changes: [
    {
      change_type: "ADDED",
      parameter_name: "caste_category",
      new_operator: "IN",
      new_value: "SC,ST",
      new_unit: null,
      description: "Added caste category requirement",
    },
    {
      change_type: "MODIFIED",
      parameter_name: "annual_income",
      old_operator: "<=",
      old_value: "200000",
      new_operator: "<=",
      new_value: "250000",
      description: "Raised income limit",
    },
    {
      change_type: "REMOVED",
      parameter_name: "land_holding",
      old_operator: "<=",
      old_value: "5",
      description: "Removed land limit",
    },
  ],
  logic_changes: [
    {
      node_id: "group-1",
      old_operator: "AND",
      new_operator: "OR",
      path: "root",
      description: "Changed combining operator",
    },
  ],
  candidate_tree: {
    node_type: "LOGICAL_GROUP",
    logical_operator: "OR",
    children: [
      {
        node_type: "CONDITION",
        parameter_name: "caste_category",
        operator: "IN",
        target_value: "SC,ST",
      },
    ],
  },
  current_tree: {
    node_type: "LOGICAL_GROUP",
    logical_operator: "AND",
    children: [
      {
        node_type: "CONDITION",
        parameter_name: "land_holding",
        operator: "<=",
        target_value: "5",
      },
    ],
  },
  candidate_tree_explanation: "OR group with 1 condition",
  current_tree_explanation: "AND group with 1 condition",
};

describe("RuleDiffModal", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("loads and renders diff changes, logic changes, and versions", async () => {
    mockAdminService.getRuleCandidateDiff.mockResolvedValue({ data: SAMPLE_DIFF });

    render(
      <RuleDiffModal
        isOpen={true}
        candidate={CANDIDATE}
        onClose={vi.fn()}
        onPublished={vi.fn()}
      />
    );

    expect(await screen.findByText(/Candidate Policy Diff/i)).toBeInTheDocument();
    expect(await screen.findByText("Publish target: v2 (current: v1)")).toBeInTheDocument();

    // Verify change badges
    expect(screen.getByText("ADDED")).toBeInTheDocument();
    expect(screen.getByText("caste_category")).toBeInTheDocument();
    expect(screen.getByText("MODIFIED")).toBeInTheDocument();
    expect(screen.getByText("annual_income")).toBeInTheDocument();
    expect(screen.getByText("REMOVED")).toBeInTheDocument();
    expect(screen.getByText("land_holding")).toBeInTheDocument();

    // Logic changes
    expect(screen.getByText("Changed combining operator")).toBeInTheDocument();
  });

  it("shows the discovered scheme name and routes new schemes to full review", () => {
    render(
      <MemoryRouter>
        <RuleDiffModal
          candidate={{ ...CANDIDATE, scheme_id: null, scheme_name: "NMMS Scholarship", source_discovery_candidate_id: "discovery-789" }}
          onClose={vi.fn()}
          onPublished={vi.fn()}
        />
      </MemoryRouter>
    );

    expect(screen.getByText("Detected scheme: NMMS Scholarship")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open NMMS Scholarship review/i })).toHaveAttribute(
      "href",
      "/admin/discovery?candidate=discovery-789"
    );
  });

  it("requires change summary to proceed to publication confirmation", async () => {
    const user = userEvent.setup();
    mockAdminService.getRuleCandidateDiff.mockResolvedValue({ data: SAMPLE_DIFF });

    render(
      <RuleDiffModal
        isOpen={true}
        candidate={CANDIDATE}
        onClose={vi.fn()}
        onPublished={vi.fn()}
      />
    );

    const publishBtn = await screen.findByRole("button", { name: "Publish Version v2" });
    expect(publishBtn).toBeDisabled();

    const summaryInput = screen.getByPlaceholderText(/Updated annual family income threshold/i);
    await user.type(summaryInput, "Updated income ceiling per govt order.");

    expect(publishBtn).toBeEnabled();
    await user.click(publishBtn);

    expect(
      screen.getByText(/Publish Scheme Rule Version v2/i)
    ).toBeInTheDocument();
  });

  it("publishes candidate and calls onPublished callback", async () => {
    const user = userEvent.setup();
    mockAdminService.getRuleCandidateDiff.mockResolvedValue({ data: SAMPLE_DIFF });
    mockAdminService.publishRuleCandidate.mockResolvedValue({
      data: { version_id: "ver-2", version_number: 2, status: "ACTIVE" },
    });
    const onPublished = vi.fn();

    render(
      <RuleDiffModal
        isOpen={true}
        candidate={CANDIDATE}
        onClose={vi.fn()}
        onPublished={onPublished}
      />
    );

    const summaryInput = await screen.findByPlaceholderText(
      /Updated annual family income threshold/i
    );
    await user.type(summaryInput, "Updated income ceiling per govt order.");

    const publishBtn = screen.getByRole("button", { name: "Publish Version v2" });
    await user.click(publishBtn);

    const confirmBtn = screen.getByRole("button", { name: "Confirm & Activate" });
    await user.click(confirmBtn);

    await waitFor(() => {
      expect(mockAdminService.publishRuleCandidate).toHaveBeenCalledWith("cand-123", {
        change_summary: "Updated income ceiling per govt order.",
        expected_active_version_id: "ver-1",
      });
      expect(onPublished).toHaveBeenCalled();
    });
  });

  it("displays 409 conflict error when active version changed", async () => {
    const user = userEvent.setup();
    mockAdminService.getRuleCandidateDiff.mockResolvedValue({ data: SAMPLE_DIFF });
    mockAdminService.publishRuleCandidate.mockRejectedValue({
      response: {
        status: 409,
        data: {
          detail: "Active rule version conflict: expected ver-1, found ver-99.",
        },
      },
    });

    render(
      <RuleDiffModal
        isOpen={true}
        candidate={CANDIDATE}
        onClose={vi.fn()}
        onPublished={vi.fn()}
      />
    );

    const summaryInput = await screen.findByPlaceholderText(
      /Updated annual family income threshold/i
    );
    await user.type(summaryInput, "Updated income ceiling per govt order.");

    const publishBtn = screen.getByRole("button", { name: "Publish Version v2" });
    await user.click(publishBtn);

    const confirmBtn = screen.getByRole("button", { name: "Confirm & Activate" });
    await user.click(confirmBtn);

    expect(
      await screen.findByText(/The active rule version changed since this diff was generated/)
    ).toBeInTheDocument();
  });
});
