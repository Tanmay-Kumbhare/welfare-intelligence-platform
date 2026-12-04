import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import RuleVersionsPanel from "../../../components/admin/RuleVersionsPanel";
import { adminService } from "../../../services/api";

const { mockAdminService } = vi.hoisted(() => {
  return {
    mockAdminService: {
      listSchemeRuleVersions: vi.fn(),
      getSchemeRuleVersion: vi.fn(),
    },
  };
});

vi.mock("../../../services/api", () => ({
  default: {},
  api: {},
  adminService: mockAdminService,
}));

const SAMPLE_VERSIONS = [
  {
    version_id: "ver-2",
    scheme_id: "scheme-1",
    version_number: 2,
    status: "ACTIVE",
    tree_hash: "a1b2c3d4e5f67890",
    change_summary: "Updated income limit to 250000",
    criterion_count: 3,
    published_at: "2026-10-25T10:00:00Z",
    published_by_user_id: "usr-admin-1",
    approved_by_user_id: "usr-admin-2",
  },
  {
    version_id: "ver-1",
    scheme_id: "scheme-1",
    version_number: 1,
    status: "SUPERSEDED",
    tree_hash: "f9e8d7c6b5a43210",
    change_summary: "Initial baseline policy",
    criterion_count: 2,
    published_at: "2026-10-01T10:00:00Z",
    published_by_user_id: "usr-admin-1",
    approved_by_user_id: "usr-admin-2",
  },
];

const VERSION_DETAIL = {
  ...SAMPLE_VERSIONS[0],
  candidate_id: "cand-999",
  rule_tree: {
    node_type: "LOGICAL_GROUP",
    logical_operator: "AND",
    children: [
      {
        node_id: "c1",
        node_type: "CONDITION",
        parameter_name: "annual_income",
        operator: "<=",
        target_value: "250000",
        unit: "INR",
        description: "Annual income limit",
      },
    ],
  },
};

describe("RuleVersionsPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders list of immutable rule versions with badges and change summaries", async () => {
    mockAdminService.listSchemeRuleVersions.mockResolvedValue({
      data: SAMPLE_VERSIONS,
    });

    render(<RuleVersionsPanel schemeId="scheme-1" />);

    expect(await screen.findByText("Rule Version History")).toBeInTheDocument();
    expect(await screen.findByText("v2")).toBeInTheDocument();
    expect(screen.getByText("v1")).toBeInTheDocument();
    expect(screen.getByText("ACTIVE")).toBeInTheDocument();
    expect(screen.getByText("SUPERSEDED")).toBeInTheDocument();
    expect(screen.getByText("Updated income limit to 250000")).toBeInTheDocument();
    expect(screen.getByText("Initial baseline policy")).toBeInTheDocument();
  });

  it("loads and displays immutable rule tree details on View Details click", async () => {
    const user = userEvent.setup();
    mockAdminService.listSchemeRuleVersions.mockResolvedValue({
      data: SAMPLE_VERSIONS,
    });
    mockAdminService.getSchemeRuleVersion.mockResolvedValue({
      data: VERSION_DETAIL,
    });

    render(<RuleVersionsPanel schemeId="scheme-1" />);

    expect(await screen.findByText("v2")).toBeInTheDocument();
    const viewButtons = screen.getAllByRole("button", { name: "View details" });
    await user.click(viewButtons[0]);

    expect(
      await screen.findByText("Version v2 Details")
    ).toBeInTheDocument();
    expect(screen.getByText("Rule Tree Policy")).toBeInTheDocument();
    expect(screen.getByText("annual_income")).toBeInTheDocument();
    expect(screen.getByText("250000")).toBeInTheDocument();

    const closeBtn = screen.getByRole("button", { name: "Close details" });
    await user.click(closeBtn);
    expect(screen.queryByText("Version v2 Details")).not.toBeInTheDocument();
  });

  it("shows empty state when no rule versions exist", async () => {
    mockAdminService.listSchemeRuleVersions.mockResolvedValue({
      data: [],
    });

    render(<RuleVersionsPanel schemeId="scheme-1" />);

    expect(await screen.findByText("No versioned rule policies")).toBeInTheDocument();
    expect(
      screen.getByText(/Eligibility is currently evaluated against legacy scheme rules/)
    ).toBeInTheDocument();
  });
});
