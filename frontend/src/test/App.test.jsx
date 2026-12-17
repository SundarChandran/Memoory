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
  covers: [{ id: "c1", kind: "warranty", name: null, provider: null, policy_number: null,
    start_date: null, years: "2.0", end_date: "2028-01-10", premium: null }],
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
    const fallback = key === "GET /notifications" ? [200, []] : [404, { detail: `No mock for ${key}` }];
    const [status, body] = routes[key] ?? fallback;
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
      "GET /products": [200, [PRODUCT]],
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
      "GET /products": [200, [{ ...PRODUCT, status: "replaced" }]],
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
      "GET /products": [200, []],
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

  it("uploads a bill and a guarantee slip, shows the questions, and saves the product", async () => {
    const fetchMock = mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products": [200, []],
      "POST /documents": [201, {
        status: "review", error: null,
        fields: { name: "LG Washing Machine", cost: "45999.00", purchase_date: "2026-11-02",
          invoice_number: "INV-1042", serial_number: "SN-77" },
        questions: [{ field: "store", question: "Which shop sold you the washer?" }],
        documents: [
          { id: "d1", filename: "bill.pdf", doc_type: "bill", extraction_status: "review" },
          { id: "d2", filename: "slip.png", doc_type: "guarantee_card", extraction_status: "review" },
        ],
      }],
      "POST /documents/confirm": [201, { ...PRODUCT, name: "LG Washing Machine" }],
    });
    render(<App />);
    await userEvent.click(await screen.findByText("Upload bill"));
    await userEvent.upload(screen.getByLabelText(/Choose the bill/), [
      new File(["%PDF-1.4"], "bill.pdf", { type: "application/pdf" }),
      new File(["png"], "slip.png", { type: "image/png" }),
    ]);

    // Both files went up in one request, under the "files" field.
    const [, uploadOptions] = fetchMock.mock.calls.find(([url]) => url.endsWith("/documents"));
    expect(uploadOptions.body.getAll("files").map((f) => f.name)).toEqual(["bill.pdf", "slip.png"]);

    expect(await screen.findByText(/slip.png · Guarantee slip/)).toBeInTheDocument();
    expect(screen.getByLabelText("Product name")).toHaveValue("LG Washing Machine");
    const store = screen.getByLabelText("Store");
    expect(store).toHaveAccessibleDescription("Which shop sold you the washer?");

    await userEvent.type(store, "Vasanth & Co");
    await userEvent.click(screen.getByText("Save"));
    const body = await waitForBody(fetchMock, "/documents/confirm");
    expect(body).toEqual({
      document_ids: ["d1", "d2"],
      product: {
        name: "LG Washing Machine", cost: "45999.00", purchase_date: "2026-11-02", store: "Vasanth & Co",
        invoice_number: "INV-1042",  // shown in the form
        serial_number: "SN-77",      // no input in the form, kept as extracted
      },
    });
  });

  it("lets the user fill the form when the bill can't be read", async () => {
    mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products": [200, []],
      "POST /documents": [201, {
        status: "failed", error: "No text found. Try a clearer, well-lit photo.", fields: {}, questions: [],
        documents: [{ id: "d3", filename: "blurry.jpg", doc_type: "bill", extraction_status: "failed",
          error: "No text found. Try a clearer, well-lit photo." }],
      }],
    });
    render(<App />);
    await userEvent.click(await screen.findByText("Upload bill"));
    await userEvent.upload(screen.getByLabelText(/Choose the bill/),
      new File(["x"], "blurry.jpg", { type: "image/jpeg" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No text found.");
    expect(screen.getByLabelText("Product name")).toHaveValue("");
  });

  it("asks before saving a possible duplicate, then saves when the user agrees", async () => {
    const fetchMock = mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products": [200, []],
      "POST /products": [409, { detail: {
        code: "possible_duplicate", product_id: "p1",
        message: '"Mixer" bought on 1 Oct 2026 is already saved. If this is a different item, choose Save anyway.',
      } }],
      "POST /products?allow_duplicate=true": [201, { ...PRODUCT, name: "Mixer" }],
    });
    render(<App />);
    await userEvent.click(await screen.findByText("Add manually"));
    await userEvent.type(screen.getByLabelText("Product name"), "Mixer");
    await userEvent.click(screen.getByText("Save"));

    expect(await screen.findByRole("alert")).toHaveTextContent("is already saved");
    await userEvent.click(screen.getByText("Save anyway"));
    await waitForBody(fetchMock, "/products?allow_duplicate=true");
  });

  it("shows an exact duplicate as an error with no way to save it", async () => {
    mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products": [200, []],
      "POST /products": [409, { detail: {
        code: "duplicate", product_id: "p1",
        message: 'Duplicate entry: "Mixer" from invoice INV-9 is already saved.',
      } }],
    });
    render(<App />);
    await userEvent.click(await screen.findByText("Add manually"));
    await userEvent.type(screen.getByLabelText("Product name"), "Mixer");
    await userEvent.click(screen.getByText("Save"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Duplicate entry");
    expect(screen.queryByText("Save anyway")).not.toBeInTheDocument();
  });

  it("adds a guarantee slip to a saved product and applies the suggestion", async () => {
    const fetchMock = mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products": [200, [{
        ...PRODUCT, documents: [{ id: "d1", filename: "bill.pdf", doc_type: "bill" }],
      }]],
      "POST /products/p1/documents": [201, {
        documents: [{ id: "d9", filename: "slip.png", doc_type: "guarantee_card" }],
        suggestions: { guarantee_years: "1" }, error: null,
      }],
      "PATCH /products/p1": [200, { ...PRODUCT, guarantee_years: "1" }],
    });
    render(<App />);
    const billLink = await screen.findByRole("link", { name: "bill.pdf" });
    expect(billLink).toHaveAttribute("href", "http://localhost:8000/documents/d1/file");

    await userEvent.upload(screen.getByLabelText("Add document"),
      new File(["png"], "slip.png", { type: "image/png" }));
    expect(await screen.findByText("Guarantee (years): 1")).toBeInTheDocument();

    await userEvent.click(screen.getByText("Apply"));
    expect(await waitForBody(fetchMock, "/products/p1", "PATCH")).toEqual({ guarantee_years: "1" });
  });

  it("asks a question and shows the answer with linked sources", async () => {
    const fetchMock = mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products": [200, []],
      "POST /ask": [200, {
        answer: "Yes, the motor is covered for 10 years [S1].", found: true,
        sources: [{ id: "S1", kind: "document", product_id: "p1", product_name: "LG Washer",
          document_id: "d2", filename: "slip.png", snippet: "Inverter motor covered for 10 years" }],
      }],
    });
    render(<App />);
    await userEvent.type(await screen.findByLabelText("Ask about your purchases"), "Is the motor covered?");
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect(await screen.findByText(/the motor is covered for 10 years/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "slip.png" }))
      .toHaveAttribute("href", "http://localhost:8000/documents/d2/file");
    expect(screen.getByText("Inverter motor covered for 10 years")).toBeInTheDocument();
    expect(await waitForBody(fetchMock, "/ask")).toEqual({ question: "Is the motor covered?" });
  });

  it("shows a not-found answer without sources", async () => {
    mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products": [200, []],
      "POST /ask": [200, { answer: "I couldn't find anything about that in your documents yet.", found: false, sources: [] }],
    });
    render(<App />);
    await userEvent.type(await screen.findByLabelText("Ask about your purchases"), "Sofa bill?");
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByText(/couldn't find anything/)).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Sources" })).not.toBeInTheDocument();
  });

  it("shows the green guarantee tick only while the guarantee runs", async () => {
    mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products": [200, [
        { ...PRODUCT, id: "p1", name: "Induction Cooktop",
          covers: [{ id: "g1", kind: "guarantee", name: null, end_date: "2099-01-01" }] },
        { ...PRODUCT, id: "p2", name: "Earbuds",
          covers: [{ id: "g2", kind: "guarantee", name: null, end_date: "2020-01-01" }] },
      ]],
    });
    render(<App />);
    await screen.findByText("Induction Cooktop");
    const ticks = screen.getAllByRole("img", { name: /Guarantee active until/ });
    expect(ticks).toHaveLength(1);
    expect(ticks[0].closest("li")).toHaveTextContent("Induction Cooktop");
  });

  it("shows covers, warns before the soonest one ends, and adds an insurance renewal", async () => {
    const soon = new Date();
    soon.setDate(soon.getDate() + 9);
    const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    const car = {
      ...PRODUCT, id: "car", name: "Swift VXi", covers: [
        { id: "i1", kind: "insurance", name: null, provider: "ICICI Lombard", policy_number: "P-2025",
          end_date: "2025-12-24" },
        { id: "i2", kind: "insurance", name: null, provider: "ICICI Lombard", policy_number: "P-2026",
          end_date: iso(soon) },
      ],
    };
    const fetchMock = mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products": [200, [car]],
      "POST /products/car/covers": [201, car],
    });
    render(<App />);
    expect(await screen.findByText("Insurance ends in 9 days")).toBeInTheDocument();
    const covers = screen.getByRole("list", { name: "Covers" });
    expect(covers).toHaveTextContent("ended");          // last year's policy kept as history
    expect(covers).toHaveTextContent("Policy P-2026");

    await userEvent.click(screen.getByText("+ Add cover"));
    await userEvent.type(screen.getByLabelText("Provider"), "ICICI Lombard");
    await userEvent.type(screen.getByLabelText("Start date"), "2027-01-01");
    await userEvent.type(screen.getByLabelText("End date"), "2027-12-31");
    await userEvent.click(screen.getByText("Save cover"));
    expect(await waitForBody(fetchMock, "/products/car/covers")).toEqual({
      kind: "insurance", provider: "ICICI Lombard", start_date: "2027-01-01", end_date: "2027-12-31",
    });
  });

  it("All tab lists every product and labels archived and replaced ones", async () => {
    const fetchMock = mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products": [200, [
        PRODUCT,
        { ...PRODUCT, id: "p2", name: "Old Laptop", status: "warranty_expired",
          covers: [{ id: "c2", kind: "warranty", name: null, end_date: "2025-08-16" }] },
        { ...PRODUCT, id: "p3", name: "Old Phone", status: "replaced", replaced_at: "2026-10-05T10:00:00Z" },
      ]],
    });
    render(<App />);
    expect(await screen.findByText("Expires on")).toBeInTheDocument();   // one date on the Active card

    await userEvent.click(screen.getByRole("button", { name: "All" }));
    const laptop = (await screen.findByText("Old Laptop")).closest("li");
    expect(laptop).toHaveTextContent("Archive");
    expect(laptop).toHaveTextContent("Expired on");
    expect(screen.getByText("Old Phone").closest("li")).toHaveTextContent("Replaced on");
    expect(fetchMock.mock.calls.some(([url]) => url.endsWith("/products"))).toBe(true);
  });

  it("shows unread notifications in the bell and marks them read or dismisses them", async () => {
    const note = (id, message, isRead = false) => ({
      id, rule: "cover_ending", message, due_date: "2026-12-24", is_read: isRead,
      created_at: "2026-12-16T02:30:00Z", product_id: "p1", product_name: "Swift VXi", cover_id: "c1",
    });
    const fetchMock = mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products": [200, []],
      "GET /notifications": [200, [
        note("n1", "Comprehensive car insurance for Swift VXi ends on 24 Dec 2026 (in 8 days)."),
        note("n2", "Warranty for Godrej Fridge ends on 10 Jan 2027 (in 25 days)."),
        note("n3", "Old one", true),
      ]],
      "POST /notifications/n1/read": [204, null],
      "POST /notifications/n2/dismiss": [204, null],
      "POST /notifications/read-all": [204, null],
    });
    render(<App />);
    const bell = await screen.findByRole("button", { name: "Notifications, 2 unread" });
    await userEvent.click(bell);
    const panel = screen.getByRole("dialog", { name: "Notifications" });
    expect(panel).toHaveTextContent("Comprehensive car insurance for Swift VXi ends on 24 Dec 2026");
    expect(panel).toHaveTextContent("Due 24 Dec 2026");

    await userEvent.click(screen.getByText(/car insurance for Swift VXi/));
    await userEvent.click(screen.getByRole("button", { name: /Dismiss: Warranty for Godrej Fridge/ }));
    await userEvent.click(screen.getByText("Mark all read"));
    const posted = fetchMock.mock.calls.filter(([, o]) => o?.method === "POST").map(([url]) => new URL(url).pathname);
    expect(posted).toEqual(["/notifications/n1/read", "/notifications/n2/dismiss", "/notifications/read-all"]);

    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

/**
 * Waits until fetch was called for a path, and returns that call's JSON body.
 *
 * @param {import("vitest").Mock} fetchMock
 * @param {string} pathAndQuery e.g. "/documents/confirm"
 * @param {string} [method]
 */
async function waitForBody(fetchMock, pathAndQuery, method = "POST") {
  const [, options] = await vi.waitFor(() => {
    const call = fetchMock.mock.calls.find(([url, o]) => {
      const { pathname, search } = new URL(url);
      return `${pathname}${search}` === pathAndQuery && o?.method === method;
    });
    if (!call) throw new Error(`${method} ${pathAndQuery} not called yet`);
    return call;
  });
  return JSON.parse(options.body);
}

describe("Themed products page", () => {
  beforeEach(() => vi.unstubAllGlobals());

  /** A product whose warranty ends in 10 days (so it counts as "ending soon"). */
  function endingSoon() {
    const soon = new Date();
    soon.setDate(soon.getDate() + 10);
    const end = `${soon.getFullYear()}-${String(soon.getMonth() + 1).padStart(2, "0")}-${String(soon.getDate()).padStart(2, "0")}`;
    return { ...PRODUCT, id: "tv", name: "Sony TV", brand: "Sony", missing_fields: [],
      covers: [{ id: "w", kind: "warranty", name: null, end_date: end }] };
  }

  it("greets the user, counts the tabs and filters to what ends soon", async () => {
    mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products": [200, [PRODUCT, endingSoon(), { ...PRODUCT, id: "old", name: "Old phone", status: "replaced" }]],
    });
    render(<App />);
    expect(await screen.findByText(/, Sundar$/)).toBeInTheDocument();
    expect(await screen.findByText("Memoory is keeping track of 2 things for you.", { exact: false }))
      .toBeInTheDocument();
    expect(screen.getByRole("button", { name: "All" })).toHaveTextContent("All3");   // count badge

    await userEvent.click(screen.getByRole("button", { name: "1 ending soon" }));
    expect(screen.getByText("Sony TV")).toBeInTheDocument();
    expect(screen.queryByText("Washing machine")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Clear filter/ }));
    expect(screen.getByText("Washing machine")).toBeInTheDocument();
  });

  it("finds products by name, brand or store as you type", async () => {
    mockBackend({ "GET /auth/me": [200, USER], "GET /products": [200, [PRODUCT, endingSoon()]] });
    render(<App />);
    await userEvent.type(await screen.findByLabelText("Find a product"), "sony");
    expect(screen.getByText("Sony TV")).toBeInTheDocument();
    expect(screen.queryByText("Washing machine")).not.toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Find a product"), "zzz");
    expect(screen.getByText("Nothing matches. Try another word or clear the filter.")).toBeInTheDocument();
  });

  it("asks an example question with one tap", async () => {
    const fetchMock = mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products": [200, []],
      "POST /ask": [200, { answer: "Nothing ends this month.", found: true, sources: [] }],
    });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "What expires this month?" }));
    expect(await waitForBody(fetchMock, "/ask")).toEqual({ question: "What expires this month?" });
    expect(await screen.findByText("Nothing ends this month.")).toBeInTheDocument();
  });
});

describe("Connect AI", () => {
  beforeEach(() => vi.unstubAllGlobals());

  it("creates a token, shows it once with the setup, and revokes it", async () => {
    const token = { id: "t1", name: "Claude Code", prefix: "mem_Ab12Cd", created_at: "2026-12-17T10:00:00Z",
      last_used_at: null };
    const fetchMock = mockBackend({
      "GET /auth/me": [200, USER],
      "GET /products": [200, []],
      "GET /tokens": [200, [token]],   // the fake list already has it
      "POST /tokens": [201, { ...token, token: "mem_Ab12CdSECRET" }],
      "DELETE /tokens/t1": [204, null],
    });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Connect AI" }));
    const name = await screen.findByLabelText("Name it after the app you'll use");
    await userEvent.clear(name);
    await userEvent.type(name, "Claude Code");
    await userEvent.click(screen.getByRole("button", { name: "Create token" }));

    expect(await waitForBody(fetchMock, "/tokens")).toEqual({ name: "Claude Code" });
    expect(await screen.findByText("mem_Ab12CdSECRET")).toBeInTheDocument();
    // The Claude Code command has the server address and the token filled in.
    expect(screen.getByText(/claude mcp add --transport http memoory .*\/mcp/)).toHaveTextContent(
      'Authorization: Bearer mem_Ab12CdSECRET');

    await userEvent.click(screen.getByRole("button", { name: "Revoke" }));
    expect(fetchMock.mock.calls.some(([url, o]) => url.endsWith("/tokens/t1") && o?.method === "DELETE")).toBe(true);
  });
});
