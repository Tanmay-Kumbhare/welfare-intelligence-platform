import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { BrowserRouter } from "react-router-dom";
import { vi, describe, it, expect, beforeEach } from "vitest";
import ProfilePage from "../ProfilePage";
import { authService, citizenService, documentService, formService } from "../../services/api";

vi.mock("../../services/api", () => ({
  authService: {
    me: vi.fn(),
  },
  citizenService: {
    get: vi.fn(),
    register: vi.fn(),
    update: vi.fn(),
    addEducation: vi.fn(),
    updateEducation: vi.fn(),
    getEducation: vi.fn(),
    getProfileFacts: vi.fn(),
    getFactHistory: vi.fn(),
    getExtractedPrefill: vi.fn(),
  },
  documentService: {
    ocrPreview: vi.fn(),
    upload: vi.fn(),
    triggerOCR: vi.fn(),
    extractData: vi.fn(),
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
    citizenService.update.mockResolvedValue(mockCitizen);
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

  it("Step 1 shows only Aadhaar upload, persists extra Aadhaar fields, and stores Aadhaar in Documents on save", async () => {
    window.localStorage.clear();
    if (!globalThis.URL.createObjectURL) {
      globalThis.URL.createObjectURL = vi.fn(() => "blob:mock-preview");
    }

    authService.me.mockResolvedValue({
      data: { user_id: "u-new", citizen_id: null, email: "new@example.com", full_name: "" },
    });
    citizenService.register.mockResolvedValue({
      data: { citizen_id: "c-new-1", full_name: "Aarav Sharma", location: { pincode: "411001" } },
    });
    documentService.ocrPreview.mockResolvedValue({
      data: {
        detected_doc_type: "aadhaar",
        confidence: 0.92,
        profile_fields: {
          first_name: "Aarav",
          last_name: "Sharma",
          dob: "2004-08-14",
          gender: "Male",
          mobile: null,
          address_line_1: "14 Shivaji Nagar",
          pincode: "411001",
          state: "Maharashtra",
          district: "Pune",
          village_or_city: "Pune",
        },
      },
    });
    documentService.upload.mockResolvedValue({ data: { document_id: "doc-aadhaar-1" } });
    documentService.triggerOCR.mockResolvedValue({ data: { ocr_status: "COMPLETED" } });
    documentService.extractData.mockResolvedValue({ data: { extraction_status: "COMPLETED" } });

    render(
      <BrowserRouter>
        <ProfilePage />
      </BrowserRouter>
    );

    const openAadhaarBtn = await screen.findByRole("button", {
      name: /Upload Aadhaar to Auto-fill/i,
    });
    fireEvent.click(openAadhaarBtn);

    // Only Aadhaar upload is shown on Step 1 (no marksheet/income/caste/PAN pills)
    expect(screen.queryByRole("button", { name: "10th Marksheet" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Income Certificate" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Caste Certificate" })).not.toBeInTheDocument();

    const fileInput = document.querySelector('input[type="file"]');
    const aadhaarFile = new File(["fake-aadhaar-bytes"], "adhar.png", { type: "image/png" });
    fireEvent.change(fileInput, { target: { files: [aadhaarFile] } });

    await waitFor(() => {
      expect(documentService.ocrPreview).toHaveBeenCalledWith(aadhaarFile, "aadhaar");
    });

    const applyBtn = await screen.findByRole("button", { name: /Apply to Profile/i });
    fireEvent.click(applyBtn);

    // Basic info populated
    expect(screen.getByDisplayValue("Aarav")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Sharma")).toBeInTheDocument();
    expect(screen.getByDisplayValue("2004-08-14")).toBeInTheDocument();
    expect(screen.queryByDisplayValue("9876543210")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Mobile Number \(10 digits\)/i), {
      target: { value: "9876543210" },
    });

    // Advance Step 1 -> saves Basic Info + extra Aadhaar location details & stores Aadhaar in Documents
    fireEvent.click(screen.getByRole("button", { name: /Next Step/i }));

    await waitFor(() => {
      expect(citizenService.register).toHaveBeenCalled();
    });
    const regPayload = citizenService.register.mock.calls[0][0];
    expect(regPayload.full_name).toBe("Aarav Sharma");
    expect(regPayload.location).toMatchObject({
      address_line_1: "14 Shivaji Nagar",
      pincode: "411001",
      state: "Maharashtra",
      district: "Pune",
      village_city: "Pune",
    });

    await waitFor(() => {
      expect(documentService.upload).toHaveBeenCalledWith(
        "c-new-1",
        expect.objectContaining({
          requirement_type: "IDENTITY_PROOF",
          filename: "adhar.png",
        })
      );
    });
    expect(documentService.triggerOCR).toHaveBeenCalledWith("c-new-1", "doc-aadhaar-1");
    expect(documentService.extractData).toHaveBeenCalledWith("c-new-1", "doc-aadhaar-1");
  });

  it("applies 10th and 12th marksheet OCR to separate education records and saves both documents", async () => {
    window.localStorage.clear();
    globalThis.URL.createObjectURL = vi.fn(() => "blob:mock-preview");
    citizenService.addEducation
      .mockResolvedValueOnce({ data: { record_id: "edu-10", level: "10TH_SSC" } })
      .mockResolvedValueOnce({ data: { record_id: "edu-12", level: "12TH_HSC" } });
    documentService.ocrPreview
      .mockResolvedValueOnce({
        data: {
          detected_doc_type: "marksheet_10",
          profile_fields: { first_name: "Aarav", last_name: "Sharma" },
          marksheet_data: {
            board: "MAHARASHTRA_STATE_BOARD",
            passing_year: 2020,
            total_marks: 468,
            max_marks: 500,
            percentage: 93.6,
            overall_result: "PASS",
            subjects: [
              { subject_name: "ENGLISH", max_marks: 100, total_marks: 90 },
              { subject_name: "MATHEMATICS", max_marks: 100, total_marks: 95 },
            ],
          },
        },
      })
      .mockResolvedValueOnce({
        data: {
          detected_doc_type: "marksheet_12",
          profile_fields: { first_name: "Aarav", last_name: "Sharma" },
          marksheet_data: {
            board: "MAHARASHTRA_STATE_BOARD",
            passing_year: 2022,
            total_marks: 450,
            max_marks: 500,
            percentage: 90,
            subjects: [{ name: "English", marks: 88 }],
          },
        },
      });
    documentService.upload
      .mockResolvedValueOnce({ data: { document_id: "doc-10" } })
      .mockResolvedValueOnce({ data: { document_id: "doc-12" } });

    render(
      <BrowserRouter>
        <ProfilePage />
      </BrowserRouter>
    );
    await waitFor(() => expect(screen.getByText("Personal & Identity")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Edit Profile" }));
    fireEvent.click(screen.getByRole("button", { name: /Next Step/i }));
    await screen.findByText(/Step 2 .*Education History/i);

    fireEvent.click(screen.getByRole("button", { name: /Upload 10th Marksheet to Auto-fill/i }));
    const class10Panel = await screen.findByText(/10th Marksheet \(Auto-fill & Save to Documents\)/i)
      .then((heading) => heading.closest("div.rounded-lg.border-amber-300"));
    const class10Input = class10Panel.querySelector('input[type="file"]');
    const marksheet10 = new File(["ssc"], "class-10.pdf", { type: "application/pdf" });
    fireEvent.change(class10Input, { target: { files: [marksheet10] } });
    await waitFor(() => expect(documentService.ocrPreview).toHaveBeenCalledWith(marksheet10, "marksheet_10"));
    expect(await screen.findByText("ENGLISH")).toBeInTheDocument();
    expect(screen.getByText("MATHEMATICS")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: /Apply to Profile/i }));
    await waitFor(() => expect(citizenService.addEducation).toHaveBeenCalledWith(
      "c-202",
      expect.objectContaining({
        level: "10TH_SSC",
        passing_year: 2020,
        percentage: 93.6,
        details: expect.objectContaining({ total_marks: 468, max_marks: 500 }),
      }),
      expect.anything()
    ));
    await waitFor(() => expect(documentService.upload).toHaveBeenCalledWith(
      "c-202",
      expect.objectContaining({ requirement_type: "10TH_MARKSHEET", filename: "class-10.pdf" })
    ));

    fireEvent.click(screen.getByRole("button", { name: /Upload 12th Marksheet to Auto-fill/i }));
    const class12Panel = await screen.findByText(/12th Marksheet \(Auto-fill & Save to Documents\)/i)
      .then((heading) => heading.closest("div.rounded-lg.border-amber-300"));
    const class12Input = class12Panel.querySelector('input[type="file"]');
    const marksheet12 = new File(["hsc"], "class-12.pdf", { type: "application/pdf" });
    fireEvent.change(class12Input, { target: { files: [marksheet12] } });
    await waitFor(() => expect(documentService.ocrPreview).toHaveBeenCalledWith(marksheet12, "marksheet_12"));
    fireEvent.click(await screen.findAllByRole("button", { name: /Apply to Profile/i }).then((buttons) => buttons.at(-1)));
    await waitFor(() => expect(citizenService.addEducation).toHaveBeenCalledWith(
      "c-202",
      expect.objectContaining({ level: "12TH_HSC", passing_year: 2022, percentage: 90 }),
      expect.anything()
    ));
    await waitFor(() => expect(documentService.upload).toHaveBeenCalledWith(
      "c-202",
      expect.objectContaining({ requirement_type: "12TH_MARKSHEET", filename: "class-12.pdf" })
    ));
  });
});
