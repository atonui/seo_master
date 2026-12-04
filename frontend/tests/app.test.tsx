import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "../src/App";
import { api } from "../src/api/client";
import type { ReportDetail, ReportSummary } from "../src/api/types";
import { ConnectionStatus } from "../src/components/ConnectionStatus";
import { MetricEvidence } from "../src/components/MetricEvidence";
import { SetupPage } from "../src/pages/SetupPage";
import { ReportPage } from "../src/pages/ReportPage";
import { ConnectionsPage } from "../src/pages/ConnectionsPage";

const reportSummary: ReportSummary = { id: "r1", created_at: "2026-10-18T10:00:00Z", date_range: "2026-09-01 to 2026-09-28", status: "ready", finding_count: 1, source_timestamps: {}, warning: null };
const detail: ReportDetail = {
  ...reportSummary, metrics: [], comparison: [], funnel: { cta_clicks: null, invite_submissions: null, status: "setup_needed", warning: "Map the invitation submission event before reporting conversion counts." },
  findings: [{ code: "search_low_ctr", title: "Low click-through rate", summary: "The query had 8 clicks.", source: "Google Search Console", evidence: [{ id: "gsc:q:clicks", metric: "clicks", value: 8, period: "2026-09-01", source: "Google Search Console", label: "tractor parts" }], limitations: [] }], recommendations: [],
};

beforeEach(() => {
  vi.spyOn(api, "me").mockResolvedValue({ email: "owner@example.com" });
  vi.spyOn(api, "googleStatus").mockResolvedValue({ connected: false, reconnect_required: false, search_console_site: null, ga4_property_id: null });
  vi.spyOn(api, "settings").mockResolvedValue({ site_url: null, search_console_site: null, ga4_property_id: null, cta_event: null, invite_submit_event: null });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); window.location.hash = ""; });

describe("private dashboard", () => {
  it("shows the sign-in gate for an unauthenticated owner", async () => {
    vi.mocked(api.me).mockRejectedValue(new Error("Request failed (401)"));
    render(<App />);
    expect(await screen.findByRole("button", { name: "Sign in with Google" })).toBeInTheDocument();
    expect(screen.getByText(/one configured owner account/i)).toBeInTheDocument();
  });

  it("starts only one Google OAuth request when sign-in is clicked repeatedly", async () => {
    vi.mocked(api.me).mockRejectedValue(new Error("Request failed (401)"));
    const connect = vi.spyOn(api, "connectGoogle").mockRejectedValue(new Error("Temporary OAuth error"));
    render(<App />);
    const button = await screen.findByRole("button", { name: "Sign in with Google" });

    fireEvent.click(button);
    fireEvent.click(button);

    expect(await screen.findByRole("alert")).toHaveTextContent("Temporary OAuth error");
    expect(connect).toHaveBeenCalledOnce();
    expect(button).toBeEnabled();
  });

  it("shows Google connected and reconnect-required states", () => {
    const { rerender } = render(<ConnectionStatus status={{ connected: true, reconnect_required: false, search_console_site: null, ga4_property_id: null }} />);
    expect(screen.getByText("Google connected")).toBeInTheDocument();
    rerender(<ConnectionStatus status={{ connected: true, reconnect_required: true, search_console_site: null, ga4_property_id: null }} />);
    expect(screen.getByText("Reconnect Google")).toBeInTheDocument();
  });

  it("explains missing event mapping during setup", async () => {
    vi.spyOn(api, "properties").mockResolvedValue({ search_console: [], ga4: [], warnings: [] });
    render(<SetupPage status={{ connected: true, reconnect_required: false, search_console_site: null, ga4_property_id: null }} onRefresh={() => {}} onReport={() => {}} />);
    expect(await screen.findByText(/will show tracking setup as incomplete/i)).toBeInTheDocument();
  });

  it("warns when a saved report is stale and contains partial data", async () => {
    vi.spyOn(api, "reports").mockResolvedValue([{ ...reportSummary, created_at: "2026-09-01T10:00:00Z", status: "partial", warning: "Search Console incomplete" }]);
    vi.spyOn(api, "report").mockResolvedValue({ ...detail, created_at: "2026-09-01T10:00:00Z", status: "partial", warning: "Search Console incomplete" });
    render(<ReportPage onSelectReport={() => {}} />);
    expect(await screen.findByText(/over seven days old/i)).toBeInTheDocument();
    expect(screen.getByText(/some source data was incomplete/i)).toBeInTheDocument();
  });

  it("renders report evidence values and source dates", () => {
    render(<MetricEvidence items={detail.findings[0].evidence} />);
    expect(screen.getByText("clicks: 8")).toBeInTheDocument();
    expect(screen.getByText(/Google Search Console · 2026-09-01/)).toBeInTheDocument();
  });

  it("collapses long evidence lists and expands them on request", () => {
    const items = Array.from({ length: 26 }, (_, i) => ({ id: `crawl:p${i}`, metric: "missing_description", value: true, period: "crawl time", source: "Sparestracker website crawl", label: `https://example.com/p${i}` }));
    render(<MetricEvidence items={items} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(6);
    fireEvent.click(screen.getByRole("button", { name: "Show all 26 (20 more)" }));
    expect(screen.getAllByRole("listitem")).toHaveLength(26);
    expect(screen.getByRole("button", { name: "Show fewer" })).toHaveAttribute("aria-expanded", "true");
  });

  it("does not offer to expand short evidence lists", () => {
    render(<MetricEvidence items={detail.findings[0].evidence} />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("sends a test email when email is configured", async () => {
    vi.spyOn(api, "properties").mockResolvedValue({ search_console: [], ga4: [], warnings: [] });
    vi.spyOn(api, "settings").mockResolvedValue({ site_url: null, search_console_site: null, ga4_property_id: null, cta_event: null, invite_submit_event: null });
    vi.spyOn(api, "emailSettings").mockResolvedValue({ enabled: true, provider: "resend", recipient: "owner@example.com" });
    const send = vi.spyOn(api, "sendTestEmail").mockResolvedValue(undefined);
    render(<SetupPage status={{ connected: true, reconnect_required: false, search_console_site: null, ga4_property_id: null }} onRefresh={() => {}} onReport={() => {}} />);
    expect(await screen.findByText("owner@example.com")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Send test email" }));
    expect(await screen.findByText(/Test email sent to owner@example.com/)).toBeInTheDocument();
    expect(send).toHaveBeenCalledOnce();
  });

  it("loads and saves the pages left out of website checks", async () => {
    vi.spyOn(api, "properties").mockResolvedValue({ search_console: [], ga4: [], warnings: [] });
    vi.spyOn(api, "settings").mockResolvedValue({ site_url: null, search_console_site: null, ga4_property_id: null, cta_event: null, invite_submit_event: null, crawl_ignore_paths: ["/forgot-password"] });
    vi.spyOn(api, "emailSettings").mockResolvedValue({ enabled: false, provider: null, recipient: null });
    const save = vi.spyOn(api, "saveSettings").mockResolvedValue({ site_url: null, search_console_site: null, ga4_property_id: null, cta_event: null, invite_submit_event: null, crawl_ignore_paths: ["/forgot-password", "/account/*"] });
    render(<SetupPage status={{ connected: true, reconnect_required: false, search_console_site: null, ga4_property_id: null }} onRefresh={() => {}} onReport={() => {}} />);
    const field = await screen.findByLabelText(/Pages to leave out of website checks/);
    await waitFor(() => expect(field).toHaveValue("/forgot-password"));
    fireEvent.change(field, { target: { value: "/forgot-password\n /account/* \n" } });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(save).toHaveBeenCalledOnce());
    expect(save.mock.calls[0][0].crawl_ignore_paths).toEqual(["/forgot-password", " /account/* ", ""]);
    await waitFor(() => expect(field).toHaveValue("/forgot-password\n/account/*"));
  });

  it("explains how to turn email on when it is off", async () => {
    vi.spyOn(api, "properties").mockResolvedValue({ search_console: [], ga4: [], warnings: [] });
    vi.spyOn(api, "settings").mockResolvedValue({ site_url: null, search_console_site: null, ga4_property_id: null, cta_event: null, invite_submit_event: null });
    vi.spyOn(api, "emailSettings").mockResolvedValue({ enabled: false, provider: null, recipient: null });
    render(<SetupPage status={{ connected: true, reconnect_required: false, search_console_site: null, ga4_property_id: null }} onRefresh={() => {}} onReport={() => {}} />);
    expect(await screen.findByText(/Email is off/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Send test email" })).not.toBeInTheDocument();
  });

  it("deletes a saved report and offers a Google disconnect control", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.spyOn(api, "reports").mockResolvedValueOnce([reportSummary]).mockResolvedValueOnce([]);
    vi.spyOn(api, "report").mockResolvedValue(detail);
    const deleteReport = vi.spyOn(api, "deleteReport").mockResolvedValue(undefined);
    const disconnect = vi.spyOn(api, "disconnectGoogle").mockResolvedValue(undefined);
    const refresh = vi.fn();
    const { rerender } = render(<ReportPage onSelectReport={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Delete report" }));
    await waitFor(() => expect(deleteReport).toHaveBeenCalledWith("r1"));
    rerender(<ConnectionsPage status={{ connected: true, reconnect_required: false, search_console_site: "sc-domain:sparestracker.com", ga4_property_id: "123" }} settings={{ site_url: "https://sparestracker.com", search_console_site: "sc-domain:sparestracker.com", ga4_property_id: "123", cta_event: null, invite_submit_event: null }} onRefresh={refresh} />);
    fireEvent.click(screen.getByRole("button", { name: "Disconnect and delete reports" }));
    await waitFor(() => expect(disconnect).toHaveBeenCalledOnce());
    expect(refresh).toHaveBeenCalledOnce();
  });
});
