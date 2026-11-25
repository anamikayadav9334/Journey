import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Card } from "../api/types";
import PriceBreakdown from "../components/PriceBreakdown";
import PropertyCard from "../components/PropertyCard";
import TripPanel, { BookingProgress } from "../components/TripPanel";
import { GOLDEN, trip } from "./fixtures";

afterEach(cleanup);

const CARD: Card = {
  kind: "property",
  property_id: 1,
  room_type_id: 1,
  title: "Casa Azul Villas · Private Pool Villa",
  subtitle: "Anjuna, North Goa",
  photo_url: null,
  match: "recommended",
  breakdown: GOLDEN,
  total_paise: GOLDEN.total_paise,
  actions: [{ label: "Hold for 24 hours", action: "hold", payload: { quote_id: "q1" } }],
  link: "/property/casa-azul-villas",
};

describe("PriceBreakdown", () => {
  it("shows the golden vector exactly as given", () => {
    render(<PriceBreakdown b={GOLDEN} />);
    expect(screen.getByText("₹18,500 × 2 nights")).toBeTruthy();
    expect(screen.getByText("₹37,000")).toBeTruthy();
    expect(screen.getByText("₹3,600")).toBeTruthy();
    expect(screen.getByText("Taxes (demo rate 12%)")).toBeTruthy();
    expect(screen.getByText("₹4,872")).toBeTruthy();
    expect(screen.getByText("₹45,472")).toBeTruthy();
  });
});

describe("PropertyCard", () => {
  it("hold button sends a structured hold action; view links to the property", () => {
    const onAction = vi.fn();
    render(
      <MemoryRouter>
        <PropertyCard card={CARD} trip={trip()} onAction={onAction} />
      </MemoryRouter>,
    );
    expect(screen.getByText("Recommended")).toBeTruthy();
    expect(screen.getByText("Illustrative photo · Private Pool Villa")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /hold for 24 hours/i }));
    expect(onAction).toHaveBeenCalledWith("hold", { quote_id: "q1" });
    expect(screen.getByRole("link", { name: "View property" }).getAttribute("href")).toBe("/property/casa-azul-villas");
  });

  it("hold is disabled while another hold is active", () => {
    const t = trip({ hold: { hold_id: "h", status: "active", expires_at: "2030-01-01T00:00:00Z" } });
    render(
      <MemoryRouter>
        <PropertyCard card={CARD} trip={t} onAction={vi.fn()} />
      </MemoryRouter>,
    );
    expect((screen.getByRole("button", { name: /hold/i }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("TripPanel", () => {
  it("shows fields, unconfirmed dates, and 'updated from'", () => {
    render(<TripPanel trip={trip({ guests: { adults: 4, children: 0, children_ages: [] } })} changes={{ guests: "3 adults" }} />);
    expect(screen.getByText("North Goa")).toBeTruthy();
    expect(screen.getByText("Fri 4 – Sun 6 Dec · 2 nights")).toBeTruthy();
    expect(screen.getByText('from "next weekend" · please confirm')).toBeTruthy();
    expect(screen.getByText("4 adults")).toBeTruthy();
    expect(screen.getByText("updated from 3 adults")).toBeTruthy();
    expect(screen.getByText("Up to ₹20,000 / night")).toBeTruthy();
  });

  it("booking progress marks completed steps", () => {
    render(<BookingProgress stage="hold" />);
    expect(screen.getAllByText(/\(done\)/)).toHaveLength(3);
  });
});
