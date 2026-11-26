import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Ad } from "../api/types";
import Composer from "../components/Composer";
import SponsoredPanel from "../components/SponsoredPanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  delete (window as unknown as Record<string, unknown>).webkitSpeechRecognition;
});

// ---------------------------------------------------------------- voice

class FakeRecognizer {
  static last: FakeRecognizer | null = null;
  lang = "";
  interimResults = false;
  continuous = true;
  started = false;
  onresult: ((e: unknown) => void) | null = null;
  onerror: ((e: { error: string }) => void) | null = null;
  onend: (() => void) | null = null;
  constructor() {
    FakeRecognizer.last = this;
  }
  start() {
    this.started = true;
  }
  stop() {
    this.onend?.();
  }
  abort() {}
  hear(text: string) {
    const alt = Object.assign([{ transcript: text }], { isFinal: true });
    this.onresult?.({ resultIndex: 0, results: [alt] });
  }
}

describe("voice input", () => {
  it("hides the mic when the browser can't do speech", () => {
    render(<Composer onSend={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Speak your message" })).toBeNull();
  });

  it("puts the transcript in the box (editable) and sends with voice: true", () => {
    (window as unknown as Record<string, unknown>).webkitSpeechRecognition = FakeRecognizer;
    const onSend = vi.fn();
    render(<Composer onSend={onSend} />);
    fireEvent.click(screen.getByRole("button", { name: "Speak your message" }));
    const rec = FakeRecognizer.last!;
    expect(rec.started && rec.lang === "en-IN").toBe(true);
    expect(screen.getByRole("button", { name: "Stop listening" })).toBeTruthy();
    act(() => rec.hear("villa in goa this weekend"));
    act(() => rec.stop());
    const box = screen.getByLabelText("Message") as HTMLInputElement;
    expect(box.value).toBe("villa in goa this weekend");
    fireEvent.change(box, { target: { value: "villa in north goa this weekend" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onSend).toHaveBeenCalledWith("villa in north goa this weekend", { voice: true });
  });

  it("typed messages are not marked as voice; mic errors are explained", () => {
    (window as unknown as Record<string, unknown>).webkitSpeechRecognition = FakeRecognizer;
    const onSend = vi.fn();
    render(<Composer onSend={onSend} />);
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "hello" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onSend).toHaveBeenCalledWith("hello", undefined);
    fireEvent.click(screen.getByRole("button", { name: "Speak your message" }));
    act(() => FakeRecognizer.last!.onerror?.({ error: "not-allowed" }));
    expect(screen.getByRole("alert").textContent).toMatch(/Microphone access was blocked/);
  });
});

// ---------------------------------------------------------------- sponsored panel + upsell

const upsell: Ad = {
  id: null, slug: "breakfast", kind: "upsell", title: "Breakfast", body: "Daily breakfast",
  price_text: "₹450 per person per night", reason: "Add to your stay", sponsored: false,
  action: { label: "Add to trip", action: "add_addon", payload: { slug: "breakfast" } },
};
const cruise: Ad = {
  id: 1, slug: "goa-sunset-cruise", kind: "experience", title: "Sunset cruise", body: "Two hours",
  price_text: "From ₹1,500 per person", reason: "because you're in North Goa", sponsored: true,
};
const similar: Ad = {
  id: 5, slug: "similar-north-goa", kind: "property", title: "Palm Shade Villa, Assagao", body: "Quieter",
  price_text: "From ₹9,500 per night", reason: "because you're in North Goa", sponsored: true,
  photo_url: "/static/properties/palm-shade-villa/hero.webp", link: "/property/palm-shade-villa",
};

const panel = (props: Partial<Parameters<typeof SponsoredPanel>[0]> = {}) =>
  render(
    <MemoryRouter>
      <SponsoredPanel ads={[upsell, cruise, similar]} {...props} />
    </MemoryRouter>,
  );

describe("For your trip panel", () => {
  it("labels sponsored cards with the reason; upsells are not sponsored", () => {
    panel();
    expect(screen.getAllByText("Sponsored · because you're in North Goa")).toHaveLength(2);
    expect(screen.getByText("Add to your stay")).toBeTruthy();
    expect(screen.getByText("₹450 per person per night")).toBeTruthy();
  });

  it("Add to trip sends the structured add_addon action", () => {
    const onAction = vi.fn();
    panel({ onAction });
    fireEvent.click(screen.getByRole("button", { name: "Add to trip" }));
    expect(onAction).toHaveBeenCalledWith("add_addon", { slug: "breakfast" });
  });

  it("Add to trip is disabled once a room is on hold", () => {
    panel({ onAction: vi.fn(), locked: true });
    expect((screen.getByRole("button", { name: "Add to trip" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("Ask Journey about it logs the click and sends a guest message", () => {
    const onAsk = vi.fn();
    const onAdClick = vi.fn();
    panel({ onAsk, onAdClick });
    fireEvent.click(screen.getByRole("button", { name: "Ask Journey about it" }));
    expect(onAdClick).toHaveBeenCalledWith(similar);
    expect(onAsk).toHaveBeenCalledWith("Tell me about Palm Shade Villa");
    expect(screen.getByRole("link", { name: "View property" }).getAttribute("href")).toBe("/property/palm-shade-villa");
  });

  it("empty state", () => {
    render(
      <MemoryRouter>
        <SponsoredPanel ads={[]} />
      </MemoryRouter>,
    );
    expect(screen.getByText(/Ideas for your trip/)).toBeTruthy();
  });
});
