import type { Metadata } from "next";

import "./globals.css";

export const metadata: Metadata = {
  title: "Drug label questions",
  description: "Answers drug questions from public FDA label data, with citations.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
