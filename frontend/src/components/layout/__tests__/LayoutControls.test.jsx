import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AccessibilityToolbar from "../AccessibilityToolbar";
import LatestUpdatesBar from "../LatestUpdatesBar";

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
