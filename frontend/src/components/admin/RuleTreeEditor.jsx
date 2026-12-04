import { useState, useId } from "react";
import Button from "../ui/Button";
import Card from "../ui/Card";
import Input from "../ui/Input";
import Select from "../ui/Select";
import {
  BOOLEAN_VALUE_OPTIONS,
  ELIGIBILITY_RULE_OPERATORS,
  ELIGIBILITY_RULE_PARAMETERS,
  FAILURE_STAGE_CODES,
  GROUP_OPERATORS,
  PARAMETER_LABELS,
  generateTreeExplanation,
  operatorsForParameter,
  requiredValueKind,
} from "./rulesVocabulary";
import { extractApiErrorMessage } from "../../utils/apiError";
import { adminService } from "../../services/api";
import { shortId } from "./ingestionVocabulary";

/**
 * Visual Decision Tree Editor for Rule Candidates.
 *
 * Invariants & Capabilities:
 * - Recursive AND/OR groups and condition leaves.
 * - Facts and operators constrained to frozen vocabularies.
 * - Evidence remains attached with exact source text, page, section, confidence.
 * - Clearly distinguishes extracted/original vs admin-modified conditions.
 * - Client-side validation for immediate UX feedback; backend remains authoritative.
 * - Real-time human-readable explanation generated from the canonical AST.
 * - Saving updates candidate AST and transitions state (e.g. APPROVED -> CHANGES_REQUESTED).
 */

function generateNodeId() {
  return "node_" + Math.random().toString(36).substring(2, 11);
}

function ValueEditor({ parameterName, operator, value, onChange, inputId }) {
  const kind = requiredValueKind(parameterName, operator);

  if (kind === "list") {
    return (
      <input
        id={inputId}
        className="w-full text-xs border border-line rounded px-2 py-1.5 bg-paper text-ink font-mono"
        placeholder="e.g. BPL, AAY"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  }
  if (kind === "numeric") {
    return (
      <input
        id={inputId}
        type="number"
        step="any"
        className="w-full text-xs border border-line rounded px-2 py-1.5 bg-paper text-ink font-mono"
        placeholder="e.g. 60 or 300000"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  }
  if (kind === "boolean") {
    return (
      <select
        id={inputId}
        className="w-full text-xs border border-line rounded px-2 py-1.5 bg-paper text-ink font-mono"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        <option value="">— select —</option>
        {BOOLEAN_VALUE_OPTIONS.map((opt) => (
          <option key={opt.value} value={opt.value}>
            {opt.label}
          </option>
        ))}
      </select>
    );
  }
  return (
    <input
      id={inputId}
      className="w-full text-xs border border-line rounded px-2 py-1.5 bg-paper text-ink font-mono"
      placeholder="Value..."
      value={value}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

function TreeNode({
  node,
  depth = 0,
  path = [],
  onUpdateNode,
  onDeleteNode,
  onAddCondition,
  onAddGroup,
  onMoveNode,
  isLast = false,
  isRoot = false,
  candidate,
}) {
  const [showEvidence, setShowEvidence] = useState(false);
  const [collapsed, setCollapsed] = useState(false);

  const isGroup = node.type === "group";

  if (isGroup) {
    const isAnd = node.operator === "AND";
    const childrenCount = (node.children || []).length;

    return (
      <div className={`relative ${depth > 0 ? "ml-6 pl-4 border-l-2 border-line/60 my-2" : "my-1"}`}>
        {/* Tree branch glyph for visual structure */}
        {depth > 0 && (
          <div className="absolute -left-4 top-4 w-4 h-0.5 bg-line/60" />
        )}

        {/* Group Header Card */}
        <div className="bg-paper-raised/80 border border-line rounded-md p-3 shadow-xs">
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setCollapsed(!collapsed)}
                className="text-xs text-ink-soft hover:text-ink font-mono px-1 border border-line rounded bg-paper"
                title={collapsed ? "Expand group" : "Collapse group"}
              >
                {collapsed ? "+" : "−"}
              </button>

              <span
                className={`text-xs font-bold px-2.5 py-0.5 rounded font-mono ${
                  isAnd
                    ? "bg-accent-tint text-accent-ink border border-accent/20"
                    : "bg-purple-100 text-purple-900 border border-purple-300"
                }`}
              >
                {node.operator}
              </span>

              <span className="text-xs text-ink-soft">
                {isAnd ? "ALL must match" : "ANY may match"}
              </span>

              <button
                type="button"
                onClick={() =>
                  onUpdateNode(path, {
                    ...node,
                    operator: isAnd ? "OR" : "AND",
                  })
                }
                className="text-[11px] underline text-accent-ink hover:text-ink cursor-pointer ml-1"
                title="Switch between AND / OR"
              >
                Switch to {isAnd ? "OR" : "AND"}
              </button>

              <input
                className="text-xs border-b border-line bg-transparent px-1.5 py-0.5 text-ink font-medium max-w-[140px] focus:outline-none focus:border-accent"
                placeholder="Group label..."
                value={node.group_name || ""}
                onChange={(e) =>
                  onUpdateNode(path, { ...node, group_name: e.target.value })
                }
              />
            </div>

            {/* Action buttons */}
            <div className="flex items-center gap-1.5">
              <Button
                size="sm"
                variant="secondary"
                className="text-xs py-1 px-2"
                onClick={() => onAddCondition(path)}
              >
                + Condition
              </Button>
              <Button
                size="sm"
                variant="secondary"
                className="text-xs py-1 px-2"
                onClick={() => onAddGroup(path)}
              >
                + Sub-Group
              </Button>
              {!isRoot && (
                <>
                  <button
                    type="button"
                    onClick={() => onMoveNode(path, "up")}
                    className="text-xs text-ink-soft hover:text-ink px-1.5 py-0.5 border border-line rounded bg-paper"
                    title="Move up"
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    onClick={() => onMoveNode(path, "down")}
                    className="text-xs text-ink-soft hover:text-ink px-1.5 py-0.5 border border-line rounded bg-paper"
                    title="Move down"
                  >
                    ↓
                  </button>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="text-xs text-excl-ink hover:bg-excl-tint py-1 px-2"
                    onClick={() => onDeleteNode(path)}
                  >
                    Delete Group
                  </Button>
                </>
              )}
            </div>
          </div>

          {childrenCount === 0 && (
            <p className="text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded p-2 mt-2">
              ⚠️ Group is empty. Add at least one condition or child group before saving.
            </p>
          )}
        </div>

        {/* Children rendering */}
        {!collapsed && childrenCount > 0 && (
          <div className="space-y-2 mt-2">
            {node.children.map((child, idx) => (
              <TreeNode
                key={child.node_id || `${path.join("-")}-${idx}`}
                node={child}
                depth={depth + 1}
                path={[...path, idx]}
                onUpdateNode={onUpdateNode}
                onDeleteNode={onDeleteNode}
                onAddCondition={onAddCondition}
                onAddGroup={onAddGroup}
                onMoveNode={onMoveNode}
                isLast={idx === childrenCount - 1}
                isRoot={false}
                candidate={candidate}
              />
            ))}
          </div>
        )}
      </div>
    );
  }

  // Condition Node
  const validOperators = operatorsForParameter(node.parameter_name, node.operator);

  const handleParamChange = (newParam) => {
    const newValidOps = operatorsForParameter(newParam);
    const validOp = newValidOps.includes(node.operator) ? node.operator : newValidOps[0] || "==";
    onUpdateNode(path, {
      ...node,
      parameter_name: newParam,
      operator: validOp,
      is_modified: true,
    });
  };

  const handleOpChange = (newOp) => {
    onUpdateNode(path, {
      ...node,
      operator: newOp,
      is_modified: true,
    });
  };

  const handleValChange = (newVal) => {
    onUpdateNode(path, {
      ...node,
      required_value: newVal,
      is_modified: true,
    });
  };

  const handleUnitChange = (newUnit) => {
    onUpdateNode(path, {
      ...node,
      unit: newUnit,
      is_modified: true,
    });
  };

  const isExtracted = !node.is_modified && (node.source_span || node.source_text);

  return (
    <div className={`relative ${depth > 0 ? "ml-6 pl-4 border-l-2 border-line/60 my-1.5" : "my-1"}`}>
      {depth > 0 && (
        <div className="absolute -left-4 top-4 w-4 h-0.5 bg-line/60" />
      )}

      <div className="bg-paper border border-line rounded-md p-2.5 shadow-2xs hover:border-accent/40 transition-colors">
        <div className="flex items-start justify-between gap-2">
          {/* Main Condition Editor Controls */}
          <div className="grid grid-cols-1 sm:grid-cols-4 gap-2 flex-1">
            {/* Fact Parameter */}
            <div>
              <label className="block text-[10px] text-ink-soft font-semibold mb-0.5">
                Fact / Parameter
              </label>
              <select
                className="w-full text-xs border border-line rounded px-2 py-1.5 bg-white text-ink font-medium"
                value={node.parameter_name}
                onChange={(e) => handleParamChange(e.target.value)}
              >
                {ELIGIBILITY_RULE_PARAMETERS.map((param) => (
                  <option key={param} value={param}>
                    {PARAMETER_LABELS[param] || param} ({param})
                  </option>
                ))}
              </select>
            </div>

            {/* Operator */}
            <div>
              <label className="block text-[10px] text-ink-soft font-semibold mb-0.5">
                Operator
              </label>
              <select
                className="w-full text-xs border border-line rounded px-2 py-1.5 bg-white text-ink font-mono font-bold"
                value={node.operator}
                onChange={(e) => handleOpChange(e.target.value)}
              >
                {validOperators.map((op) => (
                  <option key={op} value={op}>
                    {op}
                  </option>
                ))}
              </select>
            </div>

            {/* Value */}
            <div>
              <label className="block text-[10px] text-ink-soft font-semibold mb-0.5">
                Required Value
              </label>
              <ValueEditor
                parameterName={node.parameter_name}
                operator={node.operator}
                value={node.required_value}
                onChange={handleValChange}
              />
            </div>

            {/* Unit */}
            <div>
              <label className="block text-[10px] text-ink-soft font-semibold mb-0.5">
                Unit (Optional)
              </label>
              <input
                className="w-full text-xs border border-line rounded px-2 py-1.5 bg-paper text-ink font-mono"
                placeholder="e.g. years, INR"
                value={node.unit || ""}
                onChange={(e) => handleUnitChange(e.target.value)}
              />
            </div>
          </div>

          {/* Action Tools */}
          <div className="flex items-center gap-1 pt-4">
            <button
              type="button"
              onClick={() => onMoveNode(path, "up")}
              className="text-xs text-ink-soft hover:text-ink px-1.5 py-0.5 border border-line rounded bg-paper"
              title="Move up"
            >
              ↑
            </button>
            <button
              type="button"
              onClick={() => onMoveNode(path, "down")}
              className="text-xs text-ink-soft hover:text-ink px-1.5 py-0.5 border border-line rounded bg-paper"
              title="Move down"
            >
              ↓
            </button>
            <button
              type="button"
              onClick={() => onDeleteNode(path)}
              className="text-xs text-excl-ink hover:bg-excl-tint px-2 py-1 rounded"
              title="Delete Condition"
            >
              ✕
            </button>
          </div>
        </div>

        {/* Provenance & Evidence Attached Info */}
        <div className="flex items-center justify-between gap-2 mt-2 pt-2 border-t border-line/40 text-[11px]">
          <div className="flex items-center gap-2">
            {isExtracted ? (
              <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] bg-ok-tint text-ok-ink font-semibold">
                ✓ Extracted Evidence
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] bg-amber-100 text-amber-800 font-semibold">
                ✎ Admin-Modified
              </span>
            )}

            {(node.source_span || node.source_text) && (
              <button
                type="button"
                onClick={() => setShowEvidence(!showEvidence)}
                className="text-accent-ink hover:underline cursor-pointer"
              >
                {showEvidence ? "Hide Source Quote" : "View Source Quote"}
              </button>
            )}
          </div>

          {node.confidence != null && isExtracted && (
            <span className="text-ink-soft font-mono text-[10px]">
              Confidence: {Math.round(node.confidence * 100)}%
            </span>
          )}
        </div>

        {/* Expandable Evidence Quote */}
        {showEvidence && (node.source_span || node.source_text) && (
          <div className="mt-2 p-2 rounded bg-accent-tint/15 border border-accent/20 text-xs">
            <p className="italic text-ink font-serif">
              &ldquo;{node.source_span || node.source_text}&rdquo;
            </p>
            <div className="flex items-center gap-3 mt-1.5 text-[11px] text-ink-soft flex-wrap">
              {candidate?.source_document_id && (
                <span>
                  Snapshot: <strong className="font-mono">{shortId(candidate.source_document_id)}</strong>
                </span>
              )}
              {node.source_section && (
                <span>Section: <strong>{node.source_section}</strong></span>
              )}
              {node.source_page && (
                <span>Page: <strong>{node.source_page}</strong></span>
              )}
              {node.extraction_method && (
                <span>Method: <strong className="font-mono">{node.extraction_method}</strong></span>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export default function RuleTreeEditor({ candidate, onSave, onClose }) {
  // Initialize tree from candidate.rule_tree, or synthesize if absent
  const [tree, setTree] = useState(() => {
    if (candidate?.rule_tree && candidate.rule_tree.type === "group") {
      return JSON.parse(JSON.stringify(candidate.rule_tree));
    }
    return {
      type: "group",
      node_id: generateNodeId(),
      group_name: candidate?.group_name || "Eligibility Group",
      operator: candidate?.group_operator || "AND",
      children: [
        {
          type: "condition",
          node_id: generateNodeId(),
          parameter_name: candidate?.parameter_name || "age",
          operator: candidate?.operator || ">=",
          required_value: candidate?.required_value || "18",
          unit: candidate?.unit || null,
          rule_description: candidate?.rule_description || null,
          source_span: candidate?.source_span || candidate?.source_text || null,
          source_text: candidate?.source_text || null,
          source_page: candidate?.source_page || null,
          source_section: candidate?.source_section || null,
          confidence: candidate?.confidence || 0.9,
          failure_stage_code: candidate?.failure_stage_code || "S0_ELIGIBILITY",
          is_modified: false,
          extraction_method: candidate?.extraction_method || "NLP_RULE_BASED",
        },
      ],
    };
  });

  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [showJson, setShowJson] = useState(false);

  // Helper to deep-clone tree
  const cloneTree = (t) => JSON.parse(JSON.stringify(t));

  // Traverse to target path in tree
  const updateNodeAtPath = (path, updatedNode) => {
    setTree((prev) => {
      const copy = cloneTree(prev);
      if (path.length === 0) {
        return updatedNode;
      }
      let current = copy;
      for (let i = 0; i < path.length - 1; i++) {
        current = current.children[path[i]];
      }
      current.children[path[path.length - 1]] = updatedNode;
      return copy;
    });
  };

  const deleteNodeAtPath = (path) => {
    if (path.length === 0) return;
    setTree((prev) => {
      const copy = cloneTree(prev);
      let current = copy;
      for (let i = 0; i < path.length - 1; i++) {
        current = current.children[path[i]];
      }
      const idx = path[path.length - 1];
      current.children.splice(idx, 1);
      return copy;
    });
  };

  const addConditionAtPath = (path) => {
    setTree((prev) => {
      const copy = cloneTree(prev);
      let current = copy;
      for (let i = 0; i < path.length; i++) {
        current = current.children[path[i]];
      }
      if (!current.children) current.children = [];
      current.children.push({
        type: "condition",
        node_id: generateNodeId(),
        parameter_name: "annual_income",
        operator: "<=",
        required_value: "300000",
        unit: "INR",
        rule_description: "annual family income <= 300000",
        is_modified: true,
        extraction_method: "MANUAL",
      });
      return copy;
    });
  };

  const addGroupAtPath = (path) => {
    setTree((prev) => {
      const copy = cloneTree(prev);
      let current = copy;
      for (let i = 0; i < path.length; i++) {
        current = current.children[path[i]];
      }
      if (!current.children) current.children = [];
      const newOp = current.operator === "AND" ? "OR" : "AND";
      current.children.push({
        type: "group",
        node_id: generateNodeId(),
        group_name: "Sub Group",
        operator: newOp,
        children: [
          {
            type: "condition",
            node_id: generateNodeId(),
            parameter_name: "is_bpl_card_holder",
            operator: "==",
            required_value: "true",
            is_modified: true,
            extraction_method: "MANUAL",
          },
        ],
      });
      return copy;
    });
  };

  const moveNodeAtPath = (path, direction) => {
    if (path.length === 0) return;
    setTree((prev) => {
      const copy = cloneTree(prev);
      let current = copy;
      for (let i = 0; i < path.length - 1; i++) {
        current = current.children[path[i]];
      }
      const idx = path[path.length - 1];
      const targetIdx = direction === "up" ? idx - 1 : idx + 1;
      if (targetIdx >= 0 && targetIdx < current.children.length) {
        const temp = current.children[idx];
        current.children[idx] = current.children[targetIdx];
        current.children[targetIdx] = temp;
      }
      return copy;
    });
  };

  // Client-side tree validation
  const validateTree = (node) => {
    const errors = [];
    if (!node) {
      errors.push("Tree is missing root group");
      return errors;
    }
    if (node.type === "group") {
      if (!["AND", "OR"].includes(node.operator)) {
        errors.push(`Invalid operator '${node.operator}'`);
      }
      if (!node.children || node.children.length === 0) {
        errors.push(`Group '${node.group_name || "Group"}' has no children`);
      } else {
        node.children.forEach((c) => errors.push(...validateTree(c)));
      }
    } else if (node.type === "condition") {
      if (!node.parameter_name) errors.push("Condition missing parameter");
      if (!node.operator) errors.push("Condition missing operator");
      if (node.required_value === undefined || node.required_value === null || String(node.required_value).trim() === "") {
        errors.push(`Condition '${node.parameter_name}' missing required value`);
      }
    }
    return errors;
  };

  const validationErrors = validateTree(tree);
  const isValid = validationErrors.length === 0;

  // Real-time human-readable preview
  const explanation = generateTreeExplanation(tree);

  const handleSave = async () => {
    if (!isValid) return;
    setSaving(true);
    setSaveError("");
    try {
      const updated = await adminService.updateRuleCandidate(candidate.candidate_id, {
        rule_tree: tree,
      });
      if (onSave) onSave(updated);
    } catch (err) {
      setSaveError(extractApiErrorMessage(err, "Failed to save decision tree."));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 overflow-y-auto bg-ink/50 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="bg-paper border border-line rounded-lg shadow-xl w-full max-w-4xl max-h-[90vh] flex flex-col overflow-hidden">
        {/* Header */}
        <div className="p-4 border-b border-line bg-paper-raised flex items-center justify-between">
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-lg font-bold text-ink">Visual Decision Tree Editor</h2>
              <span className="text-xs px-2 py-0.5 rounded font-mono font-semibold bg-accent-tint text-accent-ink border border-accent/20">
                Candidate ID: {shortId(candidate.candidate_id)}
              </span>
            </div>
            <p className="text-xs text-ink-soft mt-0.5">
              Edit the candidate&apos;s logical rule tree and evidence before governance publishing.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-ink-soft hover:text-ink text-lg font-bold px-2 py-1 rounded"
            title="Close"
          >
            ✕
          </button>
        </div>

        {/* Warning banner for APPROVED candidates */}
        {candidate.status === "APPROVED" && (
          <div className="bg-amber-50 border-b border-amber-200 px-4 py-2 text-xs text-amber-900 flex items-center gap-2">
            <span>⚠️</span>
            <span>
              This candidate was previously <strong>APPROVED</strong>. Saving material changes will transition it to{" "}
              <strong>CHANGES_REQUESTED</strong> so that it requires human re-approval before publishing.
            </span>
          </div>
        )}

        {/* Tree Body */}
        <div className="p-4 overflow-y-auto flex-1 space-y-4">
          {saveError && (
            <div className="p-3 rounded bg-excl-tint border border-excl/20 text-xs text-excl-ink">
              {saveError}
            </div>
          )}

          {/* Interactive Tree Root */}
          <div>
            <TreeNode
              node={tree}
              depth={0}
              path={[]}
              onUpdateNode={updateNodeAtPath}
              onDeleteNode={deleteNodeAtPath}
              onAddCondition={addConditionAtPath}
              onAddGroup={addGroupAtPath}
              onMoveNode={moveNodeAtPath}
              isRoot={true}
              candidate={candidate}
            />
          </div>

          {/* Canonical Explanation Preview */}
          <Card className="bg-accent-tint/10 border-accent/20">
            <h3 className="text-xs font-bold text-accent-ink uppercase tracking-wider mb-1">
              Natural Language Explanation (Live Generated from AST)
            </h3>
            <p className="text-xs text-ink font-medium leading-relaxed">
              {explanation ? (
                <>Applicant must meet: <strong className="text-ink">{explanation}</strong></>
              ) : (
                <span className="text-ink-soft italic">No valid conditions yet.</span>
              )}
            </p>
          </Card>

          {/* Live Validation Warnings */}
          {!isValid && (
            <div className="p-3 rounded bg-amber-50 border border-amber-200 text-xs text-amber-900">
              <strong className="block font-semibold mb-1">Validation Warnings (resolve before saving):</strong>
              <ul className="list-disc list-inside space-y-0.5">
                {validationErrors.map((err, i) => (
                  <li key={i}>{err}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Debug JSON Accordion */}
          <div className="pt-2">
            <button
              type="button"
              onClick={() => setShowJson(!showJson)}
              className="text-xs text-ink-soft hover:text-ink font-mono underline"
            >
              {showJson ? "Hide Technical AST (JSON)" : "View Technical AST (JSON)"}
            </button>
            {showJson && (
              <pre className="mt-2 p-3 bg-ink text-paper rounded text-[11px] font-mono overflow-x-auto max-h-48">
                {JSON.stringify(tree, null, 2)}
              </pre>
            )}
          </div>
        </div>

        {/* Footer */}
        <div className="p-4 border-t border-line bg-paper-raised flex items-center justify-between">
          <div className="text-xs text-ink-soft">
            {isValid ? (
              <span className="text-ok-ink font-medium">✓ Valid Tree Structure</span>
            ) : (
              <span className="text-amber-700 font-medium">⚠️ {validationErrors.length} Issue(s) to fix</span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <Button size="sm" variant="secondary" onClick={onClose} disabled={saving}>
              Cancel
            </Button>
            <Button
              size="sm"
              variant="primary"
              onClick={handleSave}
              disabled={!isValid || saving}
            >
              {saving ? "Saving Changes…" : "Save Tree Changes"}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
