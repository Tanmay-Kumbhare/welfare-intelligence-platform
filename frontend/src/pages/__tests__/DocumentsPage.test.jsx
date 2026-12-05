import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { BrowserRouter } from "react-router-dom";
import { vi, describe, it, expect, beforeEach, afterEach } from "vitest";
import DocumentsPage from "../DocumentsPage";
import { authService, citizenService, documentService } from "../../services/api";

vi.mock("../../services/api", () => ({
  authService: {
    me: vi.fn(),
  },
  citizenService: {
    get: vi.fn(),
  },
  documentService: {
    getRequirements: vi.fn(),
    upload: vi.fn(),
    delete: vi.fn(),
    download: vi.fn(),
    triggerOCR: vi.fn(),
    getOCR: vi.fn(),
  },
  __esModule: true,
  default: {},
}));

const mockRequirements = {
  STUDENT: [
    {
      type: "AADHAAR_CARD",
      name: "Aadhaar Card",
      required: true,
      document: {
        document_id: "doc-1",
        original_filename: "aadhaar.pdf",
        detected_type: "AADHAAR_CARD",
        validation_status: "VALID",
        validation_message: "Valid Aadhaar Card",
      },
    },
    {
      type: "10TH_MARKSHEET",
      name: "10th Marksheet",
      required: true,
      document: {
        document_id: "doc-2",
        original_filename: "fake_sheet.pdf",
        detected_type: "UNKNOWN",
        validation_status: "INVALID",
        validation_message: "Does not match mark sheet format",
      },
    },
    {
      type: "INCOME_CERTIFICATE",
      name: "Income Certificate",
      required: true,
      document: {
        document_id: "doc-3",
        original_filename: "income.pdf",
        detected_type: "INCOME_CERTIFICATE",
        validation_status: "REVIEW_REQUIRED",
        validation_message: "Manual review required",
      },
    },
    {
      type: "CASTE_CERTIFICATE",
      name: "Caste Certificate",
      required: true,
      document: null,
    },
    {
      type: "SPORTS_CERTIFICATE",
      name: "Sports Certificate",
      required: false,
      document: null,
    },
  ],
};

describe("DocumentsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    global.URL.createObjectURL = vi.fn().mockReturnValue("blob:http://localhost/test-blob");
    global.URL.revokeObjectURL = vi.fn();
    authService.me.mockResolvedValue({
      data: { citizen_id: "cit-123" },
    });
    citizenService.get.mockResolvedValue({
      data: { citizen_id: "cit-123", full_name: "Aarav Sharma" },
    });
    documentService.getRequirements.mockResolvedValue({
      data: mockRequirements,
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  const renderPage = () => {
    return render(
      <BrowserRouter>
        <DocumentsPage />
      </BrowserRouter>
    );
  };

  it("keeps document upload available while account lookup is pending", () => {
    authService.me.mockReturnValue(new Promise(() => {}));
    renderPage();
    expect(screen.getByText(/Loading your documents/i)).toBeInTheDocument();
  });

  it("allows document upload before a citizen profile exists", async () => {
    authService.me.mockResolvedValue({ data: { citizen_id: null } });
    renderPage();

    await waitFor(() => {
      expect(screen.getByText(/Upload & Verify Documents/i)).toBeInTheDocument();
    });
  });

  it("renders requirements, status badges, and summary counts correctly", async () => {
    renderPage();

    await waitFor(() => {
      expect(screen.getByText("Your Documents")).toBeInTheDocument();
    });

    // Summary counts: 4 total required, 1 valid, 1 invalid, 1 review, 1 not uploaded
    expect(screen.getByText("4 total required documents")).toBeInTheDocument();
    expect(screen.getByText("1 valid")).toBeInTheDocument();
    expect(screen.getByText("1 invalid")).toBeInTheDocument();
    expect(screen.getByText("1 review required")).toBeInTheDocument();
    expect(screen.getByText("1 not uploaded")).toBeInTheDocument();

    // Check individual document items
    expect(screen.getAllByText("Aadhaar Card").length).toBeGreaterThan(0);
    expect(screen.getByText("Valid")).toBeInTheDocument();

    expect(screen.getAllByText("10th Marksheet").length).toBeGreaterThan(0);
    expect(screen.getByText("Incorrect document")).toBeInTheDocument();
    expect(screen.getByText("Does not match mark sheet format")).toBeInTheDocument();

    expect(screen.getAllByText("Income Certificate").length).toBeGreaterThan(0);
    expect(screen.getByText("Review Required")).toBeInTheDocument();

    expect(screen.getAllByText("Caste Certificate").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Not uploaded").length).toBeGreaterThanOrEqual(2);
  });

  it("uploads a document via documentService and triggers refresh", async () => {
    documentService.upload.mockResolvedValue({
      data: { message: "Uploaded" },
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getAllByText("Caste Certificate").length).toBeGreaterThan(0);
    });

    const fileInput = screen.getByLabelText("Upload Caste Certificate");
    const testFile = new File(["dummy content"], "caste.pdf", { type: "application/pdf" });

    await userEvent.upload(fileInput, testFile);

    const uploadButton = screen.getByRole("button", { name: "Upload Document" });
    expect(uploadButton).toBeInTheDocument();

    await userEvent.click(uploadButton);

    await waitFor(() => {
      expect(documentService.upload).toHaveBeenCalledWith(
        "cit-123",
        expect.objectContaining({
          requirement_type: "CASTE_CERTIFICATE",
          filename: "caste.pdf",
          content_type: "application/pdf",
        })
      );
    });

    // Requirements refreshed
    expect(documentService.getRequirements).toHaveBeenCalledTimes(2);
  });

  it("deletes an existing uploaded document after user confirmation", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    documentService.delete.mockResolvedValue({
      data: { message: "Deleted" },
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getAllByText("Aadhaar Card").length).toBeGreaterThan(0);
    });

    const deleteButtons = screen.getAllByRole("button", { name: "Delete Document" });
    expect(deleteButtons.length).toBeGreaterThan(0);

    await userEvent.click(deleteButtons[0]);

    expect(confirmSpy).toHaveBeenCalledWith("Are you sure you want to delete your uploaded Aadhaar Card?");
    await waitFor(() => {
      expect(documentService.delete).toHaveBeenCalledWith("cit-123", "doc-1");
    });

    // Should refresh requirements
    expect(documentService.getRequirements).toHaveBeenCalledTimes(2);
  });

  it("cancels document deletion when user declines confirmation", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    renderPage();

    await waitFor(() => {
      expect(screen.getAllByText("Aadhaar Card").length).toBeGreaterThan(0);
    });

    const deleteButtons = screen.getAllByRole("button", { name: "Delete Document" });
    await userEvent.click(deleteButtons[0]);

    expect(confirmSpy).toHaveBeenCalled();
    expect(documentService.delete).not.toHaveBeenCalled();
    expect(documentService.getRequirements).toHaveBeenCalledTimes(1);
  });

  it("displays an error message when document deletion fails", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    documentService.delete.mockRejectedValue({
      response: { data: { detail: "Document could not be deleted" } },
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getAllByText("Aadhaar Card").length).toBeGreaterThan(0);
    });

    const deleteButtons = screen.getAllByRole("button", { name: "Delete Document" });
    await userEvent.click(deleteButtons[0]);

    await waitFor(() => {
      expect(screen.getByText("Document could not be deleted")).toBeInTheDocument();
    });
   });
  it("views an uploaded document by calling documentService.download and opening a window", async () => {
    const windowOpenSpy = vi.spyOn(window, "open").mockImplementation(() => {});
    // createObjectURL already mocked
    documentService.download.mockResolvedValue({
      data: new Uint8Array([1, 2, 3]),
      headers: { "content-type": "application/pdf" },
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getAllByText("Aadhaar Card").length).toBeGreaterThan(0);
    });

    const viewButtons = screen.getAllByRole("button", { name: /view/i });
    expect(viewButtons.length).toBeGreaterThan(0);

    await userEvent.click(viewButtons[0]);

    await waitFor(() => {
      expect(documentService.download).toHaveBeenCalledWith("cit-123", "doc-1", "inline");
      expect(global.URL.createObjectURL).toHaveBeenCalled();
      expect(windowOpenSpy).toHaveBeenCalledWith("blob:http://localhost/test-blob", "_blank", "noopener,noreferrer");
    });
  });

  it("downloads an uploaded document with safe filename", async () => {
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    // createObjectURL already mocked
    // revokeObjectURL already mocked
    documentService.download.mockResolvedValue({
      data: new Uint8Array([1, 2, 3]),
      headers: { "content-type": "application/pdf" },
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getAllByText("Aadhaar Card").length).toBeGreaterThan(0);
    });

    const downloadButtons = screen.getAllByRole("button", { name: /download/i });
    expect(downloadButtons.length).toBeGreaterThan(0);

    await userEvent.click(downloadButtons[0]);

    await waitFor(() => {
      expect(documentService.download).toHaveBeenCalledWith("cit-123", "doc-1", "attachment");
    });
  });

  it("displays an error message when document viewing or downloading fails", async () => {
    documentService.download.mockRejectedValue({
      response: { data: { detail: "Document file not found on disk" } },
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getAllByText("Aadhaar Card").length).toBeGreaterThan(0);
    });

    const viewButtons = screen.getAllByRole("button", { name: /view/i });
    await userEvent.click(viewButtons[0]);

    await waitFor(() => {
      expect(screen.getByText("Document file not found on disk")).toBeInTheDocument();
    });
  });

  it("triggers text extraction when Extract Text button is clicked", async () => {
    documentService.triggerOCR.mockResolvedValue({
      data: {
        document_id: "doc-1",
        ocr_status: "COMPLETED",
        engine_used: "pymupdf_native",
      },
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getAllByText("Aadhaar Card").length).toBeGreaterThan(0);
    });

    const extractButtons = screen.getAllByRole("button", { name: /extract text/i });
    expect(extractButtons.length).toBeGreaterThan(0);

    await userEvent.click(extractButtons[0]);

    await waitFor(() => {
      expect(documentService.triggerOCR).toHaveBeenCalledWith("cit-123", "doc-1");
      expect(documentService.getRequirements).toHaveBeenCalled();
    });
  });

  it("displays processing indicator while extracting text", async () => {
    let resolveOCR;
    documentService.triggerOCR.mockReturnValue(
      new Promise((resolve) => {
        resolveOCR = resolve;
      })
    );

    renderPage();

    await waitFor(() => {
      expect(screen.getAllByText("Aadhaar Card").length).toBeGreaterThan(0);
    });

    const extractButtons = screen.getAllByRole("button", { name: /extract text/i });
    await userEvent.click(extractButtons[0]);

    expect(screen.getByText("Extracting...")).toBeInTheDocument();

    resolveOCR({
      data: { document_id: "doc-1", ocr_status: "COMPLETED" },
    });

    await waitFor(() => {
      expect(screen.queryByText("Extracting...")).not.toBeInTheDocument();
    });
  });

  it("opens modal and displays extracted text on View Extracted Text click", async () => {
    const ocrCompletedRequirements = {
      STUDENT: [
        {
          type: "AADHAAR_CARD",
          name: "Aadhaar Card",
          required: true,
          document: {
            document_id: "doc-completed",
            original_filename: "sample_aadhaar.pdf",
            detected_type: "AADHAAR_CARD",
            validation_status: "VALID",
            validation_message: "Valid Aadhaar Card",
            ocr_status: "COMPLETED",
          },
        },
      ],
    };

    documentService.getRequirements.mockResolvedValue({
      data: ocrCompletedRequirements,
    });
    documentService.getOCR.mockResolvedValue({
      data: {
        document_id: "doc-completed",
        ocr_status: "COMPLETED",
        extracted_text: "GOVERNMENT OF INDIA\nAADHAAR\nName: Rahul Sharma\nDOB: 01/01/2000",
      },
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getByText("OCR COMPLETED")).toBeInTheDocument();
    });

    const viewTextBtn = screen.getByRole("button", { name: /view extracted text/i });
    await userEvent.click(viewTextBtn);

    await waitFor(() => {
      expect(documentService.getOCR).toHaveBeenCalledWith("cit-123", "doc-completed");
      expect(screen.getByText("Extracted Document Text")).toBeInTheDocument();
      expect(screen.getByText(/GOVERNMENT OF INDIA/i)).toBeInTheDocument();
    });

    // Verify closing the modal
    const closeBtn = screen.getByRole("button", { name: "Close modal" });
    await userEvent.click(closeBtn);

    await waitFor(() => {
      expect(screen.queryByText("Extracted Document Text")).not.toBeInTheDocument();
    });
  });

  it("handles OCR extraction failure gracefully with error message and retry button", async () => {
    const ocrFailedRequirements = {
      STUDENT: [
        {
          type: "AADHAAR_CARD",
          name: "Aadhaar Card",
          required: true,
          document: {
            document_id: "doc-failed",
            original_filename: "blurred.png",
            detected_type: "AADHAAR_CARD",
            validation_status: "VALID",
            validation_message: "Valid Aadhaar Card",
            ocr_status: "FAILED",
            ocr_error: "Tesseract OCR engine is not installed or configured on the server.",
          },
        },
      ],
    };

    documentService.getRequirements.mockResolvedValue({
      data: ocrFailedRequirements,
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getByText("OCR FAILED")).toBeInTheDocument();
      expect(
        screen.getByText("Tesseract OCR engine is not installed or configured on the server.")
      ).toBeInTheDocument();
    });

    const retryBtn = screen.getByRole("button", { name: /retry text extraction/i });
    expect(retryBtn).toBeInTheDocument();
  });
});
