import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import App from "../App.jsx";

// The real Google button needs Google's script and network; replace it with a
// plain button that "returns" a fake ID token when clicked.
vi.mock("@react-oauth/google", () => ({
  GoogleLogin: ({ onSuccess }) => (
    <button type="button" onClick={() => onSuccess({ credential: "fake-id-token" })}>
      Sign in with Google
    </button>
  ),
}));

const USER = { id: "u1", email: "sundar@example.com", name: "Sundar", avatar_url: null };
const PRODUCT = {
  id: "p1", name: "Washing machine", brand: "LG", model: null, status: "active",
  purchase_date: "2026-01-10", warranty_end_date: "2028-01-10", guarantee_end_date: null,
  lifespan_exceeded: false, missing_fields: ["store"],
};

/**
 * Fakes the backend: each key is "METHOD /path" and the value is [status, body].
 *
 * @param {Record<string, [number, any]>} routes
 * @returns {import("vitest").Mock} The fetch mock, to inspect calls.
 */
function mockBackend(routes) {
  const fetchMock = vi.fn(async (url, options = {}) => {
    const { pathname, search } = new URL(url);
    const key = `${options.method ?? "GET"} ${pathname}${search}`;
    const [status, body] = routes[key] ?? [404, { detail: `No mock for ${key}` }];
    return new Response(status === 204 ? null : JSON.stringify(body), { status });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("App", () => {
  beforeEach(() => vi.unstubAllGlobals());

  it("shows the login page when there is no session", async () => {
    mockBackend({ "GET /auth/me": [401, { detail: "Not logged in" }] });
    render(<App />);
    expect(await screen.findByText("Your purchases, always remembered.")).toBeInTheDocument();
  });

  it("logs in with the Google token, then shows the user's products", async () => {
    const fetchMock = mockBackend({
      "GET /auth/me": [401, { detail: "Not logged in" }],
      "POST /auth/google": [200, USER],
      "GET /products?status=active": [200, [PRODUCT]],
    });
    render(<App />);
    await userEvent.click(await screen.findByText("Sign in with Google"));

    expect(await screen.findByText("Washing machine")).toBeInTheDocument();
    expect(screen.getByText("Sundar")).toBeInTheDocument();
    expect(screen.getByText("Missing: store")).toBeInTheDocument();

    // The token went to the backend as JSON, with cookies allowed.
    const [, loginOptions] = fetchMock.mock.calls.find(([url]) => url.endsWith("/auth/google"));
    expect(JSON.parse(loginOptions.body)).toEqual({ credential: "fake-id-token" });
    expect(loginOptions.credentials).toBe("include");
  });

  it("shows the backend's error when login is rejected", async () => {
    mockBackend({
      "GET /auth/me": [401, { detail: "Not logged in" }],
      "POST /auth/google": [401, { detail: "Invalid Google token" }],
    });
    render(<App />);
    await userEvent.click(await screen.findByText("Sign in with Google"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Login failed: Invalid Google token");
  });

  it("switches tabs and logs out", async () => {
    mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products?status=active": [200, []],
      "GET /products?status=replaced": [200, [{ ...PRODUCT, status: "replaced" }]],
      "POST /auth/logout": [204, null],
    });
    render(<App />);
    expect(await screen.findByText("No products here yet.")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Replaced" }));
    expect(await screen.findByText("Washing machine")).toBeInTheDocument();
    expect(screen.queryByText("Mark replaced")).not.toBeInTheDocument();

    await userEvent.click(screen.getByText("Log out"));
    expect(await screen.findByText("Sign in with Google")).toBeInTheDocument();
  });

  it("adds a product, sending only the fields that were filled in", async () => {
    const fetchMock = mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products?status=active": [200, []],
      "POST /products": [201, { ...PRODUCT, name: "Fridge" }],
    });
    render(<App />);
    await userEvent.click(await screen.findByText("Add manually"));
    await userEvent.type(screen.getByLabelText("Product name"), "Fridge");
    await userEvent.type(screen.getByLabelText("Warranty (years)"), "2");
    await userEvent.click(screen.getByText("Save"));

    const [, createOptions] = await vi.waitFor(() => {
      const call = fetchMock.mock.calls.find(([, o]) => o?.method === "POST" && o.body?.includes("Fridge"));
      if (!call) throw new Error("not called yet");
      return call;
    });
    expect(JSON.parse(createOptions.body)).toEqual({ name: "Fridge", warranty_years: "2" });
  });

  it("uploads a bill, shows the questions, and saves the reviewed product", async () => {
    const fetchMock = mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products?status=active": [200, []],
      "POST /documents": [201, {
        id: "d1", filename: "lg_bill.pdf", extraction_status: "review", error: null,
        fields: { name: "LG Washing Machine", cost: "45999.00", purchase_date: "2026-11-02" },
        questions: [{ field: "warranty_years", question: "How many years of warranty came with the washer?" }],
      }],
      "POST /documents/d1/confirm": [201, { ...PRODUCT, name: "LG Washing Machine" }],
    });
    render(<App />);
    await userEvent.click(await screen.findByText("Upload bill"));
    const file = new File(["%PDF-1.4"], "lg_bill.pdf", { type: "application/pdf" });
    await userEvent.upload(screen.getByLabelText(/Choose a bill/), file);

    // Pre-filled from the bill; the missing field shows the LLM's question.
    expect(await screen.findByLabelText("Product name")).toHaveValue("LG Washing Machine");
    const warranty = screen.getByLabelText("Warranty (years)");
    expect(warranty).toHaveAccessibleDescription("How many years of warranty came with the washer?");

    // The file went up as multipart form data.
    const [, uploadOptions] = fetchMock.mock.calls.find(([url]) => url.endsWith("/documents"));
    expect(uploadOptions.body.get("file").name).toBe("lg_bill.pdf");

    await userEvent.type(warranty, "2");
    await userEvent.click(screen.getByText("Save"));
    const [, confirmOptions] = await vi.waitFor(() => {
      const call = fetchMock.mock.calls.find(([url]) => url.endsWith("/documents/d1/confirm"));
      if (!call) throw new Error("not called yet");
      return call;
    });
    expect(JSON.parse(confirmOptions.body)).toEqual({
      name: "LG Washing Machine", cost: "45999.00", purchase_date: "2026-11-02", warranty_years: "2",
    });
  });

  it("lets the user fill the form when the bill can't be read", async () => {
    mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products?status=active": [200, []],
      "POST /documents": [201, {
        id: "d2", filename: "blurry.jpg", extraction_status: "failed",
        error: "No text found on this bill. Try a clearer, well-lit photo.", fields: {}, questions: [],
      }],
    });
    render(<App />);
    await userEvent.click(await screen.findByText("Upload bill"));
    await userEvent.upload(screen.getByLabelText(/Choose a bill/),
      new File(["x"], "blurry.jpg", { type: "image/jpeg" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No text found on this bill.");
    expect(screen.getByLabelText("Product name")).toHaveValue("");
  });
});
