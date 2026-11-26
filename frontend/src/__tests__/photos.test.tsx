import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import Composer, { photoProblem } from "../components/Composer";
import MessageBubble from "../components/MessageBubble";

afterEach(cleanup);
beforeAll(() => {
  // jsdom lacks object URLs
  URL.createObjectURL = vi.fn(() => "blob:preview");
  URL.revokeObjectURL = vi.fn();
});

const file = (type: string, size = 1000) => new File([new Uint8Array(size)], "p", { type });

describe("photo checks before upload", () => {
  it("accepts jpeg/png/webp up to 4 MB", () => {
    expect(photoProblem(file("image/jpeg"))).toBeNull();
    expect(photoProblem(file("image/webp"))).toBeNull();
    expect(photoProblem(file("image/gif"))).toMatch(/JPEG, PNG or WebP/);
    expect(photoProblem(file("image/png", 4 * 1024 * 1024 + 1))).toMatch(/4 MB/);
  });
});

describe("Composer with a photo", () => {
  it("shows a preview and sends photo + note", async () => {
    const onSendPhoto = vi.fn().mockResolvedValue(undefined);
    render(<Composer onSend={vi.fn()} onSendPhoto={onSendPhoto} />);
    fireEvent.change(screen.getByLabelText("Attach a photo"), { target: { files: [file("image/jpeg")] } });
    expect(screen.getByAltText("Photo to send")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Is this free?" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(onSendPhoto).toHaveBeenCalledTimes(1));
    expect(onSendPhoto.mock.calls[0][1]).toBe("Is this free?");
    await waitFor(() => expect(screen.queryByAltText("Photo to send")).toBeNull());
  });

  it("rejects a wrong file type with a message", () => {
    render(<Composer onSend={vi.fn()} onSendPhoto={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Attach a photo"), { target: { files: [file("application/pdf")] } });
    expect(screen.getByRole("alert").textContent).toMatch(/JPEG, PNG or WebP/);
  });

  it("shows an upload error from the server", async () => {
    const onSendPhoto = vi.fn().mockRejectedValue(new Error("Up to 5 photos per chat."));
    render(<Composer onSend={vi.fn()} onSendPhoto={onSendPhoto} />);
    fireEvent.change(screen.getByLabelText("Attach a photo"), { target: { files: [file("image/png")] } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("Up to 5 photos per chat."));
  });
});

describe("guest bubble with a photo", () => {
  it("renders the photo even without text", () => {
    render(
      <MessageBubble
        msg={{ id: "1", role: "guest", text: "", cards: [], chips: [], tools: [], imageUrl: "/static/uploads/x.jpg" }}
        trip={null}
        onAction={vi.fn()}
      />,
    );
    expect(screen.getByAltText("Photo you sent").getAttribute("src")).toBe("/static/uploads/x.jpg");
  });
});
