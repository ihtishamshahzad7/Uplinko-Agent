import "@fontsource/ibm-plex-sans/latin-400.css";
import "@fontsource/ibm-plex-sans/latin-500.css";
import "@fontsource/ibm-plex-sans/latin-600.css";
import "@fontsource/ibm-plex-mono/latin-400.css";
import "./styles.css";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Component, StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { ApiError, setTransport } from "@web/api";
import { App } from "./App";
import { transport } from "./bridge";

setTransport(transport);
// The Rust side is reached also without a network, so the browser's own idea of being offline must not pause anything.
const qc = new QueryClient({ defaultOptions: { queries: { staleTime: 10_000, networkMode: "always", retry: (n, e) => n < 2 && e instanceof ApiError && e.status >= 500 }, mutations: { networkMode: "always" } } });

/** A fault in one page must not leave an empty window. */
class Guard extends Component<{ children: ReactNode }, { problem: string }> {
  state = { problem: "" };
  static getDerivedStateFromError(e: unknown) { return { problem: e instanceof Error ? e.message : String(e) }; }
  render() {
    return this.state.problem ? <main className="mx-auto flex min-h-dvh max-w-md flex-col justify-center gap-4 p-8"><h1>This page has a fault</h1><p>Your data on the server is safe. Reload the program to continue.</p><pre className="rounded-md bg-sunken p-3 font-mono text-[13px] whitespace-pre-wrap">{this.state.problem}</pre><button className="self-start rounded-md border border-line bg-surface px-3 py-2 font-medium" onClick={() => location.reload()}>Reload</button></main> : this.props.children;
  }
}

createRoot(document.getElementById("root")!).render(<StrictMode><Guard><QueryClientProvider client={qc}><MemoryRouter><App /></MemoryRouter></QueryClientProvider></Guard></StrictMode>);
