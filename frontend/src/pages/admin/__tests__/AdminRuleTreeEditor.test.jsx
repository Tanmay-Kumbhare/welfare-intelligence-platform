import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import RuleTreeEditor from "../../../components/admin/RuleTreeEditor";
import { adminService } from "../../../services/api";

const { mockAdminService } = vi.hoisted(() => {
  return {
    mockAdminService: {
      updateRuleCandidate: vi.fn(),
    },
  };
});

vi.mock("../../../services/api", () => ({
  adminService: mockAdminService,
}));

const SAMPLE_CANDIDATE = {
  candidate_id: "cand-1234",
  source_document_id: "doc-5678",
  parameter_name: "annual_income",
  operator: "<=",
  required_value: "250000",
  unit: "INR",
  rule_description: "Annual family income must not exceed ₹250000",
  source_text: "Annual family income should not exceed Rs 2,50,000 from all sources.",
  source_span: "Annual family income should not exceed Rs 2,50,000 from all sources.",
  source_section: "Section 3.2",
  source_page: 4,
  confidence: 0.95,
  status: "APPROVED",
  extraction_method: "LLM",
  rule_tree: {
    type: "group",
    node_id: "root-group",
    group_name: "Root Criteria",
    operator: "AND",
    children: [
      {
        type: "condition",
        node_id: "cond-1",
        parameter_name: "state",
        operator: "==",
        required_value: "MAHARASHTRA",
        unit: null,
        rule_description: "state of residence is MAHARASHTRA",
        source_span: "Must be a resident of Maharashtra state.",
        source_text: "Must be a resident of Maharashtra state.",
        source_section: "Section 1",
        source_page: 1,
        confidence: 0.98,
        is_modified: false,
        extraction_method: "LLM",
      },
      {
        type: "group",
        node_id: "sub-group-1",
        group_name: "Economic Criteria",
        operator: "OR",
        children: [
          {
            type: "condition",
            node_id: "cond-2",
            parameter_name: "annual_income",
            operator: "<=",
            required_value: "250000",
            unit: "INR",
            rule_description: "income <= 250000",
            source_span: "Annual family income should not exceed Rs 2,50,000 from all sources.",
            source_text: "Annual family income should not exceed Rs 2,50,000 from all sources.",
            source_section: "Section 3.2",
            source_page: 4,
            confidence: 0.95,
            is_modified: false,
            extraction_method: "LLM",
          },
        ],
      },
    ],
  },
};

describe("RuleTreeEditor", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders decision tree structure with groups, conditions, and human-readable preview", () => {
    render(
      <RuleTreeEditor
        candidate={SAMPLE_CANDIDATE}
        onSave={vi.fn()}
        onClose={vi.fn()}
      />
    );

    expect(screen.getByText("Visual Decision Tree Editor")).toBeInTheDocument();
    expect(screen.getByText(/Candidate ID:/)).toBeInTheDocument();

    // Group operators
    expect(screen.getByText("ALL must match")).toBeInTheDocument();
    expect(screen.getByText("ANY may match")).toBeInTheDocument();

    // Conditions
    expect(screen.getByDisplayValue("MAHARASHTRA")).toBeInTheDocument();
    expect(screen.getByDisplayValue("250000")).toBeInTheDocument();

    // Human-readable preview
    expect(screen.getByText(/Natural Language Explanation/)).toBeInTheDocument();
    expect(screen.getByText(/state of residence is MAHARASHTRA/)).toBeInTheDocument();
    expect(screen.getByText(/annual family income is at most ₹2,50,000/)).toBeInTheDocument();
  });

  it("toggles AND / OR group operators", async () => {
    const user = userEvent.setup();
    render(
      <RuleTreeEditor
        candidate={SAMPLE_CANDIDATE}
        onSave={vi.fn()}
        onClose={vi.fn()}
      />
    );

    // Root is AND, click Switch to OR
    const switchButtons = screen.getAllByRole("button", { name: /Switch to/ });
    expect(switchButtons[0]).toHaveTextContent("Switch to OR");

    await user.click(switchButtons[0]);
    expect(switchButtons[0]).toHaveTextContent("Switch to AND");
  });

  it("adds a new condition to a group", async () => {
    const user = userEvent.setup();
    render(
      <RuleTreeEditor
        candidate={SAMPLE_CANDIDATE}
        onSave={vi.fn()}
        onClose={vi.fn()}
      />
    );

    const addConditionBtns = screen.getAllByRole("button", { name: "+ Condition" });
    await user.click(addConditionBtns[0]);

    // New condition with 300000 should be added
    expect(screen.getByDisplayValue("300000")).toBeInTheDocument();
  });

  it("adds a nested child group to create nested hierarchy", async () => {
    const user = userEvent.setup();
    render(
      <RuleTreeEditor
        candidate={SAMPLE_CANDIDATE}
        onSave={vi.fn()}
        onClose={vi.fn()}
      />
    );

    const addGroupBtns = screen.getAllByRole("button", { name: "+ Sub-Group" });
    await user.click(addGroupBtns[0]);

    // A new group with BPL card holder condition is created
    expect(screen.getByDisplayValue("Sub Group")).toBeInTheDocument();
  });

  it("deletes a condition from a group", async () => {
    const user = userEvent.setup();
    render(
      <RuleTreeEditor
        candidate={SAMPLE_CANDIDATE}
        onSave={vi.fn()}
        onClose={vi.fn()}
      />
    );

    expect(screen.getByDisplayValue("MAHARASHTRA")).toBeInTheDocument();

    // Click delete button for the first condition
    const deleteBtns = screen.getAllByTitle("Delete Condition");
    await user.click(deleteBtns[0]);

    expect(screen.queryByDisplayValue("MAHARASHTRA")).not.toBeInTheDocument();
  });

  it("edits condition value and marks condition as admin-modified", async () => {
    const user = userEvent.setup();
    render(
      <RuleTreeEditor
        candidate={SAMPLE_CANDIDATE}
        onSave={vi.fn()}
        onClose={vi.fn()}
      />
    );

    // Initial state: Extracted Evidence badge is present
    expect(screen.getAllByText("✓ Extracted Evidence").length).toBeGreaterThan(0);

    // Edit income value
    const incomeInput = screen.getByDisplayValue("250000");
    await user.clear(incomeInput);
    await user.type(incomeInput, "350000");

    // The condition now shows Admin-Modified badge
    expect(await screen.findByText("✎ Admin-Modified")).toBeInTheDocument();
    expect(screen.getByDisplayValue("350000")).toBeInTheDocument();
  });

  it("displays evidence popover with source quote and snapshot reference", async () => {
    const user = userEvent.setup();
    render(
      <RuleTreeEditor
        candidate={SAMPLE_CANDIDATE}
        onSave={vi.fn()}
        onClose={vi.fn()}
      />
    );

    const viewQuoteBtns = screen.getAllByRole("button", { name: "View Source Quote" });
    await user.click(viewQuoteBtns[0]);

    // Source quote expanded
    expect(
      screen.getByText(/Must be a resident of Maharashtra state/)
    ).toBeInTheDocument();
    expect(screen.getByText("Section 1")).toBeInTheDocument();
  });

  it("displays validation error when required value is cleared", async () => {
    const user = userEvent.setup();
    render(
      <RuleTreeEditor
        candidate={SAMPLE_CANDIDATE}
        onSave={vi.fn()}
        onClose={vi.fn()}
      />
    );

    const valInput = screen.getByDisplayValue("MAHARASHTRA");
    await user.clear(valInput);

    // Validation warning appears
    expect(
      await screen.findByText(/Condition 'state' missing required value/)
    ).toBeInTheDocument();

    // Save button is disabled
    const saveBtn = screen.getByRole("button", { name: "Save Tree Changes" });
    expect(saveBtn).toBeDisabled();
  });

  it("successfully saves valid edited tree and invokes onSave callback", async () => {
    const user = userEvent.setup();
    const handleSave = vi.fn();
    mockAdminService.updateRuleCandidate.mockResolvedValue({
      candidate_id: "cand-1234",
      status: "CHANGES_REQUESTED",
    });

    render(
      <RuleTreeEditor
        candidate={SAMPLE_CANDIDATE}
        onSave={handleSave}
        onClose={vi.fn()}
      />
    );

    const saveBtn = screen.getByRole("button", { name: "Save Tree Changes" });
    expect(saveBtn).not.toBeDisabled();

    await user.click(saveBtn);

    await waitFor(() => {
      expect(mockAdminService.updateRuleCandidate).toHaveBeenCalledWith(
        "cand-1234",
        expect.objectContaining({
          rule_tree: expect.objectContaining({
            type: "group",
            operator: "AND",
          }),
        })
      );
      expect(handleSave).toHaveBeenCalled();
    });
  });

  it("displays error message on save failure", async () => {
    const user = userEvent.setup();
    mockAdminService.updateRuleCandidate.mockRejectedValue({
      response: { data: { detail: "Backend validation rejected rule tree." } },
    });

    render(
      <RuleTreeEditor
        candidate={SAMPLE_CANDIDATE}
        onSave={vi.fn()}
        onClose={vi.fn()}
      />
    );

    const saveBtn = screen.getByRole("button", { name: "Save Tree Changes" });
    await user.click(saveBtn);

    expect(
      await screen.findByText("Backend validation rejected rule tree.")
    ).toBeInTheDocument();
  });
});
