import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AccessibilityToolbar from "../AccessibilityToolbar";
import LatestUpdatesBar from "../LatestUpdatesBar";
import Layout from "../Layout";

vi.mock("../Header", () => ({ default: () => null }));
vi.mock("../Footer", () => ({ default: () => null }));

vi.mock("../../../i18n/LanguageContext", () => ({
  useLanguage: () => ({
    t: (_key, fallback) => fallback || _key,
  }),
}));

describe("AccessibilityToolbar", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.style.removeProperty("font-size");
    document.documentElement.removeAttribute("data-contrast");
  });

  it("scales root font size, toggles high contrast, and persists across remount", () => {
    const { unmount } = render(<AccessibilityToolbar />);

    expect(screen.getByRole("link", { name: /skip to main content/i })).toHaveAttribute(
      "href",
      "#main-content"
    );

    const incBtn = screen.getAllByRole("button", { name: /increase text size/i })[0];
    const resetBtn = screen.getAllByRole("button", { name: /reset text size/i })[0];
    const decBtn = screen.getAllByRole("button", { name: /decrease text size/i })[0];
    const contrastBtn = screen.getAllByRole("button", { name: /toggle high contrast mode/i })[0];

    fireEvent.click(incBtn);
    expect(document.documentElement.style.fontSize).toBe("109.375%");

    fireEvent.click(contrastBtn);
    expect(document.documentElement.getAttribute("data-contrast")).toBe("high");

    // Remount to confirm localStorage persistence
    unmount();
    document.documentElement.style.removeProperty("font-size");
    document.documentElement.removeAttribute("data-contrast");

    render(<AccessibilityToolbar />);
    expect(document.documentElement.style.fontSize).toBe("109.375%");
    expect(document.documentElement.getAttribute("data-contrast")).toBe("high");

    // Reset and decrease
    fireEvent.click(screen.getAllByRole("button", { name: /reset text size/i })[0]);
    expect(document.documentElement.style.fontSize).toBe("");

    fireEvent.click(screen.getAllByRole("button", { name: /decrease text size/i })[0]);
    expect(document.documentElement.style.fontSize).toBe("93.75%");
    expect(decBtn).toBeEnabled();
    expect(resetBtn).toBeTruthy();
  });

  it("scales relative to the 125% desktop baseline when wide desktop media query matches", () => {
    const origMatchMedia = window.matchMedia;
    window.matchMedia = vi.fn().mockImplementation((query) => ({
      matches: query === "(min-width: 1320px)",
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }));
    try {
      render(<AccessibilityToolbar />);
      expect(document.documentElement.style.fontSize).toBe("");

      fireEvent.click(screen.getAllByRole("button", { name: /increase text size/i })[0]);
      expect(document.documentElement.style.fontSize).toBe("136.71875%");

      fireEvent.click(screen.getAllByRole("button", { name: /reset text size/i })[0]);
      expect(document.documentElement.style.fontSize).toBe("");

      fireEvent.click(screen.getAllByRole("button", { name: /decrease text size/i })[0]);
      expect(document.documentElement.style.fontSize).toBe("117.1875%");
    } finally {
      window.matchMedia = origMatchMedia;
    }
  });

  it("forwards selected text to the multilingual speech engine", () => {
    const readSelection = vi.fn();
    const oldGetSelection = window.getSelection;
    document.documentElement.lang = "hi";
    window.getSelection = () => ({ toString: () => "sample selected text" });
    window.addEventListener("a11y-read-selection", readSelection);
    try {
      render(<AccessibilityToolbar />);
      fireEvent.keyDown(document, { key: "F2", ctrlKey: true });
      fireEvent.click(screen.getByRole("button", { name: /read selected text/i }));
      fireEvent.mouseUp(document.body);
      expect(readSelection).toHaveBeenCalledOnce();
      expect(readSelection.mock.calls[0][0].detail).toEqual({ text: "sample selected text" });
    } finally {
      window.removeEventListener("a11y-read-selection", readSelection);
      window.getSelection = oldGetSelection;
      document.documentElement.lang = "en";
    }
  });

  it("forwards selection in the active non-English locale", () => {
    const readSelection = vi.fn();
    const oldGetSelection = window.getSelection;
    document.documentElement.lang = "as";
    window.getSelection = () => ({ toString: () => "sample regional language text" });
    window.addEventListener("a11y-read-selection", readSelection);
    try {
      render(<AccessibilityToolbar />);
      fireEvent.keyDown(document, { key: "F2", ctrlKey: true });
      fireEvent.click(screen.getByRole("button", { name: /read selected text/i }));
      fireEvent.mouseUp(document.body);
      expect(readSelection.mock.calls[0][0].detail).toEqual({ text: "sample regional language text" });
      expect(document.documentElement.lang).toBe("as");
    } finally {
      window.removeEventListener("a11y-read-selection", readSelection);
      window.getSelection = oldGetSelection;
      document.documentElement.lang = "en";
    }
  });
});

describe("LatestUpdatesBar", () => {
  it("hides gracefully when no announcements are active", () => {
    const { container } = render(
      <MemoryRouter>
        <LatestUpdatesBar items={[]} />
      </MemoryRouter>
    );
    expect(container.firstChild).toBeNull();
  });

  it("navigates next/previous and toggles pause/resume", () => {
    render(
      <MemoryRouter>
        <LatestUpdatesBar />
      </MemoryRouter>
    );

    expect(screen.getByText("Latest Updates")).toBeInTheDocument();
    expect(screen.getByText(/explore all welfare schemes in one place/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /next update/i }));
    expect(screen.getByText(/check which government schemes you qualify for/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /previous update/i }));
    expect(screen.getByText(/explore all welfare schemes in one place/i)).toBeInTheDocument();

    const pauseBtn = screen.getByRole("button", { name: /pause updates/i });
    fireEvent.click(pauseBtn);
    expect(screen.getByRole("button", { name: /resume updates/i })).toBeInTheDocument();
  });
});

describe("Citizen Layout latest updates placement", () => {
  it("shows the updates bar on home only", () => {
    const { unmount } = render(
      <MemoryRouter initialEntries={["/"]}>
        <Routes>
          <Route element={<Layout />}>
            <Route path="/" element={<div>Home content</div>} />
          </Route>
        </Routes>
      </MemoryRouter>
    );
    expect(screen.getByText("Latest Updates")).toBeInTheDocument();

    unmount();
    render(
      <MemoryRouter initialEntries={["/profile"]}>
        <Routes>
          <Route element={<Layout />}>
            <Route path="/profile" element={<div>Profile content</div>} />
          </Route>
        </Routes>
      </MemoryRouter>
    );
    expect(screen.queryByText("Latest Updates")).not.toBeInTheDocument();
  });
});
