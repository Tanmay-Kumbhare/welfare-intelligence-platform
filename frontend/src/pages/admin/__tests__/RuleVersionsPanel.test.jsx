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
      rollbackSchemeRuleVersion: vi.fn(),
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

  it("handles Paged {items} API envelope, canonical AST fields, and executes rollback", async () => {
    const user = userEvent.setup();
    const pagedVersions = {
      items: [
        {
          version_id: "ver-2",
          scheme_id: "scheme-1",
          version_number: 2,
          status: "ACTIVE",
          tree_hash: "a1b2c3d4e5f67890",
          change_summary: "Tightened income cap",
          criteria_count: 1,
          published_at: "2026-10-25T10:00:00Z",
          publisher_email: "admin@gov.in",
          approver_email: "reviewer@gov.in",
        },
        {
          version_id: "ver-1",
          scheme_id: "scheme-1",
          version_number: 1,
          status: "SUPERSEDED",
          tree_hash: "f9e8d7c6b5a43210",
          change_summary: "Baseline GR policy",
          criteria_count: 2,
          published_at: "2026-10-01T10:00:00Z",
          publisher_email: "admin@gov.in",
          approver_email: "reviewer@gov.in",
        },
      ],
      total: 2,
      page: 1,
      page_size: 20,
      total_pages: 1,
    };

    mockAdminService.listSchemeRuleVersions.mockResolvedValue({ data: pagedVersions });
    mockAdminService.getSchemeRuleVersion.mockResolvedValue({
      data: {
        ...pagedVersions.items[0],
        human_explanation: "annual family income is at most 150000",
        rule_tree: {
          type: "group",
          group_name: "Income Gate",
          operator: "AND",
          children: [
            {
              type: "condition",
              parameter_name: "annual_income",
              operator: "<=",
              required_value: "150000",
              rule_description: "Income <= 1.5L",
            },
          ],
        },
      },
    });
    mockAdminService.rollbackSchemeRuleVersion.mockResolvedValue({
      data: {
        version_id: "ver-3",
        version_number: 3,
        status: "ACTIVE",
      },
    });

    const onChanged = vi.fn();
    render(<RuleVersionsPanel schemeId="scheme-1" onVersionsChanged={onChanged} />);

    expect(await screen.findByText("v2")).toBeInTheDocument();
    expect(screen.getByText("Tightened income cap")).toBeInTheDocument();
    expect(screen.getByText("Baseline GR policy")).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledWith(pagedVersions.items);

    const viewBtns = screen.getAllByRole("button", { name: "View details" });
    await user.click(viewBtns[0]);
    expect(await screen.findByText("150000")).toBeInTheDocument();
    expect(screen.getByText("Income <= 1.5L")).toBeInTheDocument();

    const rollbackBtn = screen.getByRole("button", { name: "Roll back" });
    await user.click(rollbackBtn);
    await user.type(screen.getByLabelText(/Rollback Reason/i), "Restoring baseline cap");
    await user.click(screen.getByRole("button", { name: "Confirm Rollback" }));

    await waitFor(() => {
      expect(mockAdminService.rollbackSchemeRuleVersion).toHaveBeenCalledWith(
        "scheme-1",
        "ver-1",
        {
          reason: "Restoring baseline cap",
          expected_active_version_id: "ver-2",
        }
      );
    });
    expect(await screen.findByText(/Rolled back to v1 rules; v3 is now ACTIVE/)).toBeInTheDocument();
  });
});
