"use client";

import "./globals.css";

export default function GlobalError() {
  return (
    <html lang="en">
      <body className="antialiased">
        <div role="alert" className="mx-auto max-w-xl space-y-4 px-4 py-12 text-center">
          <h1 className="text-2xl font-semibold">Something went wrong</h1>
          <p className="text-muted-foreground">
            We couldn&apos;t load Hermes AI IDE. Please try again.
          </p>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="rounded-md border px-4 py-2 text-sm font-medium hover:bg-muted"
          >
            Try again
          </button>
        </div>
      </body>
    </html>
  );
}
