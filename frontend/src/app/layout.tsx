import type { Metadata, Viewport } from "next";
import { Suspense, type ReactNode } from "react";

import { Sidebar } from "@/components/app/sidebar";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "MultiMemory", template: "%s · MultiMemory" },
  description: "Many sources, one current truth.",
};

export const viewport: Viewport = { colorScheme: "dark" };

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className="dark h-full antialiased">
      <body className="flex min-h-dvh flex-col md:flex-row">
        <Suspense>
          <Sidebar />
        </Suspense>
        <main className="min-w-0 flex-1">{children}</main>
      </body>
    </html>
  );
}
