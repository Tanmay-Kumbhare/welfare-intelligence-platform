import { render, screen, waitFor, fireEvent, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { BrowserRouter } from "react-router-dom";
import { vi, describe, it, expect, beforeEach } from "vitest";
import ProfilePage from "../ProfilePage";
import { authService, citizenService, formService } from "../../services/api";

vi.mock("../../services/api", () => ({
  authService: {
    me: vi.fn(),
  },
  citizenService: {
    get: vi.fn(),
    getEducation: vi.fn(),
    getProfileFacts: vi.fn(),
    getFactHistory: vi.fn(),
    getExtractedPrefill: vi.fn(),
  },
  formService: {
    getActive: vi.fn(),
    getSavedAnswers: vi.fn(),
  },
  __esModule: true,
  default: {},
}));

const mockMe = {
  data: {
    user_id: "u-101",
    citizen_id: "c-202",
    email: "khushi@example.com",
    full_name: "Khushi Ghumre",
  },
};

const mockCitizen = {
  data: {
    citizen_id: "c-202",
    full_name: "Khushi Ghumre",
    date_of_birth: "2007-01-31",
    gender: "FEMALE",
    citizen_type: "STUDENT",
    mobile_number: "9876543210",
    email_id: "khushi@example.com",
    financial: {
      annual_income: 240000,
      employment_status: "STUDENT",
    },
    location: {
      address_line_1: "Koradi Road",
      district: "Nagpur",
      state: "Maharashtra",
      pincode: "440030",
    },
  },
};

const mockProfileFacts = {
  data: [
    {
      fact_id: "fact-1",
      citizen_id: "c-202",
      fact_code: "FULL_NAME",
      fact_label: "Full Name",
      fact_value: "Khushi S Ghumre",
      data_type: "STRING",
      source: "USER_INPUT",
      verified: false,
      verification_status: "PENDING_REVIEW",
      has_conflict: true,
      conflicting_value: "Khushi Ghumre",
      conflicting_document_name: "10th_marksheet.pdf",
      latest_document_name: "10th_marksheet.pdf",
      provenance_count: 2,
      provenance_records: [
        {
          provenance_id: "prov-1",
          source_type: "USER_INPUT",
          source_reference: "Profile Registration Form",
          action_performed: "FACT_CREATED",
          previous_value: null,
          new_value: "Khushi S Ghumre",
          verification_status: "USER_PROVIDED",
          created_at: "2026-11-01T10:00:00Z",
        },
        {
          provenance_id: "prov-2",
          source_type: "DOCUMENT",
          source_reference: "10th_marksheet.pdf",
          document_filename: "10th_marksheet.pdf",
          action_performed: "CONFLICT_DETECTED",
          previous_value: "Khushi S Ghumre",
          new_value: "Khushi Ghumre",
          verification_status: "PENDING_REVIEW",
          reason: "Document extracted value 'Khushi Ghumre' conflicts with existing profile value. Pending review.",
          created_at: "2026-11-06T15:30:00Z",
        },
      ],
    },
    {
      fact_id: "fact-2",
      citizen_id: "c-202",
      fact_code: "MARKS_PERCENTAGE",
      fact_label: "Academic Percentage",
      fact_value: "93.4",
      data_type: "DECIMAL",
      source: "DOCUMENT",
      verified: false,
      verification_status: "DOCUMENT_EXTRACTED",
      has_conflict: false,
      latest_document_name: "10th_marksheet.pdf",
      provenance_count: 1,
      provenance_records: [
        {
          provenance_id: "prov-3",
          source_type: "DOCUMENT",
          document_filename: "10th_marksheet.pdf",
          action_performed: "FACT_CREATED",
          previous_value: null,
          new_value: "93.4",
          verification_status: "DOCUMENT_EXTRACTED",
          created_at: "2026-11-06T15:30:00Z",
        },
      ],
    },
  ],
};

describe("ProfilePage Facts & Provenance Integration (Phase 4)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authService.me.mockResolvedValue(mockMe);
    citizenService.get.mockResolvedValue(mockCitizen);
    citizenService.getEducation.mockResolvedValue({ data: [] });
    citizenService.getProfileFacts.mockResolvedValue(mockProfileFacts);
    formService.getActive.mockResolvedValue({ data: { sections: [] } });
    formService.getSavedAnswers.mockResolvedValue({ data: { values: {} } });
  });

  it("renders profile fields in clean individual rows without Profile Facts & Document Provenance clutter", async () => {
    render(
      <BrowserRouter>
        <ProfilePage />
      </BrowserRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Personal & Identity")).toBeInTheDocument();
    });

    expect(screen.getByText("Address Line 1")).toBeInTheDocument();
    expect(screen.getByText("District")).toBeInTheDocument();
    expect(screen.getByText("PIN Code")).toBeInTheDocument();
    expect(screen.queryByText(/Profile Facts & Document Provenance/i)).not.toBeInTheDocument();
  });

  it("silently prefills blank wizard fields from extracted prefill without extra banners or overwriting saved values", async () => {
    citizenService.getExtractedPrefill.mockResolvedValue({
      data: {
        profile: {
          district: "Pune",
          village_city: "Kamptee",
          pincode: "441111",
          marital_status: "SINGLE",
          annual_income: 80000,
        },
        education_records: [],
        sources: [{ original_filename: "Domicile.pdf" }],
      },
    });

    render(
      <BrowserRouter>
        <ProfilePage />
      </BrowserRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Address Line 1")).toBeInTheDocument();
    });
    expect(screen.queryByText(/Document Prefill Available:/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Bank Account Details \(Extracted/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Edit Profile" }));
    expect(await screen.findByText(/Citizen Profile Wizard/i)).toBeInTheDocument();
    expect(screen.queryByText(/Prefilled \d+ blank field\(s\)/i)).not.toBeInTheDocument();

    // Jump to Step 5 (Location) via stepper button
    const step5Btn = screen.getByRole("button", { name: /5\s*Location/i });
    fireEvent.click(step5Btn);

    // Blank village_city should be prefilled with Kamptee, while saved district Nagpur & pincode 440030 stay preserved
    expect(await screen.findByDisplayValue("Kamptee")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Nagpur")).toBeInTheDocument();
    expect(screen.getByDisplayValue("440030")).toBeInTheDocument();
  });
});
