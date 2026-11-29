import { Link } from "react-router-dom";
import {
  CheckCircle,
  HelpCircle,
  XCircle,
  Search,
  FileText,
  ShieldCheck,
  UserCheck,
  ClipboardList,
  AlertTriangle,
  ArrowRight,
  ExternalLink,
} from "lucide-react";
import Card from "../components/ui/Card";
import Badge from "../components/ui/Badge";
import Button from "../components/ui/Button";

export default function HelpPage() {
  return (
    <div className="max-w-4xl mx-auto space-y-10 pb-12">
      {/* Header */}
      <header className="border-b border-line pb-6">
        <h1 className="text-[32px] font-bold text-ink mb-3">Help &amp; About VidyaSetu</h1>
        <p className="text-base text-ink-soft max-w-[70ch] leading-relaxed">
          VidyaSetu is a deterministic welfare intelligence platform designed to help citizens discover
          government welfare schemes and check eligibility with mathematical certainty — never approximations,
          unverified estimates, or generative AI guesses.
        </p>
      </header>

      {/* Core Principles */}
      <section aria-labelledby="principles-heading">
        <h2 id="principles-heading" className="text-xl font-semibold text-ink mb-4 flex items-center gap-2">
          <ShieldCheck className="h-5 w-5 text-accent" aria-hidden="true" />
          Core Platform Principles
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <Card className="h-full">
            <h3 className="text-base font-semibold text-ink mb-2">Deterministic Evaluation</h3>
            <p className="text-sm text-ink-soft mb-0 leading-relaxed">
              Every scheme rule is audited from official government gazettes and evaluated using structured logic
              trees. The same profile always yields the exact same auditable outcome.
            </p>
          </Card>
          <Card className="h-full">
            <h3 className="text-base font-semibold text-ink mb-2">Tri-State Accuracy</h3>
            <p className="text-sm text-ink-soft mb-0 leading-relaxed">
              We never assume an unstated fact is false. If information is missing, evaluation reports
              insufficient information rather than disqualifying you prematurely.
            </p>
          </Card>
          <Card className="h-full">
            <h3 className="text-base font-semibold text-ink mb-2">Citizen Privacy &amp; Ownership</h3>
            <p className="text-sm text-ink-soft mb-0 leading-relaxed">
              Your profile is bound directly to your authenticated citizen account. Only you can access or
              re-evaluate your eligibility records.
            </p>
          </Card>
        </div>
      </section>

      {/* Tri-State Eligibility Model */}
      <section aria-labelledby="tristate-heading">
        <h2 id="tristate-heading" className="text-xl font-semibold text-ink mb-3 flex items-center gap-2">
          <ClipboardList className="h-5 w-5 text-accent" aria-hidden="true" />
          Understanding Your Eligibility Results
        </h2>
        <p className="text-sm text-ink-soft mb-4 max-w-[75ch] leading-relaxed">
          VidyaSetu evaluates your profile against both Abstract Syntax Tree (AST) logical rule trees and official
          baseline criteria. Every assessment outcome falls into one of three distinct statuses:
        </p>

        <div className="space-y-4">
          {/* ELIGIBLE */}
          <div className="p-4 bg-paper-raised rounded-lg border border-line border-l-4 border-l-ok">
            <div className="flex items-center gap-2 mb-2">
              <CheckCircle className="h-5 w-5 text-ok shrink-0" aria-hidden="true" />
              <h3 className="text-base font-semibold text-ink mb-0">ELIGIBLE</h3>
              <Badge variant="ok" className="ml-auto">Qualified</Badge>
            </div>
            <p className="text-sm text-ink-soft mb-0 leading-relaxed">
              All mandatory conditions and criteria defined in the active scheme rule version are satisfied by your
              stored profile facts. You meet the official criteria to submit an application through the government portal.
            </p>
          </div>

          {/* INSUFFICIENT INFORMATION */}
          <div className="p-4 bg-paper-raised rounded-lg border border-line border-l-4 border-l-amber-500">
            <div className="flex items-center gap-2 mb-2">
              <HelpCircle className="h-5 w-5 text-amber-500 shrink-0" aria-hidden="true" />
              <h3 className="text-base font-semibold text-ink mb-0">INSUFFICIENT INFORMATION</h3>
              <Badge variant="neutral" className="bg-amber-100 text-amber-800 border-amber-300 ml-auto font-medium">
                Information Needed
              </Badge>
            </div>
            <p className="text-sm text-ink-soft mb-2 leading-relaxed">
              The scheme requires specific information that is currently missing from your profile (for example,
              annual family income, land holding size, or caste category).
            </p>
            <p className="text-xs text-amber-800 dark:text-amber-300 mb-0 font-medium">
              Action to take: Look at the highlighted missing fields on the Results card and click &quot;Provide missing info&quot;
              to update your profile questionnaire.
            </p>
          </div>

          {/* NOT ELIGIBLE */}
          <div className="p-4 bg-paper-raised rounded-lg border border-line border-l-4 border-l-excl">
            <div className="flex items-center gap-2 mb-2">
              <XCircle className="h-5 w-5 text-excl shrink-0" aria-hidden="true" />
              <h3 className="text-base font-semibold text-ink mb-0">NOT ELIGIBLE</h3>
              <Badge variant="excl" className="ml-auto">Disqualified</Badge>
            </div>
            <p className="text-sm text-ink-soft mb-0 leading-relaxed">
              Based on your stored profile facts, one or more mandatory eligibility requirements were not met (such
              as an income ceiling exceeded, age outside the eligible range, or state jurisdiction mismatch). The card
              explains the exact criterion that was not satisfied.
            </p>
          </div>
        </div>
      </section>

      {/* Accounts & Dynamic Questionnaires */}
      <section aria-labelledby="accounts-heading">
        <h2 id="accounts-heading" className="text-xl font-semibold text-ink mb-3 flex items-center gap-2">
          <UserCheck className="h-5 w-5 text-accent" aria-hidden="true" />
          Accounts &amp; Dynamic Profile Questionnaires
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <Card>
            <h3 className="text-base font-semibold text-ink mb-2">User Authentication &amp; Identity</h3>
            <p className="text-sm text-ink-soft mb-0 leading-relaxed">
              Citizens create private accounts using email and password. Each account is securely associated with
              a unique Citizen Identity (citizen_id). Your evaluations and profile details are encrypted and
              accessible only by you.
            </p>
          </Card>
          <Card>
            <h3 className="text-base font-semibold text-ink mb-2">Dynamic Questionnaires</h3>
            <p className="text-sm text-ink-soft mb-0 leading-relaxed">
              Questions are loaded dynamically from the platform database rather than hardcoded in the frontend.
              Answers are normalized into structured profile facts with version-pinned history and audit provenance.
            </p>
          </Card>
        </div>
      </section>

      {/* Explore Schemes */}
      <section aria-labelledby="explore-heading">
        <h2 id="explore-heading" className="text-xl font-semibold text-ink mb-3 flex items-center gap-2">
          <Search className="h-5 w-5 text-accent" aria-hidden="true" />
          Explore Schemes &amp; Multi-Dimensional Filtering
        </h2>
        <Card>
          <p className="text-sm text-ink-soft mb-4 leading-relaxed">
            Citizens can browse and discover government welfare schemes across India using our five-dimensional
            filtering engine:
          </p>
          <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3 text-xs mb-4">
            <div className="p-2.5 bg-surface-soft rounded border border-line">
              <strong className="block text-ink mb-1">Keyword Search</strong>
              <span className="text-ink-soft">Search scheme names, descriptions, and official program codes.</span>
            </div>
            <div className="p-2.5 bg-surface-soft rounded border border-line">
              <strong className="block text-ink mb-1">Target Persona</strong>
              <span className="text-ink-soft">Filter schemes tailored for Farmers, Students, Women, Seniors, and more.</span>
            </div>
            <div className="p-2.5 bg-surface-soft rounded border border-line">
              <strong className="block text-ink mb-1">Annual Income</strong>
              <span className="text-ink-soft">Match schemes where your annual family income falls within the threshold.</span>
            </div>
            <div className="p-2.5 bg-surface-soft rounded border border-line">
              <strong className="block text-ink mb-1">State Jurisdiction</strong>
              <span className="text-ink-soft">Find schemes specific to your state as well as nationwide Central schemes.</span>
            </div>
            <div className="p-2.5 bg-surface-soft rounded border border-line">
              <strong className="block text-ink mb-1">Age Limits</strong>
              <span className="text-ink-soft">Ensure your age satisfies the minimum and maximum eligibility limits.</span>
            </div>
            <div className="p-2.5 bg-surface-soft rounded border border-line">
              <strong className="block text-ink mb-1">Scheme Category</strong>
              <span className="text-ink-soft">Browse by sector: Agriculture, Education, Health, Social Welfare, and Housing.</span>
            </div>
          </div>
          <Button to="/explore" variant="secondary" size="sm" className="gap-1.5">
            Open Scheme Explorer <ArrowRight className="h-3.5 w-3.5" />
          </Button>
        </Card>
      </section>

      {/* What-If Eligibility Simulation */}
      <section aria-labelledby="simulation-heading">
        <h2 id="simulation-heading" className="text-xl font-semibold text-ink mb-3 flex items-center gap-2">
          <HelpCircle className="h-5 w-5 text-accent" aria-hidden="true" />
          What-If Eligibility Simulation
        </h2>
        <Card>
          <p className="text-sm text-ink-soft mb-3 leading-relaxed">
            On your Results page, the <strong>What-If Eligibility Simulation</strong> tool allows you to test hypothetical
            profile adjustments (such as simulated annual income, educational enrollment, or marital status) to explore
            future eligibility opportunities without altering your verified citizen profile.
          </p>
          <p className="text-xs text-ink-soft mb-0">
            Simulations execute the deterministic evaluation engine against temporary in-memory overrides, displaying
            comparative before-and-after results without modifying saved database records.
          </p>
        </Card>
      </section>

      {/* Document Readiness */}
      <section aria-labelledby="docs-heading">
        <h2 id="docs-heading" className="text-xl font-semibold text-ink mb-3 flex items-center gap-2">
          <FileText className="h-5 w-5 text-accent" aria-hidden="true" />
          Document Readiness vs. Eligibility Facts
        </h2>
        <Card>
          <p className="text-sm text-ink-soft mb-3 leading-relaxed">
            In VidyaSetu, <strong>eligibility facts</strong> and <strong>document readiness</strong> are strictly separate:
          </p>
          <ul className="space-y-2 text-sm text-ink-soft mb-4">
            <li className="flex items-start gap-2">
              <span className="text-accent font-bold">•</span>
              <span>
                <strong className="text-ink">Eligibility Facts:</strong> Criteria such as income, age, land ownership,
                and state residence that determine whether you qualify under the published scheme rules.
              </span>
            </li>
            <li className="flex items-start gap-2">
              <span className="text-accent font-bold">•</span>
              <span>
                <strong className="text-ink">Document Readiness:</strong> Uploading the required physical proofs (e.g.
                Aadhaar card, 7/12 Land Record, Income Certificate) at the Document Center to ensure you are ready
                when applying.
              </span>
            </li>
          </ul>
          <p className="text-xs text-ink-soft mb-0">
            A scheme marked <Badge variant="ok" className="text-[11px] py-0 px-1.5">ELIGIBLE</Badge> indicates that your
            profile qualifies. You may still need to gather or verify mandatory documents before final submission.
          </p>
        </Card>
      </section>

      {/* Important Disclaimer */}
      <section aria-labelledby="disclaimer-heading">
        <div className="p-4 bg-accent-tint/30 rounded-lg border border-accent/40 flex items-start gap-3">
          <AlertTriangle className="h-5 w-5 text-accent-ink shrink-0 mt-0.5" aria-hidden="true" />
          <div className="space-y-1.5 text-xs text-ink-soft">
            <h3 id="disclaimer-heading" className="text-sm font-semibold text-ink mb-0">
              Official Disclaimer &amp; Advisory Scope
            </h3>
            <p className="leading-relaxed mb-0">
              VidyaSetu is an independent pre-application advisory and intelligence platform. We do not process government
              applications, disburse funds, or grant official statutory approvals. Eligibility assessments are based on published
              rules and stored profile data. Final scheme benefits are determined exclusively by the respective government
              departments and implementing agencies following official verification.
            </p>
          </div>
        </div>
      </section>

      {/* Quick Navigation Footer */}
      <div className="pt-6 border-t border-line flex flex-wrap gap-3">
        <Button to="/explore" variant="primary">
          Explore All Schemes
        </Button>
        <Button to="/check-eligibility" variant="secondary">
          Check Eligibility
        </Button>
        <Button to="/documents" variant="secondary">
          Document Center
        </Button>
        <Button to="/profile" variant="secondary">
          My Profile
        </Button>
      </div>
    </div>
  );
}
